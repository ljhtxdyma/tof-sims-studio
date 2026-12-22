/* Cross-sample depth comparison: select RAW files + tracked ions, render
 * per-cycle profiles and sample totals, export tidy CSV. All science (per-sample
 * self-calibration, event windows, normalization) stays in the Python pipeline. */

import { api } from '../api.js';
import { t } from '../i18n.js';

// One colour per accepted sample (MAX_SAMPLES). The first eight are the
// original palette, with the gold darkened; every colour keeps at least 3:1
// contrast on the chart background. The last eight were chosen among colours
// of similar weight to stay far from every colour already in the list.
const COLORS = [
  '#1673e6', '#e05a2b', '#1b9e5a', '#9b59b6', '#af8700', '#00838f', '#d6336c', '#5c6f82',
  '#4b4b23', '#822d1e', '#1900f0', '#8c5505', '#00694b', '#643c5a', '#697d0f', '#af7d96',
];
const MAX_SAMPLES = 16;
const MAX_IONS = 10;

export function sampleColor(index) {
  return COLORS[index % COLORS.length];
}

const state = {
  pathsText: '',
  ions: [],
  defaultIons: [],
  selectedIons: new Set(),
  dirPath: '',
  dirFiles: [],
  dirSelected: new Set(),
  result: null,
  activeIon: '',
  scale: 'fraction',
  running: false,
  // The server job outlives this view: both ids survive unmount so that the
  // next mount adopts the running job instead of losing or duplicating it.
  jobId: null,
  resultId: null,
  // Status and error keep a key, or the server's own text, rather than a
  // translated string: the shell re-mounts the view on a language change.
  status: null,
  error: null,
  contextLoaded: false,
};

let viewEl = null;
let controller = null;
let observer = null;

export function parseSamplePaths(text) {
  const seen = new Set();
  const paths = [];
  for (const line of String(text || '').split(/\r?\n/)) {
    const value = line.trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    paths.push(value);
  }
  return paths;
}

