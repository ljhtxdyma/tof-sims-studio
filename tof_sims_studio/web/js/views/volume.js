/* Display-only WebGL2 ion-volume workspace. Data remains in raw counts;
 * camera/transfer controls never change the server integration or payload. */
import { RequestScope, scopedJob, withJobActivity } from '../async-state.js';
import { api } from '../api.js';
import { COLORMAPS } from '../components/ion-image.js';
import { defaultVolumeCamera, volumeCameraMatrices, volumeView, volumeAxisLabels } from '../components/volume-camera.js';
import { RenderQueue } from '../components/render-queue.js';
import { t } from '../i18n.js';
import { store } from '../store.js';
import { integrationWindow } from './peaks.js';

const VERT = `#version 300 es
layout(location=0) in vec2 aPos;
out vec2 vNdc;
void main() { vNdc = aPos; gl_Position = vec4(aPos, 0.0, 1.0); }`;
const VERT_LINE = `#version 300 es
layout(location=0) in vec3 aPos;
uniform mat4 uMvp;
void main() { gl_Position = uMvp * vec4(aPos, 1.0); }`;
const FRAG_LINE = `#version 300 es
precision highp float;
out vec4 fragColor;
void main() { fragColor = vec4(0.55, 0.65, 0.77, 1.0); }`;
const FRAG = `#version 300 es
precision highp float;
precision highp sampler3D;
uniform sampler3D uVolume;
uniform sampler2D uCmap;
uniform mat4 uInvMvp;
uniform int uMode;
uniform float uThreshold;
uniform vec3 uShape;
uniform vec3 uDisplaySize;
uniform float uStep;
uniform vec2 uContrast;
uniform float uGamma;
uniform float uOpacity;
uniform vec2 uCycleClip;
in vec2 vNdc;
out vec4 fragColor;
const vec3 background = vec3(0.071, 0.086, 0.110);
bool intersectBox(vec3 ro, vec3 rd, out float t0, out float t1) {
  t0 = -1e20; t1 = 1e20;
  for (int i = 0; i < 3; i++) {
    float low = i == 2 ? uCycleClip.x : 0.0;
    float high = i == 2 ? uCycleClip.y : 1.0;
    if (abs(rd[i]) < 1e-8) { if (ro[i] < low || ro[i] > high) return false; }
    else {
      float a = (low - ro[i]) / rd[i]; float b = (high - ro[i]) / rd[i];
      t0 = max(t0, min(a, b)); t1 = min(t1, max(a, b));
    }
  }
  return t1 > max(t0, 0.0);
}
vec3 colorFor(float count) {
  float normalized = clamp((count - uContrast.x) / max(uContrast.y - uContrast.x, 1e-20), 0.0, 1.0);
  return texture(uCmap, vec2(pow(normalized, uGamma), 0.5)).rgb;
}
float sampleCount(vec3 p) {
  // Keep both crop faces inside their selected voxel centres. Sampling exactly
  // on the upper edge otherwise leaks the next excluded nearest-filtered layer.
  p.z = clamp(p.z, uCycleClip.x + 0.5 / uShape.z, uCycleClip.y - 0.5 / uShape.z);
  return texture(uVolume, p).r;
}
vec3 sampleGradient(vec3 p) {
  vec3 h = 1.0 / uShape;
  return vec3(texture(uVolume, p + vec3(h.x,0,0)).r - texture(uVolume, p - vec3(h.x,0,0)).r,
    texture(uVolume, p + vec3(0,h.y,0)).r - texture(uVolume, p - vec3(0,h.y,0)).r,
    texture(uVolume, p + vec3(0,0,h.z)).r - texture(uVolume, p - vec3(0,0,h.z)).r) / (h * uDisplaySize);
}
void main() {
  vec4 nearPoint = uInvMvp * vec4(vNdc, -1.0, 1.0);
  vec4 farPoint = uInvMvp * vec4(vNdc, 1.0, 1.0);
  vec3 ro = nearPoint.xyz / nearPoint.w;
  vec3 rd = normalize(farPoint.xyz / farPoint.w - ro);
  float t0; float t1;
  fragColor = vec4(background, 1.0);
  if (!intersectBox(ro, rd, t0, t1)) return;
  t0 = max(t0, 0.0);
  if (uMode == 0) {
    float best = 0.0;
    for (float pos = t0; pos <= t1; pos += uStep) best = max(best, sampleCount(ro + rd * pos));
    // Only zero is empty: a count of one remains visible even beside a very bright voxel.
    if (best <= 0.0 || best <= uContrast.x) return;
    fragColor = vec4(mix(background, colorFor(best), uOpacity), 1.0);
  } else {
    for (float pos = t0; pos <= t1; pos += uStep) {
      vec3 p = ro + rd * pos; float count = sampleCount(p);
      if (count > 0.0 && count >= uThreshold && count > uContrast.x) {
        vec3 gradient = sampleGradient(p);
        vec3 worldRay = normalize(rd * uDisplaySize);
        vec3 normal = length(gradient) > 0.0 ? -normalize(gradient) : -worldRay;
        float light = 0.4 + 0.6 * max(dot(normal, -worldRay), 0.0);
        fragColor = vec4(mix(background, colorFor(count) * light, uOpacity), 1.0);
        return;
      }
    }
  }
}`;

const scope = new RequestScope(() => store.datasetRevision);
let viewEl = null, canvas = null, gl = null, program = null, lineProgram = null;
let texture = null, cmapTexture = null, quadBuffer = null, lineBuffer = null;
let uniforms = {}, resizeObserver = null, unsubscribers = [], dragging = null;
let volumePayload = null, volumeWindow = null, volumeLabel = '', totalCounts = '0';
let shape = [1, 1, 1], maxVoxel = 0, camera = defaultVolumeCamera();
let mode = 0, thresholdPct = 25, contrast = [0, 1], gamma = 0.45, opacity = 1, visible = true;
let colormap = 'inferno', phase = 'empty', statusDetail = '', contextLost = false, contrastError = false;
let completedView = null, volumeRevision = null, pendingVolumeKey = null;
let cycleClip = [1, 1], showBounds = true, showAxes = true, resolution = 1;
let renderQueue = null, renderState = { pending: false, elapsed: 0, completed: 0 };
let zoomError = false;
let graphicsError = null;
const phaseMessages = { empty: 'err.no.dataset', surface: '3d.need.depth', working: '3d.data.preparing',
  done: '3d.data.ready', cancelled: 'job.cancelled', unavailable: '3d.webgl.unavailable', lost: '3d.context.lost', error: 'job.failed' };

