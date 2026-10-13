/* Interactive 3D cube-render tuner (napari-style parameter adjustment).
 * One ion window + live CubeRenderParams sliders; the server caches the ion
 * volume so slider moves only re-render. Export writes a high-res PNG with a
 * JSON sidecar; "apply to report" hands the params to the ion-report dialog
 * via cube-render-settings.js. Read-only: annotations/peak list untouched. */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, scopedJob } from '../async-state.js';
import { setCubeRenderParams, clearCubeRenderParams } from '../cube-render-settings.js';
import { CUBE_TUNER_PRESETS, presetParams } from '../cube-tuner-presets.js';

const node = (tag, className = '', text = '') => {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
};
const button = (className, key) => {
  const element = node('button', `tb-btn tb-small ${className}`, t(key));
  element.type = 'button';
  return element;
};

const SLIDER_KEYS = ['gamma', 'tau_target', 'tint_mix', 'clip_hi_pct', 'floor',
  'azimuth', 'elevation', 'smooth_xy', 'sparse_point_size', 'sparse_alpha'];
const STEPS = { gamma: 0.05, tau_target: 0.5, tint_mix: 0.01, clip_hi_pct: 0.1,
  floor: 0.01, azimuth: 1, elevation: 1, smooth_xy: 0.1,
  sparse_point_size: 0.1, sparse_alpha: 0.05 };

function prefillIon() {
  const selected = store.selectedPeaks || [];
  const peak = selected.at(-1);
  if (!peak) return '';
  if (peak.formula) return peak.formula;
  return Number.isFinite(peak?.mass) ? Number(peak.mass).toFixed(4) : '';
}

function parseIon(text, halfWidth) {
  const line = text.trim();
  if (!line) return { error: 'cubetuner.empty' };
  const range = line.match(/^(\d+(?:\.\d+)?)\s*[-,]\s*(\d+(?:\.\d+)?)$/);
  if (range) {
    const lo = Number(range[1]), hi = Number(range[2]);
    if (!(hi > lo)) return { error: 'cubetuner.invalid' };
    return { ion: { lo, hi } };
  }
  if (/^\d+(\.\d+)?$/.test(line)) return { ion: { mass: Number(line) }, half_width: halfWidth };
  return { ion: { formula: line }, half_width: halfWidth };
}