export function validateComparisonInput(paths, ions) {
  if (paths.length < 2) return 'compare.need.two';
  if (paths.length > MAX_SAMPLES) return 'compare.too.many';
  if (ions.length < 1) return 'compare.need.ion';
  if (ions.length > MAX_IONS) return 'compare.too.many.ions';
  return '';
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function formatCount(value) {
  return Number(value || 0).toLocaleString('en-US');
}

function formatRms(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(2) : '—';
}

export function mount(container) {
  viewEl = document.createElement('div');
  viewEl.className = 'view-split compare-view';
  viewEl.innerHTML = `
    <div class="panel compare-controls">
      <div class="panel-head">${escapeHtml(t('compare.title'))}</div>
      <div class="panel-body compare-controls-body">
        <p class="compare-note">${escapeHtml(t('compare.note'))}</p>
        <label for="compare-dir">${escapeHtml(t('compare.dir.label'))}</label>
        <div class="path-row">
          <input id="compare-dir" class="ctl compare-dir" type="text" spellcheck="false"
                 placeholder="${escapeHtml(t('compare.dir.placeholder'))}" value="${escapeHtml(state.dirPath)}">
          <button type="button" class="tb-btn compare-scan">${escapeHtml(t('compare.dir.scan'))}</button>
        </div>
        <div id="compare-dir-list" class="compare-dir-list"></div>
        <label for="compare-paths">${escapeHtml(t('compare.paths.label'))}</label>
        <textarea id="compare-paths" class="ctl compare-paths" rows="5" spellcheck="false"
                  placeholder="${escapeHtml(t('compare.paths.placeholder'))}">${escapeHtml(state.pathsText)}</textarea>
        <div class="compare-ions-head">
          <span>${escapeHtml(t('compare.ions.label'))}</span>
          <span id="compare-ion-count" class="compare-muted"></span>
        </div>
        <div id="compare-ions" class="compare-ions"></div>
        <div class="compare-actions">
          <button type="button" id="compare-run" class="tb-btn tb-primary">${escapeHtml(t('compare.run'))}</button>
          <button type="button" id="compare-cancel" class="tb-btn" hidden>${escapeHtml(t('action.cancel'))}</button>
        </div>
        <div id="compare-status" class="compare-status" role="status" aria-live="polite"></div>
        <div id="compare-error" class="compare-error" role="alert" hidden></div>
      </div>
    </div>
    <div class="panel compare-results">
      <div class="panel-head">
        <span>${escapeHtml(t('compare.results'))}</span><span class="spacer"></span>
        <a id="compare-export" class="tb-btn tb-small" download hidden>${escapeHtml(t('compare.export'))}</a>
      </div>
      <div class="panel-body" id="compare-results-body">
        <div id="compare-empty" class="sys-feedback" role="status">${escapeHtml(t('compare.empty'))}</div>
        <div id="compare-result" hidden>
          <div id="compare-warnings" class="compare-warnings" hidden></div>
          <div class="compare-toolbar">
            <label>${escapeHtml(t('compare.ion.label'))}
              <select id="compare-ion" class="ctl"></select></label>
            <label>${escapeHtml(t('compare.scale.label'))}
              <select id="compare-scale" class="ctl">
                <option value="fraction">${escapeHtml(t('compare.scale.fraction'))}</option>
                <option value="counts">${escapeHtml(t('compare.scale.counts'))}</option>
              </select></label>
          </div>
          <div id="compare-chart-host"></div>
          <div id="compare-legend" class="compare-legend"></div>
          <div class="compare-table-wrap">
            <table class="data" id="compare-table"></table>
          </div>
          <details class="compare-method">
            <summary>${escapeHtml(t('compare.method'))}</summary>
            <pre id="compare-method-body" class="compare-method-body"></pre>
          </details>
        </div>
      </div>
    </div>`;
  container.appendChild(viewEl);

  bindControls();
  if (!state.contextLoaded) {
    loadContext();
  } else {
    renderIonChoices();
    renderResult();
  }
  if (state.jobId) trackComparison(null);
  else if (!state.result && !state.running) restoreLatest();
  // The run state and the last outcome outlive the view, as the result does.
  setRunning(state.running);
  setStatus(state.status);
  showError(state.error);
}

export function unmount() {
  controller?.abort();
  controller = null;
  observer?.disconnect();
  observer = null;
  // Aborting the wait does not cancel the server job, so jobId, resultId and
  // running are kept: the next mount re-attaches to the same job.
  if (viewEl) { viewEl.remove(); viewEl = null; }
}

async function loadContext() {
  try {
    const data = await api.comparisonContext();
    state.ions = data.ions || [];
    state.defaultIons = data.default_ions || [];
    if (state.selectedIons.size === 0) {
      for (const label of state.defaultIons) state.selectedIons.add(label);
    }
    state.contextLoaded = true;
    if (viewEl) { renderIonChoices(); renderResult(); }
  } catch (error) {
    if (viewEl) showError({ text: error.message });
  }
}

async function restoreLatest() {
  try {
    const payload = await api.comparisonResult();
    if (!viewEl || state.result || state.running) return;
    state.result = payload;
    state.activeIon = payload.ions?.[0]?.label || '';
    renderResult();
  } catch {
    /* no prior result is the normal first-run state */
  }
}

function bindControls() {
  const el = viewEl;
  el.querySelector('.compare-scan').addEventListener('click', scanDirectory);
  el.querySelector('#compare-dir').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); scanDirectory(); }
  });
  el.querySelector('#compare-paths').addEventListener('input', (event) => {
    state.pathsText = event.target.value;
    updateIonCount();
  });
  el.querySelector('#compare-run').addEventListener('click', runComparison);
  el.querySelector('#compare-cancel').addEventListener('click', cancelComparison);
  el.querySelector('#compare-ion').addEventListener('change', (event) => {
    state.activeIon = event.target.value;
    renderResult();
  });
  el.querySelector('#compare-scale').addEventListener('change', (event) => {
    state.scale = event.target.value === 'counts' ? 'counts' : 'fraction';
    renderResult();
  });
  updateIonCount();
}

