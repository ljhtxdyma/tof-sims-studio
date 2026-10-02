/* Images view: TIC + peak-window ion images, colormap, info strip, ROI stats,
 * and RGB three-channel overlay from the recent peak-selection history.
 */

import { scopedJob, withJobActivity } from '../async-state.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { store } from '../store.js';
import { IonImageCanvas, COLORMAP_NAMES } from '../components/ion-image.js';
import { integrationWindow } from './peaks.js';
import { showMultivariateDialog } from '../components/multivariate-dialog.js';

let viewEl = null;
let canvas = null;
let unsubscribers = [];
let current = null;        // {label, ...image payload}
let mode = 'single';       // 'single' | 'rgb'
let rgbChannels = { r: null, g: null, b: null }; // {peak, image} per channel
let rgbInitialized = false;
let requestVersion = 0;
let requestController = new AbortController();
let requestRevision = null;
let multivariate = null;
let multivariateIndex = 0;
let multivariateDialog = null;
const projectionCache = new Map();
let retryLoad = null;
let colormap = 'inferno';
let roiStats = null;
let imageReady = false;
let displayScope = null;
let completedView = null;

function selectionKey() {
  const identity = (peak) => peak ? [peak.peak_id, peak.mass, peak.apex_mass,
    ...integrationWindow(peak), peak.ion_label, peak.formula] : null;
  return JSON.stringify([identity(store.selectedPeak), (store.selectedPeaks || []).map(identity)]);
}

function captureScope() {
  return { dataset: store.dataset, revision: store.datasetRevision,
    generation: store.dataset?.generation, annotation: store.annotation, selection: selectionKey() };
}

function sameScope(scope) {
  return scope && store.dataset && !store.loadingDataset && store.dataset.analysis_supported !== false
    && scope.dataset === store.dataset && scope.revision === store.datasetRevision
    && scope.generation === store.dataset.generation && scope.annotation === store.annotation
    && scope.selection === selectionKey();
}

// Keep one completed presentation at most. Inactive views still observe source,
// calibration/annotation and selection changes, including a change away and back.
for (const topic of ['dataset', 'datasetRevision', 'annotation', 'selectedPeak', 'selectedPeaks', 'loadingDataset']) {
  store.on(topic, () => {
    if (!completedView || sameScope(completedView.scope)) return;
    completedView = null;
    if (!viewEl) { resetImages(); mode = 'single'; colormap = 'inferno'; }
  });
}

function rememberCompletedView() {
  if (!imageReady || !sameScope(displayScope)) { completedView = null; return; }
  completedView = { scope: displayScope, current, mode, rgbChannels: { ...rgbChannels }, rgbInitialized,
    multivariate, multivariateIndex, colormap, roiStats, roi: canvas.getRoi?.() || null };
}