export function showCubeTunerDialog() {
  const root = document.getElementById('modal-root');
  if (!root || store.loadingDataset) return () => {};
  const dataset = store.dataset, revision = store.datasetRevision;
  const annotation = store.annotation, view = store.view;
  const previousFocus = document.activeElement;
  const overlay = node('div', 'modal-overlay');
  const modal = overlay.appendChild(node('section', 'modal spectral-tools-modal'));
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'cube-tuner-title');
  const head = modal.appendChild(node('div', 'modal-head'));
  const title = head.appendChild(node('span', '', t('cubetuner.title')));
  title.id = 'cube-tuner-title';
  head.appendChild(button('tb-ghost ct-close', 'action.close'));
  const body = modal.appendChild(node('div', 'modal-body'));
  body.style.cssText = 'display:flex;gap:16px;flex-wrap:wrap';

  const left = body.appendChild(node('div', 'ct-controls'));
  left.style.cssText = 'flex:1;min-width:300px;max-width:420px';
  left.appendChild(node('p', 'st-note', t('cubetuner.note')));
  const form = left.appendChild(node('div', 'st-form'));
  const ionLabel = form.appendChild(node('label', 'st-field'));
  ionLabel.appendChild(node('span', '', t('cubetuner.ion.label')));
  const ionInput = ionLabel.appendChild(document.createElement('input'));
  ionInput.type = 'text';
  ionInput.spellcheck = false;
  ionInput.autocomplete = 'off';
  ionInput.placeholder = 'In / 114.9 / 114.6-115.2';
  ionInput.value = prefillIon();
  const row = form.appendChild(node('div', 'st-field-row'));
  row.style.cssText = 'display:flex;gap:12px;align-items:center';
  const hwLabel = row.appendChild(node('label', 'st-field'));
  hwLabel.appendChild(node('span', '', t('cubetuner.halfwidth')));
  const halfWidth = hwLabel.appendChild(document.createElement('input'));
  halfWidth.type = 'number';
  halfWidth.value = '0.25';
  halfWidth.min = 0.001;
  halfWidth.max = 5;
  halfWidth.step = 'any';
  halfWidth.style.width = '90px';
  const colorLabel = row.appendChild(node('label', 'st-field'));
  colorLabel.appendChild(node('span', '', t('cubetuner.color')));
  const colorInput = colorLabel.appendChild(document.createElement('input'));
  colorInput.type = 'color';
  colorInput.value = '#1f77b4';

  const presetRow = left.appendChild(node('div', 'ct-presets'));
  presetRow.style.cssText = 'display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap';
  presetRow.appendChild(node('span', 'st-note', t('cubetuner.preset.label')));
  const presetButtons = CUBE_TUNER_PRESETS.map((preset) => {
    const btn = presetRow.appendChild(button('ct-preset', `cubetuner.preset.${preset.key}`));
    btn.addEventListener('click', () => applyPreset(preset.key));
    return btn;
  });

  const sliderBox = left.appendChild(node('div', 'ct-sliders'));
  const smoothAutoLabel = left.appendChild(node('label', 'st-check'));
  const smoothAuto = smoothAutoLabel.appendChild(document.createElement('input'));
  smoothAuto.type = 'checkbox';
  smoothAuto.checked = true;
  smoothAutoLabel.appendChild(node('span', '', ` ${t('cubetuner.smooth.auto')}`));
  smoothAutoLabel.style.cssText = 'display:flex;gap:6px;align-items:center;margin-top:6px';

  const right = body.appendChild(node('div', 'ct-preview'));
  right.style.cssText = 'flex:1;min-width:320px;display:flex;flex-direction:column;gap:8px';
  const previewWrap = right.appendChild(node('div', 'ct-preview-wrap'));
  previewWrap.style.cssText = 'display:flex;justify-content:center;background:var(--panel,#f6f8fb);border:1px solid var(--border);border-radius:6px;min-height:280px;align-items:center';
  const preview = previewWrap.appendChild(document.createElement('img'));
  preview.alt = t('cubetuner.preview');
  preview.style.cssText = 'max-width:100%;max-height:52vh;object-fit:contain';
  preview.hidden = true;
  const metaLine = right.appendChild(node('p', 'st-note ct-meta'));
  metaLine.style.margin = '0';

  const actions = right.appendChild(node('div', 'st-actions'));
  const renderBtn = actions.appendChild(button('tb-primary ct-render', 'cubetuner.render'));
  const exportBtn = actions.appendChild(button('ct-export', 'cubetuner.export'));
  const resetBtn = actions.appendChild(button('tb-ghost ct-reset', 'cubetuner.reset'));
  const cancelBtn = actions.appendChild(button('ct-cancel', 'action.cancel'));
  cancelBtn.hidden = true;
  const progress = actions.appendChild(node('progress', 'st-progress'));
  progress.max = 1;
  progress.value = 0;
  progress.hidden = true;
  const applyLabel = right.appendChild(node('label', 'st-check'));
  const applyReport = applyLabel.appendChild(document.createElement('input'));
  applyReport.type = 'checkbox';
  applyLabel.appendChild(node('span', '', ` ${t('cubetuner.applyreport')}`));
  applyLabel.style.cssText = 'display:flex;gap:6px;align-items:center';
  const statusEl = node('p', 'st-status ct-status');
  statusEl.setAttribute('role', 'status');
  statusEl.setAttribute('aria-live', 'polite');
  right.appendChild(statusEl);
  root.replaceChildren(overlay);

  let disposed = false, busy = false, submittedId = null;
  let defaults = null, ranges = null;
  let pendingPreview = false;
  const sliders = new Map();
  let debounceTimer = 0;
  const identity = () => !disposed && overlay.isConnected && store.dataset === dataset
    && store.datasetRevision === revision && store.annotation === annotation
    && store.view === view && !store.loadingDataset;
  const scope = new RequestScope(identity);
  const subscriptions = [];
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  for (const topic of ['dataset', 'datasetRevision', 'annotation', 'view', 'loadingDataset']) {
    subscriptions.push(store.on(topic, () => { if (!identity()) close(); }));
  }
  subscriptions.push(store.on('langchange', close));

  function close() {
    if (disposed) return;
    disposed = true;
    clearTimeout(debounceTimer);
    const ownedFocus = overlay.isConnected;
    scope.dispose();
    subscriptions.forEach((off) => off());
    observer.disconnect();
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function status(message = '', error = false) {
    statusEl.textContent = message;
    statusEl.className = statusEl.className.replace(/ st-error/g, '') + (error ? ' st-error' : '');
  }
  function controls() {
    renderBtn.disabled = busy || !defaults;
    exportBtn.disabled = busy || !defaults || preview.hidden;
    resetBtn.disabled = busy || !defaults;
    for (const btn of presetButtons) btn.disabled = busy || !defaults;
    ionInput.disabled = busy;
    halfWidth.disabled = busy;
    colorInput.disabled = busy;
    for (const input of sliders.values()) input.disabled = busy;
    smoothAuto.disabled = busy;
    cancelBtn.hidden = !busy;
    progress.hidden = !busy;
  }
  function collectParams() {
    const params = {};
    for (const [key, input] of sliders) {
      if (key === 'smooth_xy' && smoothAuto.checked) continue;
      const value = Number(input.value);
      const def = defaults?.[key];
      if (def === undefined || Math.abs(value - def) > 1e-9) params[key] = value;
    }
    return params;
  }
  function updateMeta(payload) {
    const parts = [
      `${payload.label} [${payload.window.map((v) => v.toFixed(4)).join(', ')}]`,
      `${t('cubetuner.meta.mode')}: ${payload.mode}`,
      `Σ${Number(payload.total_counts || 0).toLocaleString()}`,
      `${t('cubetuner.meta.render')}: ${payload.render_ms} ms`,
    ];
    if (payload.volume_cached) parts.push(t('cubetuner.meta.cached'));
    else if (payload.volume_ms) parts.push(`${t('cubetuner.meta.volume')}: ${payload.volume_ms} ms`);
    metaLine.textContent = parts.join(' · ');
  }
  async function runJob(quality) {
    if (!identity() || busy || !defaults) return;
    const hw = Number(halfWidth.value);
    const parsed = parseIon(ionInput.value, hw);
    if (parsed.error) { status(t(parsed.error), true); return; }
    if (parsed.half_width !== undefined
      && (!Number.isFinite(hw) || hw < 0.001 || hw > 5)) {
      status(t('cubetuner.invalid'), true);
      return;
    }
    const params = collectParams();
    const ticket = scope.renew();
    busy = true;
    progress.value = 0;
    status(t(quality === 'export' ? 'cubetuner.exporting' : 'cubetuner.running'));
    controls();
    try {
      const job = await scopedJob(api, async () => {
        const submitted = await api.cubeRender({
          ion: parsed.ion, half_width: hw, params, color: colorInput.value, quality,
        }, { signal: ticket.signal });
        submittedId = submitted.job_id;
        return submitted;
      }, ticket, (value) => {
        progress.value = Number.isFinite(value.progress) ? Math.max(0, Math.min(1, value.progress)) : 0;
      });
      if (!ticket.current() || !job) return;
      if (job.status === 'cancelled' || job.result?.stale) { status(t('job.cancelled')); return; }
      if (job.status !== 'succeeded') throw new Error(job.error || t('cubetuner.failed'));
      const payload = job.result;
      if (typeof payload.png_url === 'string' && /^\/reports\/[^\\?#]+\/[^\\?#]+$/.test(payload.png_url)
        && !payload.png_url.split('/').some((part) => part === '.' || part === '..')) {
        preview.src = `${payload.png_url}?ts=${Date.now()}`;
        preview.hidden = false;
      }
      updateMeta(payload);
      if (applyReport.checked) setCubeRenderParams(params);
      status(quality === 'export' ? t('cubetuner.exportdone') : '');
    } catch (error) {
      if (ticket.current()) status(error.message || t('cubetuner.failed'), true);
    } finally {
      if (ticket.current()) {
        busy = false;
        controls();
        if (pendingPreview) {
          pendingPreview = false;
          runJob('preview');
        }
      }
    }
  }
  function schedulePreview() {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      if (busy) { pendingPreview = true; return; }
      runJob('preview');
    }, 450);
  }
  function applyPreset(key) {
    if (!defaults) return;
    const values = presetParams(key, ranges);
    if (!values) return;
    for (const [name, value] of Object.entries(values)) {
      const input = sliders.get(name);
      if (!input) continue;
      input.value = String(value);
      const readout = input.parentElement?.querySelector('.ct-value');
      if (readout) readout.textContent = input.value;
    }
    schedulePreview();
  }
  function buildSliders() {
    sliderBox.replaceChildren();
    sliders.clear();
    for (const key of SLIDER_KEYS) {
      const range = ranges[key];
      if (!range) continue;
      const label = sliderBox.appendChild(node('label', 'st-field ct-slider'));
      label.style.cssText = 'display:grid;grid-template-columns:1fr 130px 56px;gap:8px;align-items:center;margin-top:4px';
      label.appendChild(node('span', '', t(`cubetuner.param.${key}`)));
      const input = label.appendChild(document.createElement('input'));
      input.type = 'range';
      input.min = String(range[0]);
      input.max = String(range[1]);
      input.step = String(STEPS[key] || 0.01);
      input.value = String(defaults[key] ?? range[0]);
      const readout = label.appendChild(node('span', 'ct-value', input.value));
      readout.style.cssText = 'font-variant-numeric:tabular-nums;text-align:right';
      input.addEventListener('input', () => {
        readout.textContent = input.value;
        schedulePreview();
      });
      sliders.set(key, input);
    }
    const smoothInput = sliders.get('smooth_xy');
    if (smoothInput) {
      smoothAuto.onchange = () => { smoothInput.disabled = busy || smoothAuto.checked; schedulePreview(); };
      smoothInput.disabled = smoothAuto.checked;
    }
  }

  head.querySelector('.ct-close').addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay && !busy) close(); });
  modal.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !busy) close(); });
  renderBtn.addEventListener('click', () => runJob('preview'));
  exportBtn.addEventListener('click', () => runJob('export'));
  cancelBtn.addEventListener('click', () => { if (submittedId) api.cancelJob(submittedId).catch(() => {}); });
  resetBtn.addEventListener('click', () => {
    if (!defaults) return;
    for (const [key, input] of sliders) input.value = String(defaults[key] ?? input.min);
    for (const label of sliderBox.querySelectorAll('.ct-value')) {
      const input = label.parentElement.querySelector('input');
      label.textContent = input.value;
    }
    smoothAuto.checked = true;
    const smoothInput = sliders.get('smooth_xy');
    if (smoothInput) smoothInput.disabled = true;
    colorInput.value = '#1f77b4';
    applyReport.checked = false;
    clearCubeRenderParams();
    schedulePreview();
  });
  applyReport.addEventListener('change', () => {
    if (!applyReport.checked) clearCubeRenderParams();
  });
  ionInput.addEventListener('change', () => { preview.hidden = true; });

  controls();
  api.cubeRenderDefaults().then((payload) => {
    if (!identity()) return;
    defaults = payload.params || {};
    ranges = payload.ranges || {};
    buildSliders();
    controls();
    if (ionInput.value.trim()) runJob('preview');
  }).catch(() => { if (identity()) status(t('cubetuner.failed'), true); });
  ionInput.focus();
  return close;
}