function updateIonCount() {
  if (!viewEl) return;
  const count = parseSamplePaths(viewEl.querySelector('#compare-paths').value).length;
  const status = viewEl.querySelector('#compare-ion-count');
  if (status) status.textContent = `${count} ${t('compare.samples.unit')}`;
}

function renderIonChoices() {
  if (!viewEl) return;
  const host = viewEl.querySelector('#compare-ions');
  host.innerHTML = state.ions.map((ion) => `
    <label class="compare-ion-option">
      <input type="checkbox" data-ion="${escapeHtml(ion.label)}" ${state.selectedIons.has(ion.label) ? 'checked' : ''}>
      <span><b>${escapeHtml(ion.label)}</b><span class="compare-muted">m/z ${Number(ion.mass).toFixed(2)} · ${Number(ion.dlo) >= 0 ? '+' : ''}${Number(ion.dlo).toFixed(2)}/${Number(ion.dhi) >= 0 ? '+' : ''}${Number(ion.dhi).toFixed(2)}</span></span>
    </label>`).join('');
  host.querySelectorAll('input[data-ion]').forEach((input) => {
    input.addEventListener('change', () => {
      if (input.checked) state.selectedIons.add(input.dataset.ion);
      else state.selectedIons.delete(input.dataset.ion);
    });
  });
}

async function scanDirectory() {
  if (!viewEl) return;
  const input = viewEl.querySelector('#compare-dir');
  const dir = input.value.trim();
  state.dirPath = dir;
  showError(null);
  try {
    const listing = await api.fs(dir || undefined);
    state.dirPath = listing.path || dir;
    input.value = state.dirPath;
    state.dirFiles = (listing.files || []).filter((file) => String(file.name).toLowerCase().endsWith('.raw'));
    state.dirSelected = new Set();
    renderDirList();
  } catch (error) {
    state.dirFiles = [];
    renderDirList();
    showError({ text: error.message });
  }
}

function renderDirList() {
  if (!viewEl) return;
  const host = viewEl.querySelector('#compare-dir-list');
  if (!state.dirFiles.length) {
    host.innerHTML = `<div class="compare-muted">${escapeHtml(t('compare.dir.empty'))}</div>`;
    return;
  }
  host.innerHTML = `
    <div class="compare-dir-head">
      <span class="compare-muted">${escapeHtml(t('compare.dir.files').replace('{n}', String(state.dirFiles.length)))}</span>
      <button type="button" class="tb-btn tb-small compare-dir-add">${escapeHtml(t('compare.dir.add'))}</button>
    </div>
    <div class="compare-dir-files">${state.dirFiles.map((file, index) => `
      <label class="compare-dir-option">
        <input type="checkbox" data-file="${index}">
        <span>${escapeHtml(file.name)}</span>
      </label>`).join('')}</div>`;
  host.querySelectorAll('input[data-file]').forEach((input) => {
    input.addEventListener('change', () => {
      const index = Number(input.dataset.file);
      if (input.checked) state.dirSelected.add(index);
      else state.dirSelected.delete(index);
    });
  });
  host.querySelector('.compare-dir-add').addEventListener('click', () => {
    const existing = parseSamplePaths(state.pathsText);
    for (const index of [...state.dirSelected].sort((a, b) => a - b)) {
      const file = state.dirFiles[index];
      if (file && !existing.includes(file.path)) existing.push(file.path);
    }
    state.pathsText = existing.join('\n');
    if (viewEl) {
      viewEl.querySelector('#compare-paths').value = state.pathsText;
      updateIonCount();
    }
  });
}