export function mount(container) {
  if (viewEl) unmount();
  if (!sameScope(completedView?.scope)) {
    completedView = null; resetImages(); mode = 'single'; colormap = 'inferno';
  }
  const cached = completedView;
  viewEl = document.createElement('div');
  viewEl.className = 'view-split';
  viewEl.innerHTML = `
    <div class="panel" style="flex:1">
      <div class="ctx-bar">
        <b data-i18n="images.title">${t('images.title')}</b>
        <span class="img-label" style="color:var(--text-dim);font-family:var(--mono)"></span>
        <span style="flex:1"></span>
        <label><input type="radio" name="img-mode" value="single" checked> ${t('images.rgb.single')}</label>
        <label><input type="radio" name="img-mode" value="rgb"> ${t('images.rgb.mode')}</label>
        <button class="tb-btn tb-small btn-tic">${t('images.tic')}</button>
        <button class="tb-btn tb-small btn-multivariate">${t('mv.title')}</button>
        <label class="cmap-ctl">${t('images.colormap')}
          <select class="ctl sel-cmap">${COLORMAP_NAMES.map((n) => `<option>${n}</option>`).join('')}</select>
        </label>
      </div>
      <div class="panel-body" style="overflow:hidden"><div class="chart-box img-box" tabindex="-1" role="region" aria-label="${t('images.title')}"></div></div>
      <div class="img-caption"></div>
      <div class="img-projection-warning" role="status" hidden style="padding:8px 14px;color:var(--danger)"></div>
      <div class="hint-strip img-info" style="font-family:var(--mono)"></div>
    </div>
    <div class="panel side-panel" style="width:260px">
      <div class="panel-head">${t('images.roi')}</div>
      <div class="panel-body">
        <div class="roi-hint" style="padding:8px 10px;color:var(--text-dim)">${t('images.roi.hint')}</div>
        <p class="roi-rgb-note" hidden>${t('images.roi.rgb.hint')}</p>
        <table class="kv-table roi-table"></table>
        <details class="img-projection-evidence" hidden style="padding:8px 10px">
          <summary>${t('images.projection.evidence')}</summary><pre style="max-height:240px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere"></pre>
        </details>
        <section class="mv-results" hidden>
          <label>${t('mv.component')}<select class="ctl mv-image-select"></select></label>
          <p class="mv-result-note"></p>
          <b>${t('mv.summary')}</b><table class="kv-table mv-summary"></table>
          <details class="mv-audit"><summary>${t('mv.audit')}</summary><pre></pre></details>
        </section>
        <div class="rgb-panel" hidden style="padding:10px 10px 4px;border-top:1px solid var(--border)">
          <div style="font-weight:600;margin-bottom:6px">${t('images.rgb.channels')}</div>
          <div class="rgb-rows"></div>
        </div>
      </div>
    </div>`;
  container.appendChild(viewEl);

  canvas = new IonImageCanvas(viewEl.querySelector('.img-box'));
  canvas.onRoi = renderRoi;
  if (cached) {
    ({ current, mode, rgbInitialized, multivariate, multivariateIndex, colormap } = cached);
    rgbChannels = { ...cached.rgbChannels };
    displayScope = cached.scope; imageReady = true;
  }
  canvas.setColormap(colormap);
  viewEl.querySelector('.sel-cmap').value = colormap;
  viewEl.querySelectorAll('input[name="img-mode"]').forEach((radio) => { radio.checked = radio.value === mode; });
  viewEl.querySelector('.btn-multivariate').addEventListener('click', () => {
    const view = viewEl, scope = captureScope();
    multivariateDialog = showMultivariateDialog({ onResult: (result) => {
      if (viewEl !== view || !sameScope(scope)) return;
      requestController.abort();
      ++requestVersion;
      completedView = null;
      multivariate = result; multivariateIndex = 0; mode = 'multivariate';
      viewEl.querySelectorAll('input[name="img-mode"]').forEach((radio) => { radio.checked = false; });
      syncRgbPanel(); renderMultivariate();
    } });
  });
  viewEl.querySelector('.mv-image-select').addEventListener('change', (event) => {
    requestController.abort();
    multivariateIndex = Number(event.target.value);
    mode = 'multivariate'; ++requestVersion;
    viewEl.querySelectorAll('input[name="img-mode"]').forEach((radio) => { radio.checked = false; });
    syncRgbPanel(); renderMultivariate();
  });
  viewEl.querySelector('.btn-tic').addEventListener('click', () => {
    mode = 'single';
    viewEl.querySelector('input[name="img-mode"][value="single"]').checked = true;
    syncRgbPanel();
    loadImage({ mode: 'tic' });
  });
  viewEl.querySelector('.sel-cmap').addEventListener('change', (ev) => {
    colormap = ev.target.value;
    canvas.setColormap(colormap);
  });
  viewEl.querySelectorAll('input[name="img-mode"]').forEach((radio) => {
    radio.addEventListener('change', async () => {
      mode = radio.value;
      syncRgbPanel();
      if (mode === 'rgb') await loadRgb();
      else await onPeakSelected(store.selectedPeak);
    });
  });

  if (cached) paintCompleted(cached.roi, cached.roiStats);
  else refresh();
  unsubscribers.push(store.on('dataset', () => {
    resetImages();
    refresh();
  }));
  unsubscribers.push(store.on('selectedPeak', onPeakSelected));
  unsubscribers.push(store.on('datasetRevision', () => {
    if (requestRevision !== store.datasetRevision) {
      requestController.abort(); imageReady = false; completedView = null; projectionCache.clear();
    }
  }));
  unsubscribers.push(store.on('annotation', () => {
    const view = viewEl;
    resetImages();
    const version = requestVersion;
    // Curation publishes annotation and its replacement selection together.
    // Let that selection start its request instead of submitting it twice.
    Promise.resolve().then(() => { if (viewEl === view && requestVersion === version) refresh(); });
  }));
  unsubscribers.push(store.on('loadingDataset', (loading) => {
    if (loading) { requestController.abort(); imageReady = false; completedView = null; projectionCache.clear(); }
  }));
  unsubscribers.push(store.on('langchange', refresh));
}