function currentVolumeKey() {
  const dataset = store.dataset;
  if (!dataset?.is_depth_profile || store.loadingDataset || dataset.analysis_supported === false) return null;
  const window = store.selectedPeak ? integrationWindow(store.selectedPeak) : dataset.mass_range_amu;
  if (!Array.isArray(window) || window.length !== 2 || !window.every(Number.isFinite)) return null;
  return JSON.stringify([store.datasetRevision, ...window]);
}
// One valid CPU volume at most, shared by language/view remounts. These module
// subscriptions also invalidate it while the 3D view is not mounted.
for (const topic of ['dataset', 'datasetRevision', 'loadingDataset', 'selectedPeak']) {
  store.on(topic, () => {
    if (completedView && completedView.key !== currentVolumeKey()) completedView = null;
  });
}
function rememberCompletedView() {
  const key = currentVolumeKey();
  if (!['done', 'error', 'lost', 'unavailable'].includes(phase) || !volumePayload || !volumeWindow || volumeRevision !== store.datasetRevision
      || key !== JSON.stringify([volumeRevision, ...volumeWindow])) { completedView = null; return; }
  completedView = { key, payload: volumePayload, window: [...volumeWindow], label: volumeLabel,
    camera: { ...camera }, mode, thresholdPct, contrast: [...contrast], gamma, opacity, visible, colormap,
    cycleClip: [...cycleClip], showBounds, showAxes, resolution, shape: [...shape], maxVoxel, totalCounts,
    phase: phase === 'lost' ? 'error' : phase, statusDetail,
    graphicsError: phase === 'lost' ? { messageKey: '3d.context.lost' } : graphicsError && { ...graphicsError } };
}

