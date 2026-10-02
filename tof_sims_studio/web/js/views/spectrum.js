/* Spectrum view: dataset info side panel + interactive total spectrum chart. */

import { api } from '../api.js';
import { t } from '../i18n.js';
import { store } from '../store.js';
import { SpectrumChart } from '../components/spectrum-chart.js';
import { showCalibrationDialog } from '../components/calibration-dialog.js';
import { showSpectralToolsDialog } from '../components/spectral-tools-dialog.js';
import { showSubspectraDialog } from '../components/subspectra-dialog.js';
import { RequestScope } from '../async-state.js';

let chart = null;
let viewEl = null;
let logY = false;
let marksOn = true;
let unsubscribers = [];
let renderedSpectrum = null;
let closeToolDialog = null;
let referenceFormula = null;
const rangeScope = new RequestScope(() => store.datasetRevision);

export function mount(container) {
  unmount();
  rangeScope.renew();
  viewEl = document.createElement('div');
  viewEl.className = 'view-split';
  viewEl.innerHTML = `
    <div class="panel" style="flex:1">
      <div class="ctx-bar">
        <b data-i18n="spectrum.title">${t('spectrum.title')}</b>
        <span class="spectrum-subtitle" style="color:var(--text-dim)"></span>
        <span class="spacer" style="flex:1"></span>
        <label class="goto-ctl">${t('spectrum.goto')}
          <input type="number" class="ctl ctl-goto" step="0.01" min="0" style="width:86px" placeholder="69">
        </label>
        <label><input type="checkbox" class="ctl-log"> ${t('spectrum.log')}</label>
        <label><input type="checkbox" class="ctl-marks" checked> ${t('spectrum.marks')}</label>
        <button class="tb-btn tb-small ctl-reset">${t('spectrum.reset')}</button>
        <button id="btn-calibration" class="tb-btn tb-small ctl-calibration" disabled>${t('action.calibrate')}</button>
        <button class="tb-btn tb-small ctl-spectral-tools">${t('spectrum.tools')}</button>
        <button class="tb-btn tb-small ctl-subspectra" disabled>${t('spectrum.subspectra')}</button>
      </div>
      <div class="panel-body" style="overflow:hidden">
        <div class="chart-box"></div>
      </div>
      <div class="hint-strip spectrum-hint" hidden></div>
      <div class="hint-strip spectrum-reference-hint" hidden><span></span>
        <button class="tb-btn tb-small ctl-clear-reference">${t('spectrum.reference.clear')}</button></div>
    </div>
    <div class="panel side-panel" style="width:280px">
      <div class="panel-head" data-i18n="dataset.info">${t('dataset.info')}</div>
      <div class="panel-body">
        <table class="kv-table dataset-kv"></table>
      </div>
    </div>`;
  container.appendChild(viewEl);

  const box = viewEl.querySelector('.chart-box');
  chart = new SpectrumChart(box);
  const mountedChart = chart;
  chart.onRangeChange = (lo, hi) => {
    if (chart === mountedChart) requestRange(lo, hi);
  };
  viewEl.querySelector('.ctl-log').checked = logY;
  viewEl.querySelector('.ctl-marks').checked = marksOn;

  viewEl.querySelector('.ctl-calibration').addEventListener('click', () => {
    if (canCalibrate()) showCalibrationDialog();
  });
  viewEl.querySelector('.ctl-spectral-tools').addEventListener('click', () => {
    closeToolDialog?.();
    const source = store.spectrum, revision = store.datasetRevision;
    closeToolDialog = showSpectralToolsDialog({ onOverlay: (result) => {
      if (!chart || !viewEl || source !== store.spectrum || revision !== store.datasetRevision
        || result.generation !== store.dataset?.generation || !source?.mass?.length) return;
      referenceFormula = result.formula;
      chart.setOverlays({ references: result.markers });
      const masses = result.markers.map(marker => marker.mass).filter(Number.isFinite);
      if (masses.length) chart.setRange(Math.max(source.full_range[0], Math.min(...masses) - .3),
        Math.min(source.full_range[1], Math.max(...masses) + .3));
      updateReferenceHint();
    } });
  });
  viewEl.querySelector('.ctl-subspectra').addEventListener('click', () => {
    closeToolDialog?.();
    closeToolDialog = showSubspectraDialog({ initialRange: chart ? [chart.xMin, chart.xMax] : null });
  });
  viewEl.querySelector('.ctl-clear-reference').addEventListener('click', clearReferences);

  viewEl.querySelector('.ctl-log').addEventListener('change', (ev) => {
    logY = ev.target.checked;
    chart.setOptions({ logY });
  });
  viewEl.querySelector('.ctl-marks').addEventListener('change', (ev) => {
    marksOn = ev.target.checked;
    chart.setOverlays({ marks: marksOn ? integerMarks() : [] });
  });
  viewEl.querySelector('.ctl-reset').addEventListener('click', () => {
    rangeScope.renew();
    if (!store.spectrum) return;
    chart.setData(store.spectrum, { reset: true });
    chart.setOverlays({ marks: marksOn ? integerMarks() : [] });
  });
  const gotoInput = viewEl.querySelector('.ctl-goto');
  const gotoApply = () => {
    if (!store.spectrum) return;
    const requested = parseFloat(gotoInput.value);
    if (!Number.isFinite(requested) || requested < 0) return;
    const [fullLo, fullHi] = store.spectrum.full_range;
    if (!(fullHi > fullLo)) return;
    const center = Math.max(fullLo, Math.min(requested, fullHi));
    const span = Math.min(Math.max((fullHi - fullLo) * 0.06, 0.5), fullHi - fullLo);
    const lo = Math.max(fullLo, Math.min(center - span / 2, fullHi - span));
    // setRange performs the one scoped fetch; go-to must not submit a duplicate.
    chart.setRange(lo, lo + span);
    chart.setOverlays({ marks: marksOn ? integerMarks() : [] });
  };
  gotoInput.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') gotoApply();
  });
  gotoInput.addEventListener('change', gotoApply);

  refresh();
  applySelection();
  unsubscribers.push(store.on('dataset', refresh));
  unsubscribers.push(store.on('spectrum', refresh));
  unsubscribers.push(store.on('annotation', refresh));
  unsubscribers.push(store.on('datasetRevision', () => { rangeScope.renew(); updateControls(); }));
  unsubscribers.push(store.on('activeJob', updateControls));
  unsubscribers.push(store.on('loadingDataset', updateControls));
  unsubscribers.push(store.on('selectedPeak', applySelection));
  const applyGoto = (mass) => {
    if (!viewEl || typeof mass !== 'number' || !Number.isFinite(mass)) return;
    store.set({ gotoMass: null });
    const input = viewEl.querySelector('.ctl-goto');
    input.value = mass;
    input.dispatchEvent(new Event('change'));
  };
  unsubscribers.push(store.on('gotoMass', applyGoto));
  // consume a goto that fired before this view mounted
  if (typeof store.gotoMass === 'number' && Number.isFinite(store.gotoMass)) {
    const pending = store.gotoMass;
    store.set({ gotoMass: null });
    applyGoto(pending);
  }
  unsubscribers.push(store.on('langchange', refresh));
}