export function unmount() {
  rememberCompletedView();
  multivariateDialog?.close(); multivariateDialog = null;
  requestController.abort(); ++requestVersion; retryLoad = null;
  if (!completedView) { resetImages(); mode = 'single'; colormap = 'inferno'; }
  unsubscribers.forEach((off) => off());
  unsubscribers = [];
  if (canvas) { canvas.destroy(); canvas = null; }
  if (viewEl) { viewEl.remove(); viewEl = null; }
}

async function onPeakSelected(peak) {
  if (!viewEl) return;
  if (mode === 'multivariate') {
    mode = 'single';
    viewEl.querySelector('input[name="img-mode"][value="single"]').checked = true;
    syncRgbPanel();
  }
  if (mode === 'rgb') {
    // refresh the R channel with the new peak (most common intent: swap red)
    rgbChannels.r = peak ? { peak, image: null } : null;
    syncRgbPanel();
    await loadRgb();
    return;
  }
  if (!peak) {
    await loadImage({ mode: 'tic' });
    return;
  }
  const [lo, hi] = integrationWindow(peak);
  await loadImage({ mode: 'window', mass: peak.apex_mass || peak.mass, lo, hi,
    label: peak.ion_label || peak.formula || Number(peak.mass).toFixed(2) });
}

async function fetchWindow(peak, ticket) {
  if (!peak) return null;
  const [lo, hi] = integrationWindow(peak);
  return api.ionImage({ mode: 'window', mass: peak.apex_mass || peak.mass, lo, hi }, { signal: ticket.signal });
}

function peakChoices() {
  const candidates = [store.selectedPeak, ...store.peakHistory,
    ...Object.values(rgbChannels).map((entry) => entry && entry.peak)];
  return [...new Map(candidates.filter(Boolean).map((peak) => [String(peak.mass), peak])).values()];
}

function peakOptions(selectedPeak) {
  return '<option value="">—</option>' + peakChoices().map((p) => {
    const label = p.ion_label || p.formula || `${Number(p.mass).toFixed(2)}`;
    const sel = (selectedPeak && p.mass === selectedPeak.mass) ? ' selected' : '';
    return `<option value="${p.mass}"${sel}>${escapeHtml(label)} · ${Number(p.mass).toFixed(2)}</option>`;
  }).join('');
}

function syncRgbPanel() {
  if (!viewEl) return;
  const panel = viewEl.querySelector('.rgb-panel');
  panel.hidden = mode !== 'rgb';
  viewEl.querySelector('.roi-rgb-note').hidden = mode !== 'rgb';
  viewEl.querySelector('.cmap-ctl').hidden = mode === 'rgb';
  if (mode !== 'rgb') return;
  const rows = viewEl.querySelector('.rgb-rows');
  if (!rgbInitialized) {
    const defaults = store.peakHistory.length ? store.peakHistory : [store.selectedPeak];
    ['r', 'g', 'b'].forEach((ch, idx) => {
      if (defaults[idx]) rgbChannels[ch] = { peak: defaults[idx], image: null };
    });
    rgbInitialized = true;
  }
  rows.innerHTML = ['r', 'g', 'b'].map((ch) => {
    const peak = rgbChannels[ch] && rgbChannels[ch].peak;
    const color = { r: '#ff5f57', g: '#3fb950', b: '#4d9fff' }[ch];
    return `<div style="display:flex;align-items:center;gap:6px;margin-bottom:6px">
      <span style="width:12px;height:12px;border-radius:3px;background:${color};flex:none"></span>
      <select class="ctl rgb-${ch}" data-ch="${ch}" style="flex:1">${peakOptions(peak)}</select>
    </div>`;
  }).join('');
  rows.querySelectorAll('select').forEach((sel) => {
    sel.addEventListener('change', async () => {
      const peak = peakChoices().find((p) => String(p.mass) === sel.value);
      rgbChannels[sel.dataset.ch] = peak ? { peak, image: null } : null;
      await loadRgb();
    });
  });
}