function showError(error) {
  state.error = error || null;
  if (!viewEl) return;
  const box = viewEl.querySelector('#compare-error');
  box.hidden = !state.error;
  // A key is the UI's own message and is translated on every render; a text
  // is the server's and is shown as it is.
  box.textContent = state.error?.key ? t(state.error.key) : (state.error?.text || '');
}

function setStatus(status) {
  state.status = status || null;
  if (!viewEl) return;
  const { key, pct } = state.status || {};
  viewEl.querySelector('#compare-status').textContent = key ? t(key) + (pct == null ? '' : ` ${pct}%`) : '';
}

function setRunning(running) {
  state.running = running;
  if (!viewEl) return;
  viewEl.querySelector('#compare-run').disabled = running;
  // Cancel needs a job id, which a submission in flight does not have yet.
  viewEl.querySelector('#compare-cancel').hidden = !running || !state.jobId;
}

async function runComparison() {
  if (!viewEl || state.running) return;
  const paths = parseSamplePaths(viewEl.querySelector('#compare-paths').value);
  state.pathsText = paths.join('\n');
  const ions = [...state.selectedIons];
  const problem = validateComparisonInput(paths, ions);
  if (problem) { showError({ key: problem }); return; }
  showError(null);
  await trackComparison({ paths, ions });
}

// Submit a comparison (body given) or adopt the server job an earlier mount
// left running (body null), wait for it and render its result. Unmounting
// aborts only this wait; the ids then stay in state for the next mount.
async function trackComparison(body) {
  controller = new AbortController();
  const { signal } = controller;
  setRunning(true);
  setStatus({ key: 'compare.running' });
  let outcome = 'failed';
  let failure = null;
  try {
    if (body) {
      // Deliberately not tied to signal: the request may already have created
      // the job on the server, and dropping its id would orphan that job.
      const submitted = await api.compareSamples(body);
      state.jobId = submitted.job_id;
      state.resultId = submitted.result_id;
      // The job can be cancelled from now on, whatever view is mounted.
      setRunning(true);
      if (signal.aborted) {
        // Left during the submission. A view that remounted before the id was
        // known could not adopt the job, so hand it over to that view now.
        if (viewEl) await trackComparison(null);
        return;
      }
    }
    const job = await api.watchJob(state.jobId, {
      signal,
      onProgress: (payload) => {
        if (!viewEl || signal.aborted) return;
        const pct = Math.round(Number(payload?.progress || 0) * 100);
        setStatus({ key: 'compare.running', pct });
      },
    });
    if (job.status === 'cancelled') outcome = 'cancelled';
    else if (job.status !== 'succeeded') throw new Error(job.error || '');
    else {
      const payload = await api.comparisonResult(state.resultId, { signal });
      // A transport may answer before it sees the abort. An aborted run never
      // touches the shared state: the mounted adoption reads this result itself.
      if (signal.aborted) return;
      state.result = payload;
      state.activeIon = payload.ions?.[0]?.label || '';
      outcome = 'done';
    }
  } catch (error) {
    // AbortError: the wait was aborted by unmount. Keep the ids so the next
    // mount re-attaches; the server job itself was not cancelled. The
    // submission is not tied to the signal, so its failures are never this.
    if (error?.name === 'AbortError') return;
    // Left with a job id already known: the next mount adopts that job.
    if (signal.aborted && state.jobId) return;
    // Without a reason from the server, the text is the UI's own. A rejection
    // may carry a value without properties, which must not keep the run alive.
    failure = error?.message ? { text: error.message } : { key: 'compare.failed' };
  }
  // A newer run owns the view: releasing its job is not this run's to do.
  if (controller && controller.signal !== signal) return;
  // The job reached a terminal state or is unknown to the server: release it.
  // The controller is null only because the view was unmounted meanwhile
  // (e.g. the submission failed); the outcome is then kept for the next mount.
  state.jobId = null;
  state.resultId = null;
  setRunning(false);
  if (outcome === 'failed') { setStatus(null); showError(failure); }
  else {
    // An error shown during the run (a failed cancel request) no longer applies.
    setStatus({ key: outcome === 'cancelled' ? 'compare.cancelled' : 'compare.done' });
    showError(null);
  }
  if (viewEl && outcome === 'done') renderResult();
}