export function unmount() {
  closeToolDialog?.(); closeToolDialog = null;
  referenceFormula = null;
  rangeScope.dispose();
  renderedSpectrum = null;
  unsubscribers.forEach((off) => off());
  unsubscribers = [];
  if (chart) { chart.destroy(); chart = null; }
  if (viewEl) { viewEl.remove(); viewEl = null; }
}

async function requestRange(lo, hi) {
  // Reserve the new range even when it uses cached data: resetting or zooming
  // out must invalidate an in-flight detailed request as well.
  const ticket = rangeScope.renew();
  const targetChart = chart;
  const source = store.spectrum;
  if (!viewEl || !targetChart || !source?.mass?.length || store.loadingDataset) return;
  if (!(Number.isFinite(lo) && Number.isFinite(hi) && hi > lo)) return;
  const [fullLo, fullHi] = source.full_range;
  if ((hi - lo) >= (fullHi - fullLo) * 0.9) {
    targetChart.setData(source, { reset: false });
    return;
  }
  try {
    const payload = await api.spectrum({ x0: lo, x1: hi, max_points: 4000 }, { signal: ticket.signal });
    if (!ticket.current() || targetChart !== chart || source !== store.spectrum) return;
    if (payload?.mass?.length) targetChart.setData(payload, { reset: false });
  } catch (error) {
    if (ticket.current() && error.name !== 'AbortError') {
      store.emit('toast', { message: error.message || t('err.http'), kind: 'error' });
    }
  }
}