async function loadRgb() {
  const isCurrent = beginRequest();
  const ticket = { current: isCurrent, signal: requestController.signal };
  if (!viewEl || !store.dataset || mode !== 'rgb') return;
  clearDisplay();
  if (!canAnalyze()) return;
  retryLoad = loadRgb;
  const channels = ['r', 'g', 'b'];
  const entries = channels.map((ch) => rgbChannels[ch]);
  if (!entries.some(Boolean)) return;
  viewEl.querySelector('.img-info').textContent = `${t('images.rgb.mode')} …`;
  try {
    await withJobActivity('image', ticket, async (activity) => {
    const images = supportsRawImages()
      ? await fetchProjectedImages(entries.map((entry) => {
        if (!entry) return null;
        const [lo, hi] = integrationWindow(entry.peak);
        return { mode: 'window', lo, hi, mass: entry.peak.apex_mass || entry.peak.mass,
          label: entry.peak.ion_label || entry.peak.formula || Number(entry.peak.mass).toFixed(2) };
      }), ticket, activity)
      : await Promise.all(entries.map((entry) =>
        entry && entry.image ? entry.image : fetchWindow(entry && entry.peak, ticket)));
    if (!isCurrent()) return;
    removeImageOverlay();
    channels.forEach((ch, idx) => {
      rgbChannels[ch] = entries[idx] ? { peak: entries[idx].peak, image: images[idx] } : null;
    });
    paintRgb();
    });
  } catch (err) {
    if (isCurrent()) showLoadError(err);
  }
}

function paintRgb() {
  const images = Object.fromEntries(['r', 'g', 'b'].map((ch) => [ch, rgbChannels[ch] && rgbChannels[ch].image]));
  const base = images.r || images.g || images.b;
  if (!base) return;
  const zero = { counts: new Array(base.counts.length).fill(0), stats: { sum: 0 }, empty: true };
  canvas.setRgb(
    {
      r: images.r || zero,
      g: images.g || zero,
      b: images.b || zero,
    },
    {
      width: base.width, height: base.height, counts: base.counts,
      stats: base.stats, pixel_size_um: base.pixel_size_um,
      label: 'RGB',
    },
  );
  const labels = [
    images.r && labelOf(images.r),
    images.g && labelOf(images.g),
    images.b && labelOf(images.b),
  ];
  viewEl.querySelector('.img-info').textContent =
    `${t('images.rgb.mode')}  ·  R:${labels[0] || '—'}  G:${labels[1] || '—'}  B:${labels[2] || '—'}`
    + `  ·  ${base.width}×${base.height} px  ·  ${t('images.scale')}: ${formatPixelScale(base.pixel_size_um)}`
    + projectionNote(base);
  viewEl.querySelector('.img-label').textContent = 'RGB';
  renderProjectionEvidence(Object.values(images).filter(Boolean));
  imageReady = true; displayScope = captureScope();
}

function labelOf(payload) {
  return payload.label || payload.mass.toFixed(2);
}

function formatPixelScale(value) {
  return Number.isFinite(value) && value > 0 ? `${value.toFixed(2)} µm/px` : t('images.scale.unknown');
}

async function loadImage(params) {
  const isCurrent = beginRequest();
  const ticket = { current: isCurrent, signal: requestController.signal };
  if (!viewEl || !store.dataset || mode !== 'single') return;
  current = null;
  clearDisplay();
  if (!canAnalyze()) return;
  retryLoad = () => loadImage(params);
  viewEl.querySelector('.img-info').textContent = t('images.loading');
  try {
    await withJobActivity('image', ticket, async (activity) => {
    const { label, ...denseParams } = params;
    const payload = supportsRawImages()
      ? (await fetchProjectedImages([params], ticket, activity))?.[0]
      : await api.ionImage(denseParams, { signal: ticket.signal });
    if (!isCurrent()) return;
    current = payload;
    paintSingle(payload);
    });
  } catch (err) {
    if (isCurrent()) showLoadError(err);
  }
}

