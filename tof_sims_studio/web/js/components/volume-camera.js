/* Display-only camera for [sampled cycle, Y pixel, X pixel] volumes.
 * The depth multiplier changes index-space display proportions, never units.
 */
export const VOLUME_AXIS_UNITS = Object.freeze(['pixel', 'pixel', 'sampled cycle']);
export const VOLUME_CORNERS = Object.freeze(Array.from({ length: 8 }, (_, i) =>
  Object.freeze([i & 1, (i >> 1) & 1, (i >> 2) & 1])));

export function defaultVolumeCamera() {
  return { yaw: 0.62, pitch: 0.36, roll: 0, zoom: 1, panX: 0, panY: 0, depthScale: 1, view: 'iso' };
}

export function volumeDisplaySize(shape, depthScale = 1) {
  if (!Array.isArray(shape) || shape.length !== 3
      || shape.some((v) => !Number.isInteger(v) || v < 1)
      || !Number.isFinite(depthScale) || depthScale <= 0) {
    throw new RangeError('Invalid volume dimensions or display scale');
  }
  const dimensions = [shape[2], shape[1], shape[0] * depthScale];
  const longest = Math.max(...dimensions);
  return dimensions.map((v) => v / longest);
}

export function volumeCameraMatrices(shape, width, height, camera) {
  const aspect = Math.max(width, 1) / Math.max(height, 1);
  const size = volumeDisplaySize(shape, camera.depthScale);
  // A bounding sphere fits every orientation, including portrait canvases.
  const radius = Math.hypot(...size) / 2;
  const halfY = radius * 1.18 / Math.min(aspect, 1) / camera.zoom;
  const cp = Math.cos(camera.pitch), sp = Math.sin(camera.pitch);
  const sy = Math.sin(camera.yaw), cy = Math.cos(camera.yaw);
  // Eye direction: yaw orbits Z from -Y toward +X; pitch lifts toward +Z.
  // The analytic frame remains continuous through either pole, including an
  // upside-down orbit. It never crosses a direction with a fixed world-up.
  const direction = [cp * sy, -cp * cy, sp];
  const orbitRight = [cy, sy, 0];
  const orbitUp = [-sp * sy, sp * cy, cp];
  const cr = Math.cos(camera.roll ?? 0), sr = Math.sin(camera.roll ?? 0);
  // Positive roll rotates camera right toward camera up about eye direction.
  const right = orbitRight.map((v, i) => cr * v + sr * orbitUp[i]);
  const up = orbitUp.map((v, i) => cr * v - sr * orbitRight[i]);
  const target = right.map((v, i) => v * camera.panX + up[i] * camera.panY);
  const eye = target.map((v, i) => v + direction[i] * 4);
  const view = [right[0], up[0], direction[0], 0,
    right[1], up[1], direction[1], 0,
    right[2], up[2], direction[2], 0,
    -dot(right, eye), -dot(up, eye), -dot(direction, eye), 1];
  const near = 0.05, far = 10;
  const projection = [1 / (halfY * aspect), 0, 0, 0, 0, 1 / halfY, 0, 0,
    0, 0, -2 / (far - near), 0, 0, 0, -(far + near) / (far - near), 1];
  const model = [size[0], 0, 0, 0, 0, size[1], 0, 0, 0, 0, size[2], 0,
    -size[0] / 2, -size[1] / 2, -size[2] / 2, 1];
  const mvp = multiply(projection, multiply(view, model));
  return { mvp, inverse: invert(mvp), size, eye, target, right, up, aspect,
    worldPerPixel: 2 * halfY / Math.max(height, 1) };
}

export function projectVolumePoint(matrix, point) {
  const p = [...point, 1];
  const out = Array.from({ length: 4 }, (_, row) =>
    p.reduce((sum, value, col) => sum + value * matrix[col * 4 + row], 0));
  return out.slice(0, 3).map((v) => v / out[3]);
}

export function volumeView(camera, view) {
  const directions = { iso: [0.62, 0.36], xy: [0, Math.PI / 2], xz: [0, 0], yz: [Math.PI / 2, 0] };
  if (!directions[view]) throw new RangeError('Unknown view');
  return { ...camera, yaw: directions[view][0], pitch: directions[view][1], roll: 0, view };
}

/** Place the three orientation labels without collisions, including end-on axes.
 * Geometry is confined to the SVG inset; the volume camera and data are unchanged.
 * A 12px monospace font gives a stable 7.2px character advance.
 */
export function volumeAxisLabels({ right, up }) {
  const occupied = [];
  return ['X', 'Y', 'Z (cycle)'].map((label, axis) => {
    const endpoint = [60 + right[axis] * 37, 60 - up[axis] * 37];
    const width = label.length * 7.2, height = 16;
    const candidate = (x, y) => ({
      x: Math.max(4, Math.min(166 - width, x)),
      y: Math.max(16, Math.min(108, y)),
    });
    const choices = [];
    for (const dy of [-4, 16, -24, 36]) {
      choices.push(candidate(endpoint[0] + 5, endpoint[1] + dy));
      choices.push(candidate(endpoint[0] - width - 5, endpoint[1] + dy));
    }
    // A small fixed grid guarantees room when several projected endpoints coincide.
    for (const y of [16, 40, 64, 88, 108]) {
      for (const x of [4, (170 - width) / 2, 166 - width]) choices.push(candidate(x, y));
    }
    const overlaps = (p, box) => p.x < box.x + box.width + 4
      && p.x + width + 4 > box.x && p.y - 12 < box.y + box.height + 4
      && p.y - 12 + height + 4 > box.y;
    const position = choices.find((p) => occupied.every((box) => !overlaps(p, box)));
    const bounds = { x: position.x, y: position.y - 12, width, height };
    occupied.push(bounds);
    return { label, axis, endpoint, position: [position.x, position.y], bounds };
  });
}

function dot(a, b) { return a.reduce((sum, v, i) => sum + v * b[i], 0); }
function multiply(a, b) {
  return Array.from({ length: 16 }, (_, index) => {
    const row = index % 4, col = Math.floor(index / 4);
    return [0, 1, 2, 3].reduce((v, k) => v + a[k * 4 + row] * b[col * 4 + k], 0);
  });
}
function invert(matrix) {
  const rows = Array.from({ length: 4 }, (_, r) =>
    [...Array.from({ length: 4 }, (_, c) => matrix[c * 4 + r]),
      ...Array.from({ length: 4 }, (_, c) => Number(c === r))]);
  for (let col = 0; col < 4; col++) {
    let pivot = col;
    for (let r = col + 1; r < 4; r++) if (Math.abs(rows[r][col]) > Math.abs(rows[pivot][col])) pivot = r;
    if (Math.abs(rows[pivot][col]) < 1e-15) throw new RangeError('Singular camera matrix');
    [rows[col], rows[pivot]] = [rows[pivot], rows[col]];
    const divisor = rows[col][col]; rows[col] = rows[col].map((v) => v / divisor);
    for (let r = 0; r < 4; r++) {
      if (r === col) continue;
      const amount = rows[r][col]; rows[r] = rows[r].map((v, c) => v - amount * rows[col][c]);
    }
  }
  return Array.from({ length: 16 }, (_, i) => rows[i % 4][4 + Math.floor(i / 4)]);
}