async function cancelComparison() {
  const jobId = state.jobId;
  if (!jobId) return;
  setStatus({ key: 'compare.cancelling' });
  try {
    await api.cancelJob(jobId);
  } catch (error) {
    if (viewEl) showError({ text: error.message });
  }
}

function renderResult() {
  if (!viewEl) return;
  const result = state.result;
  const empty = viewEl.querySelector('#compare-empty');
  const panel = viewEl.querySelector('#compare-result');
  const exportLink = viewEl.querySelector('#compare-export');
  if (!result) {
    empty.hidden = false;
    panel.hidden = true;
    exportLink.hidden = true;
    const chartHost = viewEl.querySelector('#compare-chart-host');
    if (chartHost) chartHost.innerHTML = '';
    return;
  }
  empty.hidden = true;
  panel.hidden = false;
  exportLink.hidden = !result.result_id;
  if (result.result_id) {
    exportLink.href = api.comparisonCsvUrl(result.result_id);
  }
  const chartHost = viewEl.querySelector('#compare-chart-host');
  if (chartHost && !chartHost.querySelector('canvas')) {
    chartHost.innerHTML = `<canvas id="compare-chart" class="compare-chart" aria-label="${escapeHtml(t('compare.chart.label'))}"></canvas>`;
  }

  const warnings = result.warnings || [];
  const warningBox = viewEl.querySelector('#compare-warnings');
  warningBox.hidden = !warnings.length;
  warningBox.innerHTML = warnings.map((warning) => `<div>⚠ ${escapeHtml(warning)}</div>`).join('');

  const ionSelect = viewEl.querySelector('#compare-ion');
  const labels = (result.ions || []).map((ion) => ion.label);
  if (!labels.includes(state.activeIon)) state.activeIon = labels[0] || '';
  ionSelect.innerHTML = labels.map((label) => {
    const ion = result.ions.find((item) => item.label === label);
    return `<option value="${escapeHtml(label)}" ${label === state.activeIon ? 'selected' : ''}>${escapeHtml(label)} · m/z ${Number(ion.mass).toFixed(2)}</option>`;
  }).join('');
  const scaleSelect = viewEl.querySelector('#compare-scale');
  scaleSelect.value = state.scale;

  renderTable(result);
  renderLegend(result);
  renderMethod(result);
  drawChart();
  if (viewEl) {
    observer?.disconnect();
    if (typeof ResizeObserver === 'function' && chartHost) {
      observer = new ResizeObserver(() => drawChart());
      observer.observe(chartHost);
    }
  }
}

function renderTable(result) {
  const host = viewEl.querySelector('#compare-table');
  const labels = (result.ions || []).map((ion) => ion.label);
  const head = `<thead><tr>
      <th>${escapeHtml(t('compare.table.sample'))}</th>
      <th class="num">${escapeHtml(t('compare.table.cycles'))}</th>
      <th class="num">${escapeHtml(t('compare.table.rms'))}</th>
      <th class="num">${escapeHtml(t('compare.table.peaks'))}</th>
      ${labels.map((label) => `<th class="num">${escapeHtml(label)}</th>`).join('')}
    </tr></thead>`;
  const rows = (result.samples || []).map((sample) => `<tr>
      <td title="${escapeHtml(sample.path)}">${escapeHtml(sample.name)}</td>
      <td class="num">${escapeHtml(sample.n_cycles)}</td>
      <td class="num">${formatRms(sample.calibration?.rms_residual_ppm)}</td>
      <td class="num">${escapeHtml(sample.calibration?.n_fit_peaks ?? '—')}</td>
      ${labels.map((label) => `<td class="num">${formatCount(sample.totals?.[label])}</td>`).join('')}
    </tr>`).join('');
  host.innerHTML = `${head}<tbody>${rows}</tbody>`;
}