export function mount(container) {
  if (completedView?.key !== currentVolumeKey()) completedView = null;
  const cached = completedView;
  scope.renew(); camera = defaultVolumeCamera();
  mode = 0; thresholdPct = 25; contrast = [0, 1]; gamma = 0.45; opacity = 1; visible = true;
  colormap = 'inferno'; phase = 'empty'; contextLost = false; contrastError = false; maxVoxel = 0; shape = [1, 1, 1];
  volumePayload = null; volumeWindow = null; volumeRevision = null; pendingVolumeKey = null; volumeLabel = ''; totalCounts = '0'; statusDetail = '';
  cycleClip = [1, 1]; showBounds = true; showAxes = true; resolution = 1;
  renderState = { pending: false, elapsed: 0, completed: 0 };
  zoomError = false; graphicsError = null;
  if (cached) {
    camera = { ...cached.camera }; mode = cached.mode; thresholdPct = cached.thresholdPct;
    contrast = [...cached.contrast]; gamma = cached.gamma; opacity = cached.opacity;
    visible = cached.visible; colormap = cached.colormap;
    cycleClip = [...cached.cycleClip]; showBounds = cached.showBounds; showAxes = cached.showAxes; resolution = cached.resolution;
    volumePayload = cached.payload; volumeWindow = [...cached.window]; volumeRevision = store.datasetRevision;
    volumeLabel = cached.label; shape = [...cached.shape]; maxVoxel = cached.maxVoxel; totalCounts = cached.totalCounts;
    phase = cached.phase; statusDetail = cached.statusDetail; graphicsError = cached.graphicsError && { ...cached.graphicsError };
  }
  viewEl = document.createElement('div');
  viewEl.className = 'volume-workspace';
  viewEl.innerHTML = `
    <aside class="panel volume-sidebar">
      <div class="ctx-bar"><b data-i18n="3d.controls">${t('3d.controls')}</b><span data-i18n="3d.live">${t('3d.live')}</span></div>
      <div class="volume-controls">
        <section class="volume-control-group">
          <b data-i18n="3d.layers">${t('3d.layers')}</b>
          <label class="volume-layer-toggle"><input type="checkbox" class="vol-visible" checked><span data-i18n="3d.visible">${t('3d.visible')}</span></label>
          <strong class="vol-layer-name">—</strong><div class="vol-dimensions"></div><div class="vol-counts"></div>
        </section>
        <section class="volume-control-group volume-transfer-group">
          <b data-i18n="3d.rendering">${t('3d.rendering')}</b>
          <div class="volume-modes"><label><input type="radio" name="vol-mode" value="0" checked> MIP</label><label><input type="radio" name="vol-mode" value="1"> ISO</label></div>
          <label class="iso-ctl"><span data-i18n="3d.threshold">${t('3d.threshold')}</span><output class="thr-label"></output><input type="range" class="ctl-thr" min="1" max="99" value="25" disabled></label>
          <p class="vol-mode-hint"></p>
          <label class="volume-field"><span data-i18n="3d.colormap">${t('3d.colormap')}</span><select class="vol-colormap">${Object.keys(COLORMAPS).map((name) => `<option value="${name}">${name}</option>`).join('')}</select></label>
          <div class="volume-field"><span data-i18n="3d.contrast">${t('3d.contrast')}</span><div class="volume-contrast-inputs"><label><span data-i18n="3d.minimum">${t('3d.minimum')}</span><input type="number" class="vol-contrast-min" min="0" value="0" step="any"></label><label><span data-i18n="3d.maximum">${t('3d.maximum')}</span><input type="number" class="vol-contrast-max" min="0" value="1" step="any"></label></div></div>
          <button class="btn vol-contrast-reset" data-i18n="3d.contrast.reset">${t('3d.contrast.reset')}</button>
          <div class="vol-control-error" role="status"></div>
          <label class="volume-range"><span data-i18n="3d.gamma">${t('3d.gamma')}</span><output class="vol-gamma-label"></output><input class="vol-gamma" type="range" min="0.1" max="3" step="0.05" value="0.45"></label>
          <p class="vol-transfer-note" role="status" hidden></p>
          <button class="btn vol-contrast-headroom" hidden data-i18n="3d.contrast.headroom">${t('3d.contrast.headroom')}</button>
          <label class="volume-range"><span data-i18n="3d.opacity">${t('3d.opacity')}</span><output class="vol-opacity-label"></output><input class="vol-opacity" type="range" min="0" max="100" step="1" value="100"></label>
          <div class="vol-colorbar" aria-hidden="true"></div><div class="volume-legend-labels"><span class="vol-legend-min"></span><span class="vol-legend-max"></span></div>
        </section>
        <section class="volume-control-group">
          <b data-i18n="3d.geometry">${t('3d.geometry')}</b>
          <label class="volume-range"><span data-i18n="3d.depth.scale">${t('3d.depth.scale')}</span><output class="vol-depth-scale-label"></output><input class="vol-depth-scale" type="range" min="0.1" max="4" step="0.1" value="1"></label>
          <label class="volume-range"><span data-i18n="3d.clip.start">${t('3d.clip.start')}</span><output class="vol-clip-start-label"></output><input class="vol-clip-start" type="range" min="1" max="1" step="1" value="1"></label>
          <label class="volume-range"><span data-i18n="3d.clip.end">${t('3d.clip.end')}</span><output class="vol-clip-end-label"></output><input class="vol-clip-end" type="range" min="1" max="1" step="1" value="1"></label>
          <button class="btn vol-clip-reset" data-i18n="3d.clip.reset">${t('3d.clip.reset')}</button>
          <p data-i18n="3d.clip.note">${t('3d.clip.note')}</p>
          <p data-i18n="3d.index.note">${t('3d.index.note')}</p>
        </section>
        <section class="volume-control-group">
          <b data-i18n="3d.camera">${t('3d.camera')}</b>
          ${['yaw', 'pitch', 'roll'].map((axis) => `<label class="volume-range"><span data-i18n="3d.${axis}">${t(`3d.${axis}`)}</span><output class="vol-${axis}-label"></output><input class="vol-${axis}" type="range" min="-180" max="180" step="1" value="0"></label>`).join('')}
          <label class="volume-field"><span data-i18n="3d.zoom">${t('3d.zoom')}</span><input class="vol-zoom" type="number" min="15" max="1200" step="any" value="100" aria-describedby="vol-camera-error"></label>
          <div id="vol-camera-error" class="vol-control-error vol-camera-error" role="status"></div>
          <label class="volume-layer-toggle"><input class="vol-bounds" type="checkbox" checked><span data-i18n="3d.bounds">${t('3d.bounds')}</span></label>
          <label class="volume-layer-toggle"><input class="vol-axes" type="checkbox" checked><span data-i18n="3d.axes.visible">${t('3d.axes.visible')}</span></label>
          <label class="volume-field"><span data-i18n="3d.resolution">${t('3d.resolution')}</span><select class="vol-resolution"><option value="0.5" data-i18n="3d.resolution.fast">${t('3d.resolution.fast')}</option><option value="1" selected data-i18n="3d.resolution.standard">${t('3d.resolution.standard')}</option><option value="2" data-i18n="3d.resolution.fine">${t('3d.resolution.fine')}</option></select></label>
        </section>
      </div>
    </aside>
    <section class="panel volume-stage">
      <div class="ctx-bar volume-toolbar"><b data-i18n="view.3d">${t('view.3d')}</b><div class="volume-view-buttons"><button class="btn" data-vol-view="iso">3D</button><button class="btn" data-vol-view="xy">XY</button><button class="btn" data-vol-view="xz">X–cycle</button><button class="btn" data-vol-view="yz">Y–cycle</button></div><button class="btn vol-reset" data-i18n="3d.reset">${t('3d.reset')}</button><button class="btn vol-zoom-out" aria-label="${t('3d.zoom.out')}">−</button><button class="btn vol-zoom-in" aria-label="${t('3d.zoom.in')}">+</button></div>
      <div class="volume-statusbar"><span class="vol-status" role="status"></span><button class="btn vol-retry" hidden data-i18n="action.retry">${t('action.retry')}</button><span class="vol-zoom-label"></span></div>
      <div class="vol-box" aria-busy="false"><div class="vol-empty"></div><div class="vol-render-status" role="status" hidden></div><svg class="vol-axis-overlay" viewBox="0 0 170 116" aria-label="${t('3d.axes')}"></svg></div>
      <div class="hint-strip vol-hint" data-i18n="3d.interaction">${t('3d.interaction')}</div>
    </section>`;
  container.appendChild(viewEl);
  canvas = document.createElement('canvas');
  canvas.style.cssText = 'width:100%;height:100%;display:block;touch-action:none';
  canvas.tabIndex = 0;
  viewEl.querySelector('.vol-box').appendChild(canvas);
  if (typeof requestAnimationFrame === 'function') {
    renderQueue = new RenderQueue({ draw: drawFrame, onState: updateRenderState, onError: reportGlError });
  }
  restoreControlValues();
  bindControls(); bindCamera(); refreshLabels();
  const mountedCanvas = canvas;
  canvas.addEventListener('webglcontextlost', (event) => {
    if (canvas !== mountedCanvas || !viewEl) return;
    event.preventDefault(); contextLost = true; scope.renew(); dragging = null; renderQueue?.reset();
    clearGlHandles(); phase = 'lost'; refreshLabels(); publishState();
  });
  canvas.addEventListener('webglcontextrestored', () => {
    if (canvas !== mountedCanvas || !viewEl) return;
    contextLost = false;
    try {
      initGl();
      if (volumePayload && volumeRevision === store.datasetRevision
          && currentVolumeKey() === JSON.stringify([volumeRevision, ...volumeWindow])) {
        uploadTexture(volumePayload, false); phase = 'done'; graphicsError = null; refreshLabels(); render();
      } else { clearVolume(); refresh(); }
    } catch (error) { reportGlError(error); }
  });
  gl = canvas.getContext('webgl2', { antialias: true });
  if (gl) {
    try {
      // A remount is navigation, not consent to retry failed graphics. Keep
      // valid data/settings and the diagnostic, but rebuild GPU resources only
      // on explicit Retry. No old context, texture or fence is cached.
      if (!cached || cached.phase === 'done') {
        initGl();
        if (cached) { uploadTexture(cached.payload, false); phase = 'done'; }
      }
      refreshLabels(); render();
    } catch (error) { reportGlError(error); }
  } else { phase = 'unavailable'; refreshLabels(); }
  resizeObserver = new ResizeObserver(() => render());
  resizeObserver.observe(viewEl.querySelector('.vol-box'));
  unsubscribers.push(store.on('dataset', () => {
    scope.renew(); clearVolume();
    // Dataset availability cannot cure an absent/lost/failed graphics context.
    if (contextLost) phase = 'lost';
    else if (!gl) phase = 'unavailable';
    else if (program) phase = 'empty';
    refreshLabels(); render(); refresh();
  }));
  unsubscribers.push(store.on('selectedPeak', onPeakSelected));
  unsubscribers.push(store.on('langchange', () => { refreshLabels(); render(); }));
  refresh();
}

