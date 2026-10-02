import test from 'node:test';
import assert from 'node:assert/strict';
import { defaultVolumeCamera, volumeCameraMatrices, volumeDisplaySize, volumeView,
  projectVolumePoint, volumeAxisLabels, VOLUME_CORNERS, VOLUME_AXIS_UNITS } from '../../tof_sims_studio/web/js/components/volume-camera.js';

const near = (a, b, tolerance = 1e-10) => assert.ok(Math.abs(a - b) < tolerance, `${a} != ${b}`);
const screens = [[1440, 600], [390, 844], [200, 1200], [2000, 200], [700, 700]];

test('orientation labels fit the inset without overlap in axial, rolled and arbitrary views', () => {
  const cameras = ['iso', 'xy', 'xz', 'yz'].map((view) => volumeView(defaultVolumeCamera(), view));
  for (let i = 0; i < 300; i++) {
    cameras.push({ ...defaultVolumeCamera(), yaw: i * 1.37, pitch: i * 0.43, roll: i * 0.91 });
  }
  for (const camera of cameras) {
    const matrices = volumeCameraMatrices([410, 256, 256], 390, 844, camera);
    const original = JSON.stringify(matrices);
    const labels = volumeAxisLabels(matrices);
    assert.deepEqual(labels.map(({ label }) => label), ['X', 'Y', 'Z (cycle)']);
    for (const { bounds } of labels) {
      assert.ok(bounds.x >= 0 && bounds.y >= 0);
      assert.ok(bounds.x + bounds.width <= 170 && bounds.y + bounds.height <= 116);
    }
    for (let i = 0; i < labels.length; i++) for (let j = i + 1; j < labels.length; j++) {
      const a = labels[i].bounds, b = labels[j].bounds;
      assert.ok(a.x + a.width <= b.x || b.x + b.width <= a.x
        || a.y + a.height <= b.y || b.y + b.height <= a.y, JSON.stringify({ camera, a, b }));
    }
    assert.equal(JSON.stringify(matrices), original, 'label placement never changes the camera matrices');
  }
});

for (const [width, height] of screens) {
  test(`index geometry keeps the X/Y pixel ratio on a ${width}×${height} canvas`, () => {
    const camera = volumeView(defaultVolumeCamera(), 'xy');
    const matrix = volumeCameraMatrices([410, 80, 160], width, height, camera);
    const a = projectVolumePoint(matrix.mvp, [0, 0, 0]);
    const x = projectVolumePoint(matrix.mvp, [1, 0, 0]);
    const y = projectVolumePoint(matrix.mvp, [0, 1, 0]);
    near(Math.abs(x[0] - a[0]) * width / (Math.abs(y[1] - a[1]) * height), 2);
    near(matrix.aspect, width / height);
  });
}

test('fit contains every corner across tall/thin volumes, views, scales and canvas aspects', () => {
  for (const shape of [[1, 1, 1], [410, 128, 128], [2, 64, 256], [3000, 3, 8], [1, 512, 4]]) {
    for (const [width, height] of screens) for (const depthScale of [0.1, 1, 4]) {
      for (const yaw of [-2, 0, 0.62, 1.6, 3]) for (const pitch of [-Math.PI / 2, -1, 0, 0.36, Math.PI / 2]) {
        const matrices = volumeCameraMatrices(shape, width, height, { ...defaultVolumeCamera(), yaw, pitch, depthScale });
        for (const corner of VOLUME_CORNERS) {
          const projected = projectVolumePoint(matrices.mvp, corner);
          assert.ok(projected.every((v) => Number.isFinite(v) && Math.abs(v) <= 1));
          const roundtrip = projectVolumePoint(matrices.inverse, projected);
          roundtrip.forEach((v, i) => near(v, corner[i], 1e-9));
        }
      }
    }
  }
});

test('orbit centre stays at screen centre for non-cubic data', () => {
  for (const view of ['iso', 'xy', 'xz', 'yz']) {
    const camera = volumeView(defaultVolumeCamera(), view);
    const matrix = volumeCameraMatrices([3, 80, 200], 1100, 570, camera);
    const centre = projectVolumePoint(matrix.mvp, [0.5, 0.5, 0.5]);
    near(centre[0], 0); near(centre[1], 0);
    matrix.target.forEach((value) => near(value, 0));
    near(Math.hypot(...matrix.eye), 4);
  }
});