function paintSingle(payload) {
  removeImageOverlay();
  viewEl.querySelector('.img-box').style.opacity = '1';
  canvas.setImage(payload);
  viewEl.querySelector('.img-caption').innerHTML = `<b>${escapeHtml(payload.label)}</b> (${payload.width}×${payload.height})`
    + `  ·  Cts: ${Math.round(payload.stats.sum).toLocaleString()}  Max: ${Math.round(payload.stats.max)}`;
  viewEl.querySelector('.img-info').textContent = payload.label
    + `  ·  ${t('images.cts')}: ${Math.round(payload.stats.sum).toLocaleString()}`
    + `  ·  ${t('images.max')}: ${Math.round(payload.stats.max).toLocaleString()}`
    + `  ·  ${payload.width}×${payload.height} px`
    + `  ·  ${t('images.scale')}: ${formatPixelScale(payload.pixel_size_um)}`
    + projectionNote(payload);
  viewEl.querySelector('.img-label').textContent = payload.label;
  renderProjectionEvidence([payload]);
  imageReady = true; displayScope = captureScope();
}

function paintCompleted(roi = canvas.getRoi?.(), stats = roiStats) {
  syncRgbPanel();
  if (mode === 'multivariate' && multivariate) renderMultivariate();
  else if (mode === 'rgb') paintRgb();
  else if (current) paintSingle(current);
  canvas.restoreRoi?.(roi);
  renderRoi(stats);
}

function supportsRawImages() {
  // The server distinguishes original RAW events from processed in-memory data.
  // A dense histogram is still only a display cache, not an exact mass window.
  return store.dataset?.raw_image_supported === true && store.dataset.analysis_supported !== false;
}

function projectionKey(params) {
  return JSON.stringify([store.datasetRevision, store.dataset.generation, params.mode,
    params.mode === 'tic' ? null : params.lo, params.mode === 'tic' ? null : params.hi]);
}

/** Integrate all cycles in one raw-data pass; RGB shares the same source job. */
async function fetchProjectedImages(params, ticket, activity) {
  const keys = params.map((item) => item && projectionKey(item));
  const missing = new Map();
  params.forEach((item, index) => {
    if (!item) return;
    if (!projectionCache.has(keys[index])) missing.set(keys[index], item);
    else {
      const cached = projectionCache.get(keys[index]);
      projectionCache.delete(keys[index]); projectionCache.set(keys[index], cached);
    }
  });
  if (missing.size) {
    showProjectionPending(ticket);
    const generation = store.dataset.generation;
    const windows = [];
    const labels = new Map();
    for (const [key, item] of missing) {
      if (item.mode === 'tic') continue;
      const label = `window-${windows.length}`;
      labels.set(key, label);
      windows.push({ label, lo: item.lo, hi: item.hi });
    }
    const jobApi = { ...api, cancelJob: async (id) => {
      try { return await api.cancelJob(id); }
      catch (error) {
        if (ticket.userCancelled && ticket.cancelledView?.()) {
          showLoadError(new Error(`${t('images.projection.cancel.failed')} ${error.message}`));
        }
        throw error;
      }
    } };
    const job = await scopedJob(jobApi, () => api.projectImages({ windows,
      include_tic: [...missing.values()].some((item) => item.mode === 'tic'), generation,
    }), ticket, (progress) => {
      const percent = Number.isFinite(progress.progress) ? Math.round(progress.progress * 100) : null;
      const message = t('images.projection.loading') + (percent === null ? '' : ` ${percent}%`);
      viewEl.querySelector('.img-progress-label').textContent = message;
      viewEl.querySelector('.img-info').textContent = message;
      const bar = viewEl.querySelector('.img-progress');
      if (percent !== null) bar.value = percent;
    }, { activity });
    if (!ticket.current() || !job) return null;
    if (job.status === 'failed') throw new Error(job.error || t('job.failed'));
    if (job.status === 'cancelled' || job.result?.stale) throw new Error(t('job.cancelled'));
    const result = await api.projectedImages(job.result?.result_id, { signal: ticket.signal });
    if (!ticket.current()) return null;
    if (!result || result.result_id !== job.result?.result_id || result.generation !== generation
      || result.provenance?.sampled !== false || result.provenance?.aggregation !== 'sum'
      || !Number.isInteger(result.provenance?.n_cycles) || result.provenance.n_cycles < 1) {
      throw new Error(t('images.projection.invalid'));
    }
    const validated = [];
    for (const [key, item] of missing) {
      const payload = item.mode === 'tic' ? result.tic : result.images?.[labels.get(key)];
      if (!payload || !Number.isInteger(payload.width) || payload.width < 1
        || !Number.isInteger(payload.height) || payload.height < 1 || !Array.isArray(payload.counts)
        || payload.counts.length !== payload.width * payload.height || !payload.stats
        || !Number.isSafeInteger(payload.stats.sum) || payload.stats.sum < 0
        || !Number.isSafeInteger(payload.stats.max) || payload.stats.max < 0
        || payload.counts.some((value) => !Number.isSafeInteger(value) || value < 0)) {
        throw new Error(t('images.projection.invalid'));
      }
      validated.push([key, { ...payload, provenance: result.provenance, result_id: result.result_id,
        generation: result.generation }]);
    }
    const candidate = new Map([...projectionCache, ...validated]);
    const dimensions = keys.filter(Boolean).map((key) => candidate.get(key));
    if (dimensions.some((payload) => payload.width !== dimensions[0].width || payload.height !== dimensions[0].height)) {
      throw new Error(t('images.projection.invalid'));
    }
    validated.forEach(([key, payload]) => projectionCache.set(key, payload));
    // Bound the view-local cache without retaining datasets or unbounded windows.
    while (projectionCache.size > 12) projectionCache.delete(projectionCache.keys().next().value);
  }
  const requested = keys.filter(Boolean).map((key) => projectionCache.get(key));
  if (requested.some((payload) => payload.width !== requested[0].width || payload.height !== requested[0].height)) {
    throw new Error(t('images.projection.invalid'));
  }
  return params.map((item, index) => item ? { ...projectionCache.get(keys[index]),
    label: item.mode === 'tic' ? 'TIC' : item.label || Number(item.mass).toFixed(2), mass: item.mass,
  } : null);
}