function canCalibrate() {
  const ds = store.dataset;
  return !!(ds?.analysis_supported === true && /\.raw$/i.test(ds.source_path || ds.name || '')
    && store.spectrum?.mass?.length && !store.loadingDataset && !store.activeJob);
}

function updateControls() {
  if (!viewEl) return;
  const button = viewEl.querySelector('.ctl-calibration');
  button.disabled = !canCalibrate();
  button.textContent = t('action.calibrate');
  button.title = button.disabled ? t('cal.unavailable') : t('cal.title');
  viewEl.querySelector('.ctl-spectral-tools').disabled = store.loadingDataset || !!store.activeJob;
  viewEl.querySelector('.ctl-spectral-tools').textContent = t('spectrum.tools');
  viewEl.querySelector('.ctl-subspectra').disabled = !store.spectrum?.mass?.length
    || store.dataset?.analysis_supported === false || store.loadingDataset || !!store.activeJob;
  viewEl.querySelector('.ctl-subspectra').textContent = t('spectrum.subspectra');
  updateReferenceHint();
}

function updateReferenceHint() {
  if (!viewEl) return;
  const hint = viewEl.querySelector('.spectrum-reference-hint');
  hint.hidden = !referenceFormula;
  hint.querySelector('span').textContent = referenceFormula ? `${referenceFormula} · ${t('spectrum.reference.note')}` : '';
  viewEl.querySelector('.ctl-clear-reference').textContent = t('spectrum.reference.clear');
}

function clearReferences() {
  referenceFormula = null;
  chart?.setOverlays({ references: [] });
  updateReferenceHint();
}

/* Selected-peak marker + integration window band (mirrors Qt Peak Window). */
function applySelection() {
  if (!chart) return;
  const peak = store.selectedPeak;
  if (!peak) {
    chart.setOverlays({ selPeak: null, windowBand: null });
    return;
  }
  const apex = peak.apex_mass || peak.mass;
  let lo = peak.lo_mass; let hi = peak.hi_mass;
  if (!(lo != null && hi != null && hi > lo)) {
    const half = Math.max(1.5 * (peak.fwhm_da || 0), 0.005);
    lo = apex - half; hi = apex + half;
  }
  // zoom to a sensible neighborhood so the window is actually visible
  const span = Math.max((hi - lo) * 12, 1.0);
  const center = (lo + hi) / 2;
  const [curLo, curHi] = [chart.xMin, chart.xMax];
  if (center - span / 2 < curLo || center + span / 2 > curHi) {
    chart.setRange(Math.max(0, center - span / 2), center + span / 2);
  }
  chart.setOverlays({
    selPeak: { mass: apex, label: peak.ion_label || peak.formula || '' },
    windowBand: [lo, hi],
  });
}