function renderLegend(result) {
  const host = viewEl.querySelector('#compare-legend');
  host.innerHTML = (result.samples || []).map((sample, index) => `
    <span class="compare-legend-item">
      <i style="background:${sampleColor(index)}"></i>${escapeHtml(sample.name)}
    </span>`).join('');
}

function renderMethod(result) {
  const host = viewEl.querySelector('#compare-method-body');
  const method = result.method || {};
  const lines = [
    `${t('compare.method.calibration')}: ${method.calibration || ''}`,
    `${t('compare.method.integration')}: ${method.integration || ''}`,
    `${t('compare.method.normalization')}: ${method.normalization || ''}`,
    `${t('compare.method.alignment')}: ${method.alignment || ''}`,
    `${t('compare.method.polarity')}: ${method.polarity || ''}`,
  ];
  for (const sample of result.samples || []) {
    const cal = sample.calibration || {};
    lines.push(`${sample.name}: slope=${cal.slope}, intercept=${cal.intercept}, peaks=${cal.n_fit_peaks}, RMS=${formatRms(cal.rms_residual_ppm)} ppm`);
  }
  host.textContent = lines.join('\n');
}

function drawChart() {
  if (!viewEl || !state.result) return;
  const canvas = viewEl.querySelector('#compare-chart');
  if (!canvas) return;
  const width = Math.max(canvas.clientWidth || 640, 320);
  const height = 300;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const result = state.result;
  const label = state.activeIon;
  const key = state.scale === 'counts' ? 'series' : 'fractions';
  const samples = result.samples || [];
  const seriesList = samples.map((sample) => (sample[key]?.[label] || []).map(Number));
  const maxCycle = Math.max(1, ...seriesList.map((values) => values.length));
  const maxValue = Math.max(1e-12, ...seriesList.flatMap((values) => values.length ? values : [0]));
  const pad = { left: 62, right: 14, top: 12, bottom: 34 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const x = (cycle) => pad.left + (maxCycle <= 1 ? plotW / 2 : (cycle / (maxCycle - 1)) * plotW);
  const y = (value) => pad.top + plotH - (value / maxValue) * plotH;

  const styles = getComputedStyle(viewEl);
  const border = styles.getPropertyValue('--border-solid').trim() || '#cbd5e1';
  const dim = styles.getPropertyValue('--text-dim').trim() || '#64748b';

  ctx.strokeStyle = border;
  ctx.fillStyle = dim;
  ctx.lineWidth = 1;
  ctx.font = '11px system-ui, sans-serif';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (let step = 0; step <= 4; step += 1) {
    const value = (maxValue * step) / 4;
    const py = y(value);
    ctx.beginPath(); ctx.moveTo(pad.left, py); ctx.lineTo(width - pad.right, py); ctx.stroke();
    const text = state.scale === 'counts' ? formatCount(Math.round(value)) : value.toFixed(2);
    ctx.fillText(text, pad.left - 8, py);
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  for (let step = 0; step <= 4; step += 1) {
    const cycle = Math.round((maxCycle - 1) * step / 4);
    const px = x(cycle);
    ctx.fillText(String(cycle), px, height - pad.bottom + 8);
  }
  ctx.fillText(t('compare.chart.cycle'), pad.left + plotW / 2, height - 14);

  ctx.save();
  ctx.translate(14, pad.top + plotH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(t(state.scale === 'counts' ? 'compare.chart.counts' : 'compare.chart.fraction'), 0, 0);
  ctx.restore();

  seriesList.forEach((values, index) => {
    if (!values.length) return;
    ctx.strokeStyle = sampleColor(index);
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    values.forEach((value, cycle) => {
      const px = x(cycle);
      const py = y(value);
      if (cycle === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    });
    ctx.stroke();
  });
}
