/* Derived spectra keep a captured source identity and never replace measured data. */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, scopedJob } from '../async-state.js';
import { SpectrumChart } from './spectrum-chart.js';

const node = (tag, className = '', text = '') => {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
};
const numberText = (value) => Number.isFinite(value)
  ? value.toLocaleString(undefined, { maximumSignificantDigits: 8 }) : '—';
const numeric = (input) => input.value.trim() === '' ? NaN : Number(input.value);

export function showSubspectraDialog({ initialRange } = {}) {
  const root = document.getElementById('modal-root');
  if (!root || !store.dataset || store.loadingDataset) return () => {};
  const dataset = store.dataset, generation = dataset.generation;
  const revision = store.datasetRevision, annotation = store.annotation, view = store.view;
  const previousFocus = document.activeElement;
  const overlay = node('div', 'modal-overlay');
  const modal = overlay.appendChild(node('section', 'modal subspectra-modal'));
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'subspectra-title');
  const head = modal.appendChild(node('div', 'modal-head'));
  head.appendChild(node('span', '', t('subs.title'))).id = 'subspectra-title';
  function button(parent, className, key) {
    const value = parent.appendChild(node('button', `tb-btn tb-small ${className}`, t(key)));
    value.type = 'button';
    return value;
  }
  const closeButton = button(head, 'tb-ghost subs-close', 'action.close');
  const body = modal.appendChild(node('div', 'modal-body'));
  body.appendChild(node('p', 'subs-note', t('subs.note')));
  const sourceInfo = body.appendChild(node('p', 'subs-source'));
  const form = body.appendChild(node('div', 'subs-form'));
  const fields = [];
  function label(parent, className, key) {
    return parent.appendChild(node('label', `subs-field ${className}`, t(key)));
  }
  function select(parent, className, key, options) {
    const wrapper = label(parent, '', key);
    const value = wrapper.appendChild(node('select', `ctl ${className}`));
    for (const [id, optionKey] of options) {
      const option = value.appendChild(node('option', '', t(optionKey)));
      option.value = id;
    }
    value.value = options[0][0];
    fields.push(value);
    return value;
  }
  function input(parent, className, key, value = '0', step = 'any') {
    const wrapper = label(parent, '', key);
    const field = wrapper.appendChild(node('input', `ctl ${className}`));
    field.type = 'number'; field.step = step; field.value = value;
    fields.push(field);
    return field;
  }
  const source = select(form, 'subs-source-select', 'subs.source', [
    ['display', 'subs.source.display'], ['dense', 'subs.source.dense'],
  ]);
  const aggregation = select(form, 'subs-aggregation', 'subs.aggregation', [
    ['sum', 'subs.aggregation.sum'], ['mean', 'subs.aggregation.mean'],
  ]);
  const axisNote = body.appendChild(node('p', 'subs-note subs-axis'));
  const denseFields = body.appendChild(node('div', 'subs-dense'));
  const cycleRow = denseFields.appendChild(node('div', 'subs-form'));
  const cycleMode = select(cycleRow, 'subs-cycle-mode', 'subs.cycles', [
    ['all', 'subs.cycles.all'], ['single', 'subs.cycles.single'],
  ]);
  const cycle = input(cycleRow, 'subs-cycle', 'subs.cycle.index', '0', '1');
  const spatialMode = select(cycleRow, 'subs-spatial-mode', 'subs.spatial', [
    ['all', 'subs.spatial.all'], ['pixel', 'subs.spatial.pixel'], ['roi', 'subs.spatial.roi'],
  ]);
  const pixelFields = denseFields.appendChild(node('div', 'subs-form subs-pixel-fields'));
  const pixelX = input(pixelFields, 'subs-pixel-x', 'subs.pixel.x', '0', '1');
  const pixelY = input(pixelFields, 'subs-pixel-y', 'subs.pixel.y', '0', '1');
  const roiFields = denseFields.appendChild(node('div', 'subs-form subs-roi-fields'));
  const x0 = input(roiFields, 'subs-x0', 'subs.roi.x0', '0', '1');
  const x1 = input(roiFields, 'subs-x1', 'subs.roi.x1', '1', '1');
  const y0 = input(roiFields, 'subs-y0', 'subs.roi.y0', '0', '1');
  const y1 = input(roiFields, 'subs-y1', 'subs.roi.y1', '1', '1');
  const denseNote = denseFields.appendChild(node('p', 'subs-note subs-dimensions'));
  const massFields = body.appendChild(node('div', 'subs-form subs-mass-fields'));
  const massMode = select(massFields, 'subs-mass-mode', 'subs.mass.range', [
    ['all', 'subs.mass.all'], ['custom', 'subs.mass.custom'],
  ]);
  const massLo = input(massFields, 'subs-mass-lo', 'subs.mass.lo');
  const massHi = input(massFields, 'subs-mass-hi', 'subs.mass.hi');
  const controls = body.appendChild(node('div', 'subs-controls'));
  const retry = button(controls, 'subs-context-retry', 'subs.retry.context');
  const submit = button(controls, 'tb-primary subs-submit', 'subs.run');
  const cancel = button(controls, 'subs-cancel', 'action.cancel');
  const progress = controls.appendChild(node('progress', 'subs-progress'));
  progress.max = 1; progress.value = 0;
  progress.setAttribute('aria-label', t('subs.running'));
  const status = body.appendChild(node('p', 'subs-status'));
  status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
  const results = body.appendChild(node('section', 'subs-results'));
  results.hidden = true;
  results.appendChild(node('h3', '', t('subs.result')));
  const summary = results.appendChild(node('p', 'subs-summary'));
  const preview = results.appendChild(node('p', 'subs-note subs-preview-note'));
  const chartControls = results.appendChild(node('div', 'subs-controls'));
  const reset = button(chartControls, 'subs-reset', 'subs.reset');
  const logLabel = label(chartControls, 'subs-log-label', 'subs.log');
  const logY = logLabel.appendChild(node('input', 'subs-log'));
  logY.type = 'checkbox';
  results.appendChild(node('p', 'subs-note', t('subs.log.note')));
  const chartHost = results.appendChild(node('div', 'subs-chart'));
  chartHost.setAttribute('role', 'img'); chartHost.setAttribute('aria-label', t('subs.result'));
  const evidence = results.appendChild(node('dl', 'subs-evidence'));
  const provenance = results.appendChild(node('p', 'subs-note subs-provenance'));
  const downloads = results.appendChild(node('div', 'subs-controls'));
  const csv = button(downloads, 'subs-download-csv', 'subs.download.csv');
  const audit = button(downloads, 'subs-download-audit', 'subs.download.audit');
  root.replaceChildren(overlay);

  let disposed = false, context = null, loading = false, busy = false, downloading = false;
  let attempted = false, currentResult = null, chart = null;
  const identity = () => !disposed && overlay.isConnected && store.dataset === dataset
    && store.dataset.generation === generation && store.datasetRevision === revision
    && store.annotation === annotation && store.view === view && !store.loadingDataset;
  const scope = new RequestScope(identity), downloadScope = new RequestScope(identity);
  const subscriptions = [];
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  for (const topic of ['dataset', 'datasetRevision', 'annotation', 'loadingDataset', 'view']) {
    subscriptions.push(store.on(topic, () => { if (!identity()) close(); }));
  }
  subscriptions.push(store.on('langchange', close));
  function close() {
    if (disposed) return;
    const ownedFocus = overlay.isConnected;
    disposed = true; scope.dispose(); downloadScope.dispose();
    chart?.destroy(); chart = null;
    subscriptions.forEach((off) => off()); observer.disconnect();
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function message(text, error = false) {
    status.textContent = text;
    status.className = `subs-status${error ? ' subs-error' : ''}`;
  }
  function errorMessage(error) {
    const message = error?.message || '';
    if (message.includes('spectral-value limit')) return t('subs.input.limit');
    if (message.includes('at least two spectrum points')) return t('subs.invalid.bins');
    if (message.includes('ROI selects no pixels')) return t('subs.invalid.roi');
    if (error?.status === 409 || message.includes('No sub-spectrum for the current dataset')) return t('subs.stale');
    return message || t('job.failed');
  }
  function clearResult() {
    downloadScope.renew(); downloading = false; currentResult = null;
    chart?.destroy(); chart = null; results.hidden = true;
    summary.textContent = ''; evidence.replaceChildren(); provenance.textContent = '';
  }
  function update() {
    const dense = source.value === 'dense', ready = !!context?.[source.value]?.supported;
    for (const field of fields) field.disabled = busy || loading || !context;
    aggregation.disabled ||= !dense;
    denseFields.hidden = !dense;
    cycle.disabled ||= !dense || cycleMode.value === 'all';
    pixelFields.hidden = !dense || spatialMode.value !== 'pixel';
    roiFields.hidden = !dense || spatialMode.value !== 'roi';
    for (const field of [pixelX, pixelY]) field.disabled ||= pixelFields.hidden;
    for (const field of [x0, x1, y0, y1]) field.disabled ||= roiFields.hidden;
    massLo.disabled ||= massMode.value === 'all'; massHi.disabled ||= massMode.value === 'all';
    retry.hidden = context !== null || loading;
    submit.disabled = !ready || busy || loading;
    submit.textContent = t(attempted ? 'subs.rerun' : 'subs.run');
    cancel.hidden = !busy; progress.hidden = !busy;
    csv.disabled = audit.disabled = downloading || !currentResult || busy;
  }
  function syncSource(useInitial = false) {
    if (!context) return;
    const selected = context[source.value];
    const range = selected?.mass_range;
    massMode.value = 'all';
    if (Array.isArray(range) && range.length === 2) {
      massLo.value = String(range[0]); massHi.value = String(range[1]);
      if (useInitial && Array.isArray(initialRange) && initialRange.length === 2
        && initialRange.every(Number.isFinite) && initialRange[0] < initialRange[1]
        && initialRange[0] >= range[0] && initialRange[1] <= range[1]) {
        massMode.value = 'custom'; massLo.value = String(initialRange[0]); massHi.value = String(initialRange[1]);
      }
    } else { massLo.value = ''; massHi.value = ''; }
    if (source.value === 'display') aggregation.value = 'sum';
    axisNote.textContent = t(source.value === 'display' ? 'subs.axis.display' : 'subs.axis.dense');
    const [height, width] = context.dense?.image_shape || [];
    cycle.min = 0; cycle.max = Math.max(0, (context.dense?.n_cycles || 1) - 1);
    pixelX.min = pixelY.min = 0; pixelX.max = Math.max(0, width - 1); pixelY.max = Math.max(0, height - 1);
    x0.min = y0.min = 0; x1.min = y1.min = 1;
    x0.max = Math.max(0, width - 1); x1.max = width;
    y0.max = Math.max(0, height - 1); y1.max = height;
    x1.value = String(width || 1); y1.value = String(height || 1);
    denseNote.textContent = `${t('subs.dimensions')}: ${width || '—'} × ${height || '—'} · ${t('subs.cycles')}: ${context.dense?.n_cycles || '—'}. ${t('subs.bounds.note')}`;
    message(selected?.supported ? '' : t('subs.unsupported'), !selected?.supported);
    update();
  }
  async function loadContext() {
    if (!identity() || busy || loading) return;
    const ticket = scope.renew(); loading = true; update(); message(t('status.working'));
    try {
      const value = await api.subspectraContext({ signal: ticket.signal });
      if (!ticket.current()) return;
      if (value?.generation !== generation) throw new Error(t('subs.stale'));
      context = value;
      sourceInfo.textContent = `${value.source || dataset.name || ''} · ${t('subs.generation')}: ${generation}`;
      if (!value.display?.supported && value.dense?.supported) source.value = 'dense';
      syncSource(true);
    } catch (error) { if (ticket.current()) message(errorMessage(error), true); }
    finally { if (ticket.current()) { loading = false; update(); } }
  }
  function requestBody() {
    const dense = source.value === 'dense';
    const params = { generation, source: source.value, cycle: null, roi: null,
      mass_range: null, aggregation: dense ? aggregation.value : 'sum' };
    if (massMode.value === 'custom') {
      const lo = numeric(massLo), hi = numeric(massHi), range = context[source.value]?.mass_range;
      if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo >= hi
        || !range || lo < range[0] || hi > range[1]) throw new Error(t('subs.invalid.mass'));
      params.mass_range = [lo, hi];
    }
    if (!dense) return params;
    if (cycleMode.value === 'single') {
      const index = numeric(cycle);
      if (!Number.isInteger(index) || index < 0 || index >= context.dense.n_cycles) throw new Error(t('subs.invalid.cycle'));
      params.cycle = index;
    }
    const [height, width] = context.dense.image_shape;
    if (spatialMode.value === 'pixel') {
      const x = numeric(pixelX), y = numeric(pixelY);
      if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 || x >= width || y >= height) throw new Error(t('subs.invalid.pixel'));
      params.roi = { x0: x, x1: x + 1, y0: y, y1: y + 1 };
    } else if (spatialMode.value === 'roi') {
      const box = { x0: numeric(x0), x1: numeric(x1), y0: numeric(y0), y1: numeric(y1) };
      if (!Object.values(box).every(Number.isInteger) || box.x0 < 0 || box.y0 < 0
        || box.x1 > width || box.y1 > height || box.x0 >= box.x1 || box.y0 >= box.y1) throw new Error(t('subs.invalid.roi'));
      params.roi = box;
    }
    return params;
  }
  function renderResult(result) {
    currentResult = result; results.hidden = false;
    const unit = t(`subs.unit.${result.unit}`);
    summary.textContent = `${t('subs.points')}: ${numberText(result.n_points)} · ${t('subs.mass.range')}: ${result.full_range.map(numberText).join(' – ')} m/z · ${unit}`;
    preview.textContent = `${t(result.decimated ? 'subs.preview.decimated' : 'subs.preview.full')} ${t('subs.preview.export')}`;
    chart = new SpectrumChart(chartHost);
    chart.setOptions({ logY: logY.checked, yLabel: unit, fractionalLogY: true,
      valueFormatter: (value) => `${numberText(value)} ${unit}` });
    chart.setData({ mass: result.mass, intensity: result.intensity });
    if (result.full_range[0] < result.full_range[1]) chart.setRange(...result.full_range);
    evidence.replaceChildren();
    for (const key of ['source_counts', 'selected_counts', 'intensity_sum', 'selected_pixels', 'selected_cycles']) {
      if (result.evidence?.[key] == null) continue;
      evidence.appendChild(node('dt', '', t(`subs.evidence.${key}`)));
      evidence.appendChild(node('dd', '', numberText(result.evidence[key])));
    }
    const params = result.parameters || {};
    const selectedCycle = params.cycle == null ? t('subs.cycles.all') : String(params.cycle);
    const selectedRoi = params.roi
      ? `[${params.roi.x0}, ${params.roi.x1}) × [${params.roi.y0}, ${params.roi.y1})` : t('subs.spatial.all');
    provenance.textContent = `${t(`subs.source.${params.source || source.value}`)} · ${t(`subs.aggregation.${params.aggregation || aggregation.value}`)} · ${t('subs.cycles')}: ${selectedCycle} · ${t('subs.spatial')}: ${selectedRoi} · ${t('subs.provenance')}: ${t('subs.provenance.deterministic')}. ${t('subs.provenance.full')}`;
  }
  async function run() {
    if (!identity() || busy || loading || !context?.[source.value]?.supported) return;
    let body;
    try { body = requestBody(); }
    catch (error) { message(error.message, true); return; }
    const ticket = scope.renew(); clearResult(); busy = true; attempted = true;
    let submittedId = null;
    progress.value = 0; update(); message(t('subs.running'));
    try {
      const job = await scopedJob(api, async () => {
        const created = await api.deriveSubspectrum(body);
        submittedId = created.job_id;
        return created;
      }, ticket, (value) => {
        progress.value = Number.isFinite(value.progress) ? Math.min(1, Math.max(0, value.progress)) : 0;
        message(`${t('subs.running')} ${Math.round(progress.value * 100)}%`);
      });
      if (!ticket.current() || !job) return;
      if (job.status === 'cancelled') { message(t('job.cancelled')); return; }
      if (job.status !== 'succeeded') throw new Error(job.error || t('job.failed'));
      if (job.result?.generation !== generation || !job.result?.result_id || job.result?.stale) throw new Error(t('subs.stale'));
      const result = await api.subspectrumResult(job.result.result_id, { signal: ticket.signal });
      if (!ticket.current()) return;
      if (result?.generation !== generation || result.result_id !== job.result.result_id) throw new Error(t('subs.stale'));
      if (!Array.isArray(result.mass) || !Array.isArray(result.intensity) || !result.mass.length
        || result.mass.length !== result.intensity.length || !Array.isArray(result.full_range)
        || result.full_range.length !== 2 || !result.full_range.every(Number.isFinite)
        || !result.mass.every(Number.isFinite) || !result.intensity.every((value) => Number.isFinite(value) && value >= 0)
        || !Number.isInteger(result.n_points) || result.n_points < result.mass.length
        || !['counts', 'counts_per_pixel_cycle'].includes(result.unit)) throw new Error(t('subs.invalid.result'));
      renderResult(result); message(t('subs.complete'));
    } catch (error) {
      if (ticket.current()) {
        if (submittedId) api.cancelJob(submittedId).catch(() => {});
        clearResult(); message(errorMessage(error), true);
      }
    }
    finally { if (ticket.current()) { busy = false; update(); } }
  }
  async function download(kind) {
    if (!identity() || !currentResult || busy || downloading) return;
    const result = currentResult, ticket = downloadScope.renew();
    downloading = true; update(); message(t('subs.downloading'));
    try {
      // The server also rejects a replaced result id. Check before and after
      // fetching bytes so a late completed request cannot trigger a stale save.
      const verified = await api.subspectrumResult(result.result_id, { signal: ticket.signal });
      if (!ticket.current() || currentResult !== result) return;
      if (verified?.generation !== generation || verified.result_id !== result.result_id) throw new Error(t('subs.stale'));
      const blob = await api.subspectrumDownload(result.result_id, kind, { signal: ticket.signal });
      if (!ticket.current() || currentResult !== result) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = kind === 'csv' ? 'subspectrum.csv' : 'subspectrum-audit.json';
      overlay.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      message(t('subs.downloaded'));
    } catch (error) { if (ticket.current()) message(errorMessage(error), true); }
    finally { if (ticket.current()) { downloading = false; update(); } }
  }
  function changed(event) {
    if (!identity() || busy || loading) return;
    scope.renew(); clearResult();
    if (event.target === source) syncSource();
    else { message(''); update(); }
  }
  for (const field of fields) field.addEventListener(field.tagName === 'SELECT' ? 'change' : 'input', changed);
  closeButton.addEventListener('click', close);
  retry.addEventListener('click', loadContext); submit.addEventListener('click', run);
  cancel.addEventListener('click', () => {
    if (!identity() || !busy) return;
    scope.renew(); busy = false; clearResult(); message(t('job.cancelled')); update();
  });
  reset.addEventListener('click', () => {
    if (identity() && currentResult && chart) chart.setRange(...currentResult.full_range);
  });
  logY.addEventListener('change', () => { if (identity()) chart?.setOptions({ logY: logY.checked }); });
  csv.addEventListener('click', () => download('csv')); audit.addEventListener('click', () => download('audit'));
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  overlay.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key !== 'Tab') return;
    const visible = (element) => {
      for (let parent = element; parent && parent !== overlay; parent = parent.parentElement) if (parent.hidden) return false;
      return true;
    };
    const items = [...overlay.querySelectorAll('button, input, select')].filter((element) => !element.disabled && visible(element));
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  });
  closeButton.focus(); update(); void loadContext();
  return close;
}