test('screen-plane panning and zoom use the same orthographic scale', () => {
  const camera = defaultVolumeCamera();
  const base = volumeCameraMatrices([120, 80, 160], 1000, 600, camera);
  const panned = volumeCameraMatrices([120, 80, 160], 1000, 600,
    { ...camera, panX: -50 * base.worldPerPixel, panY: 20 * base.worldPerPixel });
  const point = projectVolumePoint(panned.mvp, [0.5, 0.5, 0.5]);
  near(point[0] * 500, 50); near(-point[1] * 300, 20);
  const zoomed = volumeCameraMatrices([120, 80, 160], 1000, 600, { ...camera, zoom: 2 });
  near(zoomed.worldPerPixel, base.worldPerPixel / 2);
});

test('cycle axis is sampled index space, never silently converted into nm', () => {
  assert.deepEqual(VOLUME_AXIS_UNITS, ['pixel', 'pixel', 'sampled cycle']);
  assert.deepEqual(volumeDisplaySize([120, 60, 30]), [0.25, 0.5, 1]);
  assert.deepEqual(volumeDisplaySize([120, 60, 30], 0.5), [0.5, 1, 1]);
  for (const shape of [[0, 1, 1], [1, NaN, 2], [1, 1.5, 2], [1, 2]]) assert.throws(() => volumeDisplaySize(shape));
  assert.throws(() => volumeDisplaySize([1, 1, 1], 0));
});

test('standard views expose the corresponding index plane without a singular pole', () => {
  for (const [view, hiddenAxis] of [['xy', 2], ['xz', 1], ['yz', 0]]) {
    const matrices = volumeCameraMatrices([7, 9, 11], 900, 500, volumeView(defaultVolumeCamera(), view));
    const a = projectVolumePoint(matrices.mvp, [0, 0, 0]);
    const endpoint = [0, 0, 0]; endpoint[hiddenAxis] = 1;
    const b = projectVolumePoint(matrices.mvp, endpoint);
    near(a[0], b[0]); near(a[1], b[1]);
    assert.ok(matrices.inverse.every(Number.isFinite));
  }
});

const dot = (a, b) => a.reduce((sum, value, i) => sum + value * b[i], 0);
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];

test('default pitched orbit has positive sampled-cycle Z pointing straight up', () => {
  const camera = defaultVolumeCamera();
  assert.equal(camera.roll, 0);
  const matrix = volumeCameraMatrices([120, 80, 160], 900, 600, camera);
  const centre = projectVolumePoint(matrix.mvp, [0.5, 0.5, 0.5]);
  const z = projectVolumePoint(matrix.mvp, [0.5, 0.5, 1]);
  near(z[0], centre[0]);
  assert.ok(z[1] > centre[1]);
  assert.ok(matrix.eye[2] > matrix.target[2]);
  assert.ok(Math.abs(matrix.right[1]) > 0.1, 'Y is not the screen-vertical axis');
});

test('presets reset roll and orient named axes right/up from the specified eye side', () => {
  const camera = { ...defaultVolumeCamera(), roll: 1.7, zoom: 2, panX: 0.2, panY: -0.3 };
  for (const [view, rightAxis, upAxis, direction] of [
    ['xy', 0, 1, [0, 0, 1]], ['xz', 0, 2, [0, -1, 0]], ['yz', 1, 2, [1, 0, 0]],
  ]) {
    const preset = volumeView(camera, view);
    assert.equal(preset.roll, 0);
    assert.equal(preset.zoom, camera.zoom);
    assert.equal(preset.panX, camera.panX);
    assert.equal(preset.panY, camera.panY);
    const matrix = volumeCameraMatrices([7, 9, 11], 900, 500, preset);
    matrix.right.forEach((v, i) => near(v, Number(i === rightAxis)));
    matrix.up.forEach((v, i) => near(v, Number(i === upAxis)));
    matrix.eye.forEach((v, i) => near((v - matrix.target[i]) / 4, direction[i]));
    const a = projectVolumePoint(matrix.mvp, [0, 0, 0]);
    const r = [0, 0, 0]; r[rightAxis] = 1;
    const u = [0, 0, 0]; u[upAxis] = 1;
    const right = projectVolumePoint(matrix.mvp, r);
    const up = projectVolumePoint(matrix.mvp, u);
    assert.ok(right[0] > a[0]); near(right[1], a[1]);
    assert.ok(up[1] > a[1]); near(up[0], a[0]);
  }
  assert.equal(volumeView(camera, 'iso').roll, 0);
});