function projectionNote(payload) {
  if (!payload?.provenance) return '';
  return `  ·  ${t('images.projection.scope')}: ${payload.provenance.n_cycles} cycle · ${t('images.projection.unsampled')}`;
}

function renderProjectionEvidence(payloads) {
  const projected = payloads.filter((payload) => payload.provenance);
  const evidence = viewEl.querySelector('.img-projection-evidence');
  evidence.hidden = !projected.length;
  evidence.querySelector('pre').textContent = projected.length ? JSON.stringify(projected.map((payload) => ({
    label: payload.label, result_id: payload.result_id, generation: payload.generation,
    image_counts: payload.stats.sum, raw_selected_counts: payload.raw_selected_counts,
    invalid_spatial_events: payload.invalid_spatial_events, source_window: payload.source_window,
    integration_method: payload.integration_method, provenance: payload.provenance,
  })), null, 2) : '';
  const warnings = projected.flatMap((payload) => payload.provenance.warnings || []);
  const omitted = projected.filter((payload) => payload.invalid_spatial_events > 0)
    .map((payload) => `${payload.label}: ${payload.invalid_spatial_events.toLocaleString()}`);
  const message = omitted.length ? `${t('images.projection.excluded')} ${omitted.join(' · ')}`
    : warnings.length ? t('images.projection.warnings') : '';
  const warning = viewEl.querySelector('.img-projection-warning');
  warning.hidden = !message; warning.textContent = message;
}

function removeImageOverlay() {
  const box = viewEl?.querySelector('.img-box');
  if (!box) return;
  for (const overlay of box.querySelectorAll('.img-empty')) {
    if (overlay.contains?.(document.activeElement)) box.focus();
    overlay.remove();
  }
}

function showProjectionPending(ticket) {
  removeImageOverlay();
  const empty = document.createElement('div');
  empty.className = 'img-empty';
  empty.innerHTML = `<b class="img-progress-label" role="status" aria-live="polite">${t('images.projection.loading')}</b>
    <p>${t('images.projection.detail')}</p><progress class="img-progress" max="100"></progress>
    <button class="tb-btn img-cancel">${t('action.cancel')}</button>`;
  viewEl.querySelector('.img-box').appendChild(empty);
  viewEl.querySelector('.img-info').textContent = t('images.projection.loading');
  empty.querySelector('.img-cancel').addEventListener('click', () => {
    if (!ticket.current()) return;
    const controller = requestController, view = viewEl;
    const revision = store.datasetRevision, dataset = store.dataset, cancelledMode = mode, version = requestVersion;
    ticket.userCancelled = true;
    ticket.cancelledView = () => controller === requestController && view === viewEl
      && revision === store.datasetRevision && dataset === store.dataset && cancelledMode === mode
      && version === requestVersion;
    requestController.abort();
    showLoadError(new Error(t('images.projection.cancelled')));
  });
}