export function unmount() {
  rememberCompletedView();
  renderQueue?.dispose(); renderQueue = null;
  scope.dispose(); resizeObserver?.disconnect(); resizeObserver = null;
  unsubscribers.forEach((off) => off()); unsubscribers = [];
  releaseGl();
  viewEl?.remove(); viewEl = null; canvas = null; gl = null;
  volumePayload = null; volumeWindow = null; volumeRevision = null; pendingVolumeKey = null; dragging = null;
}

function clearGlHandles() {
  texture = null; cmapTexture = null; program = null; lineProgram = null;
  quadBuffer = null; lineBuffer = null; uniforms = {};
}
function releaseGl() {
  renderQueue?.reset();
  if (gl && !contextLost) {
    if (texture) gl.deleteTexture(texture);
    if (cmapTexture) gl.deleteTexture(cmapTexture);
    if (program) gl.deleteProgram(program);
    if (lineProgram) gl.deleteProgram(lineProgram);
    if (quadBuffer) gl.deleteBuffer(quadBuffer);
    if (lineBuffer) gl.deleteBuffer(lineBuffer);
  }
  clearGlHandles();
}
function clearVolume() {
  renderQueue?.reset();
  if (texture && gl && !contextLost) gl.deleteTexture(texture);
  texture = null; volumePayload = null; volumeWindow = null; volumeLabel = '';
  volumeRevision = null; completedView = null; pendingVolumeKey = null;
  shape = [1, 1, 1]; maxVoxel = 0; totalCounts = '0'; cycleClip = [1, 1];
}
function reportGlError(error) {
  releaseGl(); completedView = null; phase = 'error';
  graphicsError = { messageKey: error.code === 'RENDER_TIMEOUT' ? '3d.render.timeout'
    : error.code === 'RENDER_FAILED' ? '3d.render.failed' : null };
  statusDetail = error.message; refreshLabels();
}
function retryRendering() {
  if (!viewEl || !canvas || contextLost || store.loadingDataset
      || !['error', 'unavailable', 'cancelled'].includes(phase)) return;
  try {
    releaseGl();
    gl = canvas.getContext('webgl2', { antialias: true });
    if (!gl) { phase = 'unavailable'; refreshLabels(); return; }
    initGl();
    if (volumePayload && volumeRevision === store.datasetRevision
        && currentVolumeKey() === JSON.stringify([volumeRevision, ...volumeWindow])) {
      uploadTexture(volumePayload, false); phase = 'done'; statusDetail = ''; graphicsError = null;
      refreshLabels(); render();
    } else { clearVolume(); phase = 'empty'; graphicsError = null; refreshLabels(); refresh(); }
  } catch (error) { reportGlError(error); }
}
function peakLabel(peak) {
  return peak.formula || peak.label || `${Number(peak.apex_mass ?? peak.mass).toFixed(3)} m/z`;
}
async function onPeakSelected(peak) {
  if (!store.dataset?.is_depth_profile || store.loadingDataset || store.dataset.analysis_supported === false) return;
  const [lo, hi] = peak ? integrationWindow(peak) : store.dataset.mass_range_amu;
  const label = peak ? peakLabel(peak) : 'TIC';
  if (volumePayload && volumeRevision === store.datasetRevision && volumeWindow?.[0] === lo && volumeWindow?.[1] === hi) {
    volumeLabel = label; refreshLabels(); return;
  }
  await buildVolume(peak ? peak.apex_mass ?? peak.mass : (lo + hi) / 2, lo, hi, label);
}
async function buildVolume(mass, lo, hi, label) {
  if (!viewEl || !program || contextLost || store.loadingDataset) return;
  const key = JSON.stringify([store.datasetRevision, lo, hi]);
  if (phase === 'working' && pendingVolumeKey === key) { volumeLabel = label; refreshLabels(); return; }
  const ticket = scope.renew(), revision = store.datasetRevision;
  clearVolume(); volumeLabel = label; pendingVolumeKey = key;
  phase = 'working'; statusDetail = ''; graphicsError = null; refreshLabels(); render();
  try {
    await withJobActivity('volume', ticket, async (activity) => {
    const job = await scopedJob(api, () => api.volume(mass, lo, hi), ticket, (progress) => {
      statusDetail = `${Math.round((progress.progress || 0) * 100)}%`; refreshLabels();
    }, { activity });
    if (!ticket.current() || !job) return;
    if (job.status === 'failed') { phase = 'error'; statusDetail = job.error || t('job.failed'); refreshLabels(); return; }
    if (job.status === 'cancelled' || job.result?.stale) { phase = 'cancelled'; refreshLabels(); return; }
    const payload = await api.volumePayload({ signal: ticket.signal });
    if (!ticket.current()) return;
    uploadTexture(payload, true);
    volumePayload = payload; volumeWindow = [lo, hi]; volumeRevision = revision;
    camera = defaultVolumeCamera(); phase = 'done'; statusDetail = '';
    refreshLabels(); render();
    });
  } catch (error) {
    if (ticket.current()) { phase = 'error'; statusDetail = error.message; refreshLabels(); }
  } finally {
    if (ticket.current()) pendingVolumeKey = null;
  }
}