test('optional roll defaults to zero and a quarter turn rotates the screen frame only', () => {
  const camera = defaultVolumeCamera();
  const withoutRoll = { ...camera }; delete withoutRoll.roll;
  const base = volumeCameraMatrices([7, 9, 11], 900, 500, camera);
  assert.deepEqual(volumeCameraMatrices([7, 9, 11], 900, 500, withoutRoll), base);
  const rolled = volumeCameraMatrices([7, 9, 11], 900, 500, { ...camera, roll: Math.PI / 2 });
  rolled.right.forEach((v, i) => near(v, base.up[i]));
  rolled.up.forEach((v, i) => near(v, -base.right[i]));
  rolled.eye.forEach((v, i) => near(v, base.eye[i]));
  near(rolled.worldPerPixel, base.worldPerPixel);
  assert.deepEqual(rolled.size, base.size);
});

test('unrestricted orbit and roll stay orthonormal, fitted and invertible beyond the poles', () => {
  for (const yaw of [-4 * Math.PI, -1, 0, 2.7, 5 * Math.PI]) {
    for (const pitch of [-3 * Math.PI, -Math.PI / 2, 0, Math.PI / 2, 2.2, 4 * Math.PI]) {
      for (const roll of [-2 * Math.PI, -0.7, 0, Math.PI / 2, 7.1]) {
        const camera = { ...defaultVolumeCamera(), yaw, pitch, roll };
        const matrix = volumeCameraMatrices([410, 80, 160], 390, 844, camera);
        const direction = matrix.eye.map((v, i) => (v - matrix.target[i]) / 4);
        for (const axis of [matrix.right, matrix.up, direction]) near(Math.hypot(...axis), 1);
        near(dot(matrix.right, matrix.up), 0);
        near(dot(matrix.right, direction), 0);
        near(dot(matrix.up, direction), 0);
        cross(matrix.right, matrix.up).forEach((v, i) => near(v, direction[i]));
        for (const point of [...VOLUME_CORNERS, [0.17, 0.63, 0.42]]) {
          const projected = projectVolumePoint(matrix.mvp, point);
          assert.ok(projected.every((v) => Number.isFinite(v) && Math.abs(v) <= 1));
          projectVolumePoint(matrix.inverse, projected).forEach((v, i) => near(v, point[i], 1e-9));
        }
        for (const angle of ['yaw', 'pitch', 'roll']) {
          const rotated = volumeCameraMatrices([410, 80, 160], 390, 844,
            { ...camera, [angle]: camera[angle] + 2 * Math.PI });
          rotated.mvp.forEach((v, i) => near(v, matrix.mvp[i]));
        }
      }
    }
  }
});

test('crossing either pitch pole is continuous with no world-up flip', () => {
  for (const pole of [-Math.PI / 2, Math.PI / 2, 3 * Math.PI / 2]) {
    const before = volumeCameraMatrices([4, 5, 6], 800, 600,
      { ...defaultVolumeCamera(), pitch: pole - 1e-7, roll: 0.4 });
    const after = volumeCameraMatrices([4, 5, 6], 800, 600,
      { ...defaultVolumeCamera(), pitch: pole + 1e-7, roll: 0.4 });
    for (const key of ['right', 'up', 'eye']) {
      before[key].forEach((v, i) => near(v, after[key][i], 1e-6));
    }
  }
});

test('rolled and upside-down cameras retain screen-plane pan and zoom distances', () => {
  for (const pitch of [0, Math.PI / 2, Math.PI, -2.3]) for (const roll of [0, 0.7, Math.PI / 2]) {
    const camera = { ...defaultVolumeCamera(), yaw: 7.4, pitch, roll, zoom: 1.8 };
    const base = volumeCameraMatrices([120, 80, 160], 390, 844, camera);
    const panned = volumeCameraMatrices([120, 80, 160], 390, 844,
      { ...camera, panX: -37 * base.worldPerPixel, panY: 19 * base.worldPerPixel });
    const centre = projectVolumePoint(panned.mvp, [0.5, 0.5, 0.5]);
    near(centre[0] * 390 / 2, 37);
    near(-centre[1] * 844 / 2, 19);
    const zoomed = volumeCameraMatrices([120, 80, 160], 390, 844, { ...camera, zoom: 3.6 });
    near(zoomed.worldPerPixel, base.worldPerPixel / 2);
  }
});