function refresh() {
  if (!viewEl) return;
  updateControls();
  const subtitle = viewEl.querySelector('.spectrum-subtitle');
  const hint = viewEl.querySelector('.spectrum-hint');

  // dataset side table
  const kv = viewEl.querySelector('.dataset-kv');
  const ds = store.dataset;
  if (ds) {
    const rows = [
      [t('dataset.file'), ds.name],
      [t('dataset.instrument'), ds.instrument],
      [t('dataset.polarity'), ds.polarity],
      [t('dataset.image'), `${ds.image_shape[0]} × ${ds.image_shape[1]}`],
      [t('dataset.massrange'), `${ds.mass_range_amu[0].toFixed(1)} – ${ds.mass_range_amu[1].toFixed(1)} m/z`],
      [t('dataset.cycles'), String(ds.n_cycles)],
      [t('dataset.depth'), ds.is_depth_profile ? t('dataset.yes') : t('dataset.no')],
      [t('dataset.mode'), t(`dataset.mode.${ds.load_mode}`)],
    ];
    kv.innerHTML = rows
      .map(([k, v]) => `<tr><td>${escapeHtml(k)}</td><td>${escapeHtml(String(v))}</td></tr>`)
      .join('');
    if (ds.notice) {
      hint.hidden = false;
      hint.textContent = translateNotice(ds.notice);
    } else {
      hint.hidden = true;
    }
  } else {
    kv.innerHTML = `<tr><td colspan="2" style="color:var(--text-dim)">${t('err.no.dataset')}</td></tr>`;
    hint.hidden = true;
  }

  // spectrum
  if (store.spectrum && chart) {
    subtitle.textContent = store.annotation?.calibration?.status === 'applied' ? t('spectrum.calibrated') : '';
    if (renderedSpectrum !== store.spectrum) {
      clearReferences();
      rangeScope.renew();
      renderedSpectrum = store.spectrum;
      chart.setData(store.spectrum, { reset: true });
    }
    chart.setOptions({ logY });
    chart.setOverlays({ marks: marksOn ? integerMarks() : [] });
  } else if (chart) {
    clearReferences();
    rangeScope.renew();
    renderedSpectrum = null;
    subtitle.textContent = t('spectrum.no.data');
    chart.setData({ mass: [], intensity: [] });
  }
}

/* Integer-mass marks over local maxima >= 1% of max (mirrors Qt Marks).
 * Server min/max decimation emits per-block [min, max] pairs that may be
 * out of order in mass, so sort by mass before looking for local maxima. */
function integerMarks() {
  const data = store.spectrum;
  if (!data || !data.mass.length) return [];
  const pairs = data.mass
    .map((m, i) => ({ m, v: data.intensity[i] }))
    .sort((a, b) => a.m - b.m);
  const mass = pairs.map((p) => p.m);
  const intensity = pairs.map((p) => p.v);
  let maxV = 0;
  for (const v of intensity) if (v > maxV) maxV = v;
  if (maxV <= 0) return [];
  const span = mass[mass.length - 1] - mass[0];
  const minGap = span * 0.02;
  const marks = [];
  let lastLabel = null;
  for (let i = 1; i < mass.length - 1; i++) {
    if (intensity[i] < maxV * 0.01) continue;
    if (intensity[i] < intensity[i - 1] || intensity[i] < intensity[i + 1]) continue;
    const label = String(Math.round(mass[i]));
    if (label === lastLabel) continue;
    if (marks.length && mass[i] - marks[marks.length - 1].mass < minGap) {
      if (intensity[i] <= marks[marks.length - 1].value) continue;
      marks.pop();
    }
    marks.push({ mass: mass[i], label, value: intensity[i] });
    lastLabel = label;
    if (marks.length >= 15) break;
  }
  return marks.map(({ mass: m, label }) => ({ mass: m, label }));
}

/* Server notices arrive in English; map the known ones to i18n keys. */
function translateNotice(notice) {
  // Replace exact known messages only, retaining any appended failure evidence.
  const known = [
    ['Depth profile metadata loaded; full in-memory cube was skipped. Use depth profile analysis for the streaming pipeline.', 'notice.depth'],
    ['Depth profile metadata loaded; full in-memory cube was skipped. Ion images sum all cycles; depth profiles and 3D use streaming analysis.', 'notice.depth'],
    ['Spectrum metadata loaded; the dense in-memory cube was skipped. A total spectrum will be streamed instead.', 'notice.spectrum'],
    ['Spectrum metadata loaded; the dense in-memory cube was skipped. Total spectrum and ion images use streaming analysis.', 'notice.streamed'],
    ['Unsupported or legacy RAW header; automated analysis is disabled until a validated legacy importer is available.', 'notice.legacy'],
  ];
  return known.reduce((text, [message, key]) => text.replace(message, t(key)), String(notice));
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