function restoreControlValues() {
  const query = (selector) => viewEl.querySelector(selector);
  query('.vol-visible').checked = visible;
  viewEl.querySelectorAll('input[name="vol-mode"]').forEach((radio) => { radio.checked = Number(radio.value) === mode; });
  query('.ctl-thr').value = String(thresholdPct);
  query('.vol-colormap').value = colormap;
  query('.vol-contrast-min').value = String(contrast[0]); query('.vol-contrast-max').value = String(contrast[1]);
  query('.vol-gamma').value = String(gamma); query('.vol-opacity').value = String(opacity * 100);
  query('.vol-depth-scale').value = String(camera.depthScale);
  query('.vol-bounds').checked = showBounds; query('.vol-axes').checked = showAxes;
  query('.vol-resolution').value = String(resolution);
}
function refresh() {
  if (!viewEl || !gl || !program || contextLost) return;
  const dataset = store.dataset;
  if (!dataset || store.loadingDataset || dataset.analysis_supported === false) { phase = 'empty'; refreshLabels(); render(); return; }
  if (!dataset.is_depth_profile) { phase = 'surface'; refreshLabels(); render(); return; }
  if (store.selectedPeak) { onPeakSelected(store.selectedPeak); return; }
  if (!volumePayload) {
    const [lo, hi] = dataset.mass_range_amu;
    buildVolume((lo + hi) / 2, lo, hi, 'TIC');
  }
}

function refreshLabels() {
  if (!viewEl) return;
  // Dynamic labels are refreshed without restarting a volume job on language change.
  viewEl.querySelectorAll('[data-i18n]').forEach((el) => { const key = el.getAttribute?.('data-i18n'); if (key) el.textContent = t(key); });
  const query = (s) => viewEl.querySelector(s);
  refreshStatusLabels();
  query('.vol-layer-name').textContent = volumeLabel || '—';
  query('.vol-dimensions').textContent = volumePayload ? `${shape[2]} X × ${shape[1]} Y × ${shape[0]} ${t('3d.sampled.cycles')}` : '—';
  const cycles = volumePayload?.cycle_indices;
  query('.vol-counts').textContent = volumePayload ? `${totalCounts} ${t('3d.counts')}${cycles?.length ? ` · ${t('3d.cycle.range')} ${cycles[0]}–${cycles.at(-1)}` : ''}` : '';
  query('.ctl-thr').disabled = mode !== 1;
  query('.thr-label').textContent = `${thresholdPct}% · ${(maxVoxel * thresholdPct / 100).toLocaleString(undefined, { maximumFractionDigits: 2 })} ${t('3d.counts')}`;
  query('.vol-mode-hint').textContent = t(mode === 0 ? '3d.mode.mip' : '3d.mode.iso');
  query('.vol-control-error').textContent = contrastError ? t('3d.contrast.invalid') : '';
  query('.vol-gamma-label').textContent = gamma.toFixed(2);
  const binary = phase === 'done' && maxVoxel === 1;
  const binaryClipped = binary && (contrast[0] >= 1 || contrast[1] <= 1);
  query('.vol-transfer-note').hidden = !binary;
  query('.vol-transfer-note').textContent = binary ? t(binaryClipped ? '3d.binary.clipped' : '3d.binary.display') : '';
  query('.vol-contrast-headroom').hidden = !binaryClipped;
  query('.vol-opacity-label').textContent = `${Math.round(opacity * 100)}%`;
  query('.vol-depth-scale-label').textContent = `${camera.depthScale.toFixed(1)}×`;
  query('.vol-depth-scale').value = String(camera.depthScale);
  for (const axis of ['yaw', 'pitch', 'roll']) {
    const degrees = ((camera[axis] || 0) * 180 / Math.PI + 180) % 360;
    let normalized = ((degrees + 360) % 360) - 180;
    if (normalized === -180 && camera[axis] > 0) normalized = 180;
    query(`.vol-${axis}`).value = String(normalized);
    query(`.vol-${axis}-label`).textContent = `${Math.round(normalized)}°`;
  }
  if (document.activeElement !== query('.vol-zoom')) query('.vol-zoom').value = String(Math.round(camera.zoom * 100));
  query('.vol-zoom').setAttribute?.('aria-invalid', String(zoomError));
  query('.vol-camera-error').textContent = zoomError ? t('3d.zoom.invalid') : '';
  for (const [i, endpoint] of ['start', 'end'].entries()) {
    const input = query(`.vol-clip-${endpoint}`);
    input.max = String(shape[0]); input.value = String(cycleClip[i]); input.disabled = !volumePayload || shape[0] <= 1;
    query(`.vol-clip-${endpoint}-label`).textContent = volumePayload ? `cycle ${cycles?.[cycleClip[i] - 1] ?? cycleClip[i] - 1} (${cycleClip[i]}/${shape[0]})` : '—';
  }
  query('.vol-axis-overlay').style.display = showAxes ? '' : 'none';
  query('.vol-legend-min').textContent = `${contrast[0]} ${t('3d.counts')}`;
  query('.vol-legend-max').textContent = `${contrast[1]} ${t('3d.counts')}`;
  query('.vol-zoom-in').setAttribute?.('aria-label', t('3d.zoom.in'));
  query('.vol-zoom-out').setAttribute?.('aria-label', t('3d.zoom.out'));
  query('.vol-axis-overlay').setAttribute?.('aria-label', t('3d.axes'));
  const empty = query('.vol-empty');
  empty.hidden = phase === 'done' && maxVoxel > 0 && visible;
  empty.textContent = phase === 'done' ? t(!visible ? '3d.hidden' : '3d.zero') : t(phaseMessages[phase] || 'job.failed');
  if (phase === 'unavailable') empty.textContent = t('3d.webgl.required');
  if (phase === 'error') empty.textContent = errorDescription();
  query('.vol-colorbar').style.background = legendGradient();
  publishState();
}
function refreshStatusLabels() {
  if (!viewEl) return;
  const label = phase === 'error' && graphicsError ? '3d.render.error' : phaseMessages[phase] || 'job.failed';
  const description = errorDescription();
  const detail = phase === 'done' ? ` · ${volumeLabel}${renderState.pending ? ` · ${t('3d.render.updating')}` : ''}`
    : description ? ` · ${description}` : '';
  viewEl.querySelector('.vol-status').textContent = `${t(label)}${detail}`;
  const retry = viewEl.querySelector('.vol-retry');
  const hidden = !['error', 'unavailable', 'cancelled'].includes(phase);
  if (hidden && document.activeElement === retry) canvas?.focus();
  retry.hidden = hidden;
  viewEl.querySelector('.vol-zoom-label').textContent = `${t('3d.zoom.display')} ${Math.round(camera.zoom * 100)}%`;
}
function errorDescription() { return graphicsError?.messageKey ? t(graphicsError.messageKey) : statusDetail; }
function legendGradient() {
  const stops = COLORMAPS[colormap];
  return `linear-gradient(to right, ${Array.from({ length: 25 }, (_, i) => {
    const value = Math.pow(i / 24, gamma) * (stops.length - 1);
    const index = Math.min(stops.length - 2, Math.floor(value));
    const fraction = value - index;
    const rgb = stops[index].map((v, c) => Math.round(v + fraction * (stops[index + 1][c] - v)));
    return `rgb(${rgb.join(',')}) ${i / 24 * 100}%`;
  }).join(', ')})`;
}
function publishState(matrices = null) {
  if (!viewEl) return;
  Object.assign(viewEl.querySelector('.vol-box').dataset, {
    cameraYaw: String(camera.yaw), cameraPitch: String(camera.pitch), cameraRoll: String(camera.roll || 0), cameraZoom: String(camera.zoom),
    cameraPanX: String(camera.panX), cameraPanY: String(camera.panY), view: camera.view,
    aspect: String(matrices?.aspect ?? ((canvas?.clientWidth || 1) / (canvas?.clientHeight || 1))),
    contrastMin: String(contrast[0]), contrastMax: String(contrast[1]), gamma: String(gamma),
    opacity: String(opacity), visible: String(visible), depthScale: String(camera.depthScale),
    mode: mode === 0 ? 'mip' : 'iso', threshold: String(maxVoxel * thresholdPct / 100),
    colormap, phase, maxVoxel: String(maxVoxel), totalCounts, context: contextLost ? 'lost' : gl ? 'ready' : 'unavailable',
    axisUnits: 'pixel,pixel,sampled cycle', shape: shape.join(','),
    cycleClip: cycleClip.join(','), showBounds: String(showBounds), showAxes: String(showAxes), resolution: String(resolution),
    renderPending: String(renderState.pending), renderedFrames: String(renderState.completed),
  });
}