function beginRequest() {
  imageReady = false; completedView = null;
  requestController.abort(); requestController = new AbortController();
  requestRevision = store.datasetRevision;
  const version = ++requestVersion;
  const dataset = store.dataset;
  const datasetRevision = store.datasetRevision;
  const sourceScope = captureScope();
  const view = viewEl;
  const requestedMode = mode;
  return () => !requestController.signal.aborted && version === requestVersion && view && view === viewEl
    && dataset === store.dataset && datasetRevision === store.datasetRevision && requestedMode === mode
    && sameScope(sourceScope);
}

function canAnalyze() {
  if (store.loadingDataset) return false;
  if (store.dataset.analysis_supported !== false) return true;
  viewEl.querySelector('.img-info').textContent = t('notice.legacy');
  return false;
}

function clearDisplay() {
  imageReady = false; roiStats = null;
  if (!viewEl) return;
  canvas.setImage(null);
  for (const selector of ['.img-label', '.img-caption', '.img-info', '.roi-table']) {
    viewEl.querySelector(selector).textContent = '';
  }
  viewEl.querySelector('.img-projection-warning').hidden = true;
  viewEl.querySelector('.img-projection-warning').textContent = '';
  viewEl.querySelector('.img-projection-evidence').hidden = true;
  viewEl.querySelector('.img-projection-evidence').querySelector('pre').textContent = '';
  removeImageOverlay();
}

function resetImages() {
  requestController.abort();
  ++requestVersion;
  current = null;
  imageReady = false; displayScope = null; completedView = null; roiStats = null;
  projectionCache.clear(); retryLoad = null;
  rgbChannels = { r: null, g: null, b: null };
  rgbInitialized = false;
  multivariate = null; multivariateIndex = 0;
  if (mode === 'multivariate') mode = 'single';
  if (viewEl) {
    viewEl.querySelector('.mv-results').hidden = true;
    viewEl.querySelector('.mv-summary').innerHTML = '';
    viewEl.querySelector('.mv-image-select').innerHTML = '';
  }
  clearDisplay();
  if (viewEl) viewEl.querySelector('.rgb-rows').innerHTML = '';
}

function showLoadError(err) {
  imageReady = false; completedView = null;
  const info = viewEl.querySelector('.img-info');
  const box = viewEl.querySelector('.img-box');
  const depth = store.dataset && store.dataset.is_depth_profile;
  // proper in-canvas empty state instead of a washed-out blank area
  removeImageOverlay();
  const empty = document.createElement('div');
  empty.className = 'img-empty';
  if (depth && err.status === 409 && /No dense cube/i.test(err.message)) {
    empty.innerHTML = `
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4">
        <rect x="3" y="4" width="18" height="16" rx="2"/>
        <path d="M3 9h18M8 4v5"/>
      </svg>
      <p>${t('images.depth.hint')}</p>
      <button class="tb-btn tb-primary img-goto3d">${t('images.goto3d')}</button>`;
    box.appendChild(empty);
    empty.querySelector('.img-goto3d').addEventListener('click', () => store.set({ view: '3d' }));
    info.textContent = '';
  } else {
    empty.innerHTML = `<p role="alert" style="color:var(--danger)">${escapeHtml(err.message)}</p>
      <button class="tb-btn img-retry">${t('action.retry')}</button>`;
    box.appendChild(empty);
    const mounted = viewEl, version = requestVersion, source = captureScope(), retry = retryLoad;
    empty.querySelector('.img-retry').addEventListener('click', () => {
      if (viewEl === mounted && requestVersion === version && retryLoad === retry && sameScope(source)) retry?.();
    });
    info.textContent = '';
  }
}