function compile(type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source); gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const message = gl.getShaderInfoLog(shader); gl.deleteShader(shader); throw new Error(`Shader: ${message}`);
  }
  return shader;
}
function makeProgram(vertex, fragment) {
  let result = null, vs = null, fs = null;
  try {
    vs = compile(gl.VERTEX_SHADER, vertex); fs = compile(gl.FRAGMENT_SHADER, fragment);
    result = gl.createProgram(); gl.attachShader(result, vs); gl.attachShader(result, fs); gl.linkProgram(result);
    if (!gl.getProgramParameter(result, gl.LINK_STATUS)) throw new Error(`Link: ${gl.getProgramInfoLog(result)}`);
    return result;
  } catch (error) { if (result) gl.deleteProgram(result); throw error; }
  finally { if (vs) gl.deleteShader(vs); if (fs) gl.deleteShader(fs); }
}
function initGl() {
  program = makeProgram(VERT, FRAG); lineProgram = makeProgram(VERT_LINE, FRAG_LINE);
  quadBuffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, quadBuffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  for (const name of ['uVolume', 'uCmap', 'uInvMvp', 'uMode', 'uThreshold', 'uShape', 'uDisplaySize', 'uStep', 'uContrast', 'uGamma', 'uOpacity', 'uCycleClip']) uniforms[name] = gl.getUniformLocation(program, name);
  const corners = Array.from({ length: 8 }, (_, i) => [i & 1, (i >> 1) & 1, (i >> 2) & 1]);
  const edges = [[0,1],[2,3],[4,5],[6,7],[0,2],[1,3],[4,6],[5,7],[0,4],[1,5],[2,6],[3,7]];
  lineBuffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, lineBuffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(edges.flatMap(([a, b]) => [...corners[a], ...corners[b]])), gl.STATIC_DRAW);
  uploadColormap(); render();
}
function uploadColormap() {
  if (!gl || contextLost) return;
  const stops = COLORMAPS[colormap]; const data = new Uint8Array(256 * 4);
  for (let i = 0; i < 256; i++) {
    const scaled = i / 255 * (stops.length - 1), index = Math.min(stops.length - 2, Math.floor(scaled)), fraction = scaled - index;
    for (let c = 0; c < 3; c++) data[i * 4 + c] = Math.round(stops[index][c] + (stops[index + 1][c] - stops[index][c]) * fraction);
    data[i * 4 + 3] = 255;
  }
  if (!cmapTexture) cmapTexture = gl.createTexture();
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, cmapTexture);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.activeTexture(gl.TEXTURE0);
}
function uploadTexture(payload, resetContrast) {
  if (!Array.isArray(payload.shape) || payload.shape.length !== 3 || payload.shape.some((n) => !Number.isInteger(n) || n < 1)) throw new Error(t('3d.invalid.volume'));
  const binary = atob(payload.data_b64), voxels = payload.shape.reduce((a, b) => a * b, 1);
  if (binary.length !== voxels * 4) throw new Error(t('3d.invalid.volume'));
  const maxDimension = gl.getParameter(gl.MAX_3D_TEXTURE_SIZE);
  if (Number.isFinite(maxDimension) && payload.shape.some((n) => n > maxDimension)) throw new Error(t('3d.volume.too.large'));
  const words = new Uint32Array(voxels), floats = new Float32Array(voxels);
  maxVoxel = 0; let sum = 0;
  for (let i = 0; i < voxels; i++) {
    words[i] = binary.charCodeAt(i * 4) | (binary.charCodeAt(i * 4 + 1) << 8) | (binary.charCodeAt(i * 4 + 2) << 16) | (binary.charCodeAt(i * 4 + 3) << 24);
    floats[i] = words[i]; maxVoxel = Math.max(maxVoxel, words[i]); sum += words[i];
  }
  totalCounts = Number.isSafeInteger(sum) ? String(sum) : words.reduce((n, value) => n + BigInt(value), 0n).toString();
  shape = [...payload.shape];
  if (texture) gl.deleteTexture(texture);
  texture = gl.createTexture(); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_3D, texture);
  gl.texImage3D(gl.TEXTURE_3D, 0, gl.R32F, shape[2], shape[1], shape[0], 0, gl.RED, gl.FLOAT, floats);
  // Nearest retains nonzero sparse voxel maxima and needs no float-filter extension.
  gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_R, gl.CLAMP_TO_EDGE);
  // Binary ion volumes need display headroom: mapping their only nonzero value
  // to exactly 1 makes pow(1, gamma) invariant, even though every frame redraws.
  // This changes the transfer function only; uploaded counts remain untouched.
  if (resetContrast) { contrast = [0, maxVoxel === 1 ? 2 : Math.max(maxVoxel, 1)]; contrastError = false; cycleClip = [1, shape[0]]; }
  viewEl.querySelector('.vol-contrast-min').value = String(contrast[0]);
  viewEl.querySelector('.vol-contrast-max').value = String(contrast[1]);
}
function render() {
  publishState();
  // Failed/lost graphics may still receive resize and control events. They
  // update desired settings, but only explicit recovery can submit a frame.
  if (!viewEl || !canvas || !gl || contextLost || !program || ['error', 'unavailable', 'lost'].includes(phase)) {
    if (renderQueue?.pending) renderQueue.reset();
    return;
  }
  if (renderQueue) renderQueue.request();
  else drawFrame();
}
function updateRenderState(state) {
  renderState = state;
  if (!viewEl) return;
  const notice = viewEl.querySelector('.vol-render-status');
  notice.hidden = !state.pending || phase !== 'done';
  notice.classList.toggle('is-slow', state.elapsed >= 250);
  const message = t(state.elapsed >= 250 ? '3d.render.delayed' : '3d.render.updating');
  if (notice.textContent !== message) notice.textContent = message;
  viewEl.querySelector('.vol-box').setAttribute('aria-busy', String(state.pending));
  refreshStatusLabels();
  publishState();
}
function drawFrame() {
  if (!gl || contextLost || !canvas || !viewEl) return;
  const dpr = resolution * Math.min(window.devicePixelRatio || 1, 2);
  const width = Math.max(1, Math.round((canvas.clientWidth || 300) * dpr));
  const height = Math.max(1, Math.round((canvas.clientHeight || 300) * dpr));
  if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
  gl.viewport(0, 0, width, height); gl.clearColor(0.071, 0.086, 0.110, 1); gl.clear(gl.COLOR_BUFFER_BIT);
  const matrices = volumeCameraMatrices(shape, width, height, camera);
  publishState(matrices); drawAxes(matrices);
  if (!program || !texture || !visible) return;
  gl.useProgram(program);
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_3D, texture); gl.uniform1i(uniforms.uVolume, 0);
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, cmapTexture); gl.uniform1i(uniforms.uCmap, 1);
  gl.uniformMatrix4fv(uniforms.uInvMvp, false, matrices.inverse);
  gl.uniform1i(uniforms.uMode, mode); gl.uniform1f(uniforms.uThreshold, maxVoxel * thresholdPct / 100);
  gl.uniform3fv(uniforms.uShape, [shape[2], shape[1], shape[0]]);
  gl.uniform3fv(uniforms.uDisplaySize, matrices.size);
  gl.uniform1f(uniforms.uStep, 0.65 / Math.max(...shape));
  gl.uniform2fv(uniforms.uContrast, contrast); gl.uniform1f(uniforms.uGamma, gamma); gl.uniform1f(uniforms.uOpacity, opacity);
  gl.uniform2fv(uniforms.uCycleClip, [(cycleClip[0] - 1) / shape[0], cycleClip[1] / shape[0]]);
  gl.bindBuffer(gl.ARRAY_BUFFER, quadBuffer); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
  // Data and bounds use exactly the same centered model/view/projection.
  if (showBounds) {
    gl.useProgram(lineProgram); gl.uniformMatrix4fv(gl.getUniformLocation(lineProgram, 'uMvp'), false, matrices.mvp);
    gl.bindBuffer(gl.ARRAY_BUFFER, lineBuffer); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0); gl.drawArrays(gl.LINES, 0, 24);
  }
  if (!renderQueue) return;
  const context = gl, sync = context.fenceSync(context.SYNC_GPU_COMMANDS_COMPLETE, 0);
  if (!sync) throw Object.assign(new Error(t('3d.render.failed')), { code: 'RENDER_FAILED' });
  context.flush();
  return {
    ready() {
      if (context.isContextLost()) return true;
      const status = context.clientWaitSync(sync, 0, 0);
      if (status === context.WAIT_FAILED) throw Object.assign(new Error(t('3d.render.failed')), { code: 'RENDER_FAILED' });
      return status === context.ALREADY_SIGNALED || status === context.CONDITION_SATISFIED;
    },
    dispose() { if (!context.isContextLost()) context.deleteSync(sync); },
  };
}
function drawAxes(matrices) {
  const colors = ['#ff8585', '#8add98', '#82b5ff'];
  viewEl.querySelector('.vol-axis-overlay').innerHTML = `<circle cx="60" cy="60" r="3" fill="#dce7f4"/>${volumeAxisLabels(matrices).map(({ label, axis, endpoint, position }) => {
    const [x, y] = endpoint, [tx, ty] = position;
    return `<line x1="60" y1="60" x2="${x}" y2="${y}" stroke="${colors[axis]}" stroke-width="2"/><circle cx="${x}" cy="${y}" r="2" fill="${colors[axis]}"/><text x="${tx}" y="${ty}" fill="${colors[axis]}" font-size="12" font-family="monospace">${label}</text>`;
  }).join('')}`;
}