function renderRoi(stats) {
  roiStats = stats;
  if (!viewEl) return;
  const table = viewEl.querySelector('.roi-table');
  if (!stats) { table.innerHTML = ''; return; }
  const regionRows = [
    ['ROI', `(${stats.x0},${stats.y0})–(${stats.x1},${stats.y1})`],
    [t('images.roi.pixels'), String(stats.pixels)],
  ];
  const rowsHtml = (rows) => rows
    .map(([k, v]) => `<tr><td>${escapeHtml(k)}</td><td>${escapeHtml(v)}</td></tr>`)
    .join('');
  const valueRows = (values) => [
    [t('images.roi.sum'), Math.round(values.sum).toLocaleString()],
    [t('images.roi.mean'), values.mean.toFixed(2)],
    [t('images.roi.median'), values.median.toFixed(2)],
    [t('images.roi.std'), values.std.toFixed(2)],
    [t('images.roi.min'), String(values.min)],
    [t('images.roi.max'), String(values.max)],
  ];
  table.innerHTML = `<tbody>${rowsHtml(regionRows)}</tbody>` + (stats.channels
    ? ['r', 'g', 'b'].filter((key) => stats.channels[key]).map((key) => {
      const channel = stats.channels[key];
      return `<tbody><tr class="roi-channel"><th scope="rowgroup" colspan="2">${key.toUpperCase()} · ${escapeHtml(channel.label)}</th></tr>`
        + `${rowsHtml(valueRows(channel))}</tbody>`;
    }).join('')
    : `<tbody>${rowsHtml(valueRows(stats))}</tbody>`);
}

function refresh() {
  if (!viewEl) return;
  viewEl.querySelector('.btn-multivariate').disabled = !store.dataset || store.loadingDataset || store.dataset.analysis_supported === false;
  if (!store.dataset) {
    viewEl.querySelector('.img-info').textContent = t('images.empty');
    return;
  }
  viewEl.querySelector('.img-box').style.opacity = '1';
  if (imageReady && sameScope(displayScope)) { paintCompleted(); return; }
  syncRgbPanel();
  if (mode === 'multivariate' && multivariate) { renderMultivariate(); return; }
  if (mode === 'rgb') {
    loadRgb();
    return;
  }
  // a selected peak wins over the default TIC (peak-first workflow)
  if (store.selectedPeak) {
    onPeakSelected(store.selectedPeak);
    return;
  }
  if (!current) loadImage({ mode: 'tic' });
}

function renderMultivariate() {
  if (!viewEl || !multivariate) return;
  const selected = multivariate.images[multivariateIndex];
  if (!selected) return;
  clearDisplay();
  current = selected;
  canvas.setImage(selected);
  viewEl.querySelector('.img-label').textContent = selected.label;
  const unit = t(`mv.units.${selected.kind}`);
  viewEl.querySelector('.img-caption').textContent = `${selected.label} · ${unit}`;
  viewEl.querySelector('.img-info').textContent = `${selected.width}×${selected.height} px · ${t('mv.cycle')}: ${multivariate.parameters.cycle}`
    + ` · ${t('mv.range')}: ${Number(selected.stats.min).toPrecision(4)} – ${Number(selected.stats.max).toPrecision(4)}`;
  viewEl.querySelector('.mv-results').hidden = false;
  const selector = viewEl.querySelector('.mv-image-select');
  selector.innerHTML = multivariate.images.map((item, index) => `<option value="${index}"${index === multivariateIndex ? ' selected' : ''}>${escapeHtml(item.label)}</option>`).join('');
  selector.value = String(multivariateIndex);
  viewEl.querySelector('.mv-result-note').textContent = `${t(`mv.algorithm.${multivariate.algorithm}`)} · ${t('mv.ready')}`;
  const summary = multivariate.summary;
  viewEl.querySelector('.mv-summary').innerHTML = Object.entries(summary).map(([key, value]) => {
    const format = (entry) => typeof entry === 'number' ? Number(entry.toPrecision(5)).toLocaleString() : String(entry);
    return `<tr><td>${escapeHtml(t(`mv.metric.${key}`))}</td><td>${escapeHtml(Array.isArray(value) ? value.map(format).join(', ') : format(value))}</td></tr>`;
  }).join('');
  viewEl.querySelector('.mv-audit').querySelector('pre').textContent = JSON.stringify({
    parameters: multivariate.parameters, provenance: multivariate.provenance,
    warnings: multivariate.warnings, created_at: multivariate.created_at,
    generation: multivariate.generation, result_id: multivariate.result_id,
  }, null, 2);
  imageReady = true; displayScope = captureScope();
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