function bindCamera() {
  canvas.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 && event.button !== 1) return;
    canvas.focus();
    dragging = { x: event.clientX, y: event.clientY, pan: event.shiftKey || event.button === 1, roll: event.altKey };
    canvas.setPointerCapture?.(event.pointerId);
  });
  canvas.addEventListener('pointermove', (event) => {
    if (!dragging) return;
    const dx = event.clientX - dragging.x, dy = event.clientY - dragging.y;
    if (dragging.pan || event.shiftKey) {
      const { worldPerPixel } = volumeCameraMatrices(shape, canvas.clientWidth || 300, canvas.clientHeight || 300, camera);
      camera.panX -= dx * worldPerPixel; camera.panY += dy * worldPerPixel;
    } else if (dragging.roll || event.altKey) {
      camera.roll = (camera.roll || 0) + dx * 0.008; camera.view = 'free';
    } else {
      camera.yaw += dx * 0.008; camera.pitch += dy * 0.008;
      camera.view = 'free';
    }
    dragging.x = event.clientX; dragging.y = event.clientY; refreshLabels(); render();
  });
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) canvas.addEventListener(event, () => { dragging = null; });
  canvas.addEventListener('wheel', (event) => {
    event.preventDefault();
    const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1);
    zoomBy(Math.exp(-Math.max(-500, Math.min(500, delta)) * 0.002));
  }, { passive: false });
  canvas.addEventListener('dblclick', resetCamera);
  canvas.addEventListener('keydown', (event) => {
    if (event.key === 'Home') { event.preventDefault(); resetCamera(); }
    else if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomBy(1.12); }
    else if (event.key === '-') { event.preventDefault(); zoomBy(1 / 1.12); }
    else if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) {
      event.preventDefault(); const amount = (event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 1) * Math.PI / 36;
      if (event.altKey) camera.roll = (camera.roll || 0) + amount;
      else camera[event.key === 'ArrowLeft' || event.key === 'ArrowRight' ? 'yaw' : 'pitch'] += amount;
      camera.view = 'free'; refreshLabels(); render();
    }
  });
}
function resetCamera() { camera = defaultVolumeCamera(); zoomError = false; refreshLabels(); render(); }
function zoomBy(amount) { camera.zoom = Math.min(12, Math.max(0.15, camera.zoom * amount)); refreshLabels(); render(); }
function bindControls() {
  const query = (selector) => viewEl.querySelector(selector);
  viewEl.querySelectorAll('input[name="vol-mode"]').forEach((radio) => radio.addEventListener('change', () => {
    mode = Number(radio.value); refreshLabels(); render();
  }));
  query('.ctl-thr').addEventListener('input', () => { thresholdPct = Number(query('.ctl-thr').value); refreshLabels(); render(); });
  query('.vol-visible').addEventListener('change', () => { visible = query('.vol-visible').checked; refreshLabels(); render(); });
  query('.vol-colormap').addEventListener('change', () => { colormap = query('.vol-colormap').value; uploadColormap(); refreshLabels(); render(); });
  const changeContrast = () => {
    const lowField = query('.vol-contrast-min'), highField = query('.vol-contrast-max');
    const low = Number(lowField.value), high = Number(highField.value);
    const valid = lowField.value.trim() !== '' && highField.value.trim() !== '' && Number.isFinite(Math.fround(low)) && Number.isFinite(Math.fround(high)) && low >= 0 && Math.fround(high) > Math.fround(low);
    contrastError = !valid;
    if (!valid) { refreshLabels(); return; }
    contrast = [low, high]; refreshLabels(); render();
  };
  query('.vol-contrast-min').addEventListener('change', changeContrast);
  query('.vol-contrast-max').addEventListener('change', changeContrast);
  query('.vol-contrast-min').addEventListener('input', changeContrast);
  query('.vol-contrast-max').addEventListener('input', changeContrast);
  query('.vol-contrast-reset').addEventListener('click', () => {
    query('.vol-contrast-min').value = '0'; query('.vol-contrast-max').value = String(Math.max(maxVoxel, 1)); changeContrast();
  });
  query('.vol-contrast-headroom').addEventListener('click', () => {
    query('.vol-contrast-min').value = '0'; query('.vol-contrast-max').value = '2'; changeContrast();
  });
  query('.vol-gamma').addEventListener('input', () => { gamma = Number(query('.vol-gamma').value); refreshLabels(); render(); });
  query('.vol-opacity').addEventListener('input', () => { opacity = Number(query('.vol-opacity').value) / 100; refreshLabels(); render(); });
  query('.vol-depth-scale').addEventListener('input', () => { camera.depthScale = Number(query('.vol-depth-scale').value); refreshLabels(); render(); });
  for (const axis of ['yaw', 'pitch', 'roll']) query(`.vol-${axis}`).addEventListener('input', () => {
    camera[axis] = Number(query(`.vol-${axis}`).value) * Math.PI / 180; camera.view = 'free'; refreshLabels(); render();
  });
  query('.vol-zoom').addEventListener('input', () => {
    const value = Number(query('.vol-zoom').value);
    zoomError = !query('.vol-zoom').value || !Number.isFinite(value) || value < 15 || value > 1200;
    if (zoomError) { refreshLabels(); return; }
    camera.zoom = value / 100; refreshLabels(); render();
  });
  query('.vol-zoom').addEventListener('blur', () => {
    zoomError = false; query('.vol-zoom').value = String(Math.round(camera.zoom * 100)); refreshLabels();
  });
  for (const [index, endpoint] of ['start', 'end'].entries()) query(`.vol-clip-${endpoint}`).addEventListener('input', () => {
    cycleClip[index] = Math.min(shape[0], Math.max(1, Number(query(`.vol-clip-${endpoint}`).value)));
    if (cycleClip[0] > cycleClip[1]) cycleClip[1 - index] = cycleClip[index];
    refreshLabels(); render();
  });
  query('.vol-clip-reset').addEventListener('click', () => { cycleClip = [1, shape[0]]; refreshLabels(); render(); });
  query('.vol-bounds').addEventListener('change', () => { showBounds = query('.vol-bounds').checked; refreshLabels(); render(); });
  query('.vol-axes').addEventListener('change', () => { showAxes = query('.vol-axes').checked; refreshLabels(); render(); });
  query('.vol-resolution').addEventListener('change', () => { resolution = Number(query('.vol-resolution').value); refreshLabels(); render(); });
  for (const name of ['iso', 'xy', 'xz', 'yz']) query(`[data-vol-view="${name}"]`).addEventListener('click', () => {
    camera = volumeView(camera, name); refreshLabels(); render();
  });
  query('.vol-reset').addEventListener('click', resetCamera);
  const mountedView = viewEl;
  query('.vol-retry').addEventListener('click', () => { if (viewEl === mountedView) retryRendering(); });
  query('.vol-zoom-in').addEventListener('click', () => zoomBy(1.2));
  query('.vol-zoom-out').addEventListener('click', () => zoomBy(1 / 1.2));
}
