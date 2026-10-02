/* Profiles view: streaming depth summary + exact multi-ion depth curves.
 * Integration belongs to the backend's RAW event path. This view only maps
 * unchanged cycle/count samples into an independently adjustable viewport.
 */

import { RequestScope, scopedJob, withJobActivity } from '../async-state.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { store } from '../store.js';
import { axisTickLayout, formatAxisValue } from '../components/spectrum-chart.js';
import { profileBounds, profileScale, validProfileRange, zoomProfileRange, panProfileRange } from '../components/profile-axes.js';
import { THEME } from '../theme.js';
import { integrationWindow } from './peaks.js';

const CURVE_COLORS = THEME.depthColors;
const AXIS_FIELDS = [['x-min', 'xMin'], ['x-max', 'xMax'], ['y-min', 'yMin'], ['y-max', 'yMax']];
const DEFAULT_QUICK_HALF_WIDTH = 0.25;

let viewEl = null;
let canvas = null;
let ctx = null;
let unsubscribers = [];
let curves = [];       // [{label, color, x[], y[], window}]
let xUnit = 'cycle';   // cycle | time | depth
let sputterRate = 0;   // nm/s, user input
let rateDraft = null;
let quickInputError = '';
let rateInputError = '';
let quickHalfWidth = DEFAULT_QUICK_HALF_WIDTH; // last valid, accepted quick-add window
let logY = true;       // official TOF-DR depth views default to log scale
let preferredUnit = 'auto';
let axisRanges = { x: null, y: null }; // x stored in cycle coordinates, y in unchanged counts
let axisDraft = null; // uncommitted form values survive passive redraws and focus changes
let plotGeometry = null;
let canvasCleanup = null;
let cancelDrag = null;
let rangeError = false;
const scope = new RequestScope(() => store.datasetRevision);
let summaryTask = null;
let summaryFailure = null;
let resizeObserver = null;
let paintFrame = null;
let depthMeta = null;  // {cycles, sputter_interval_s, segmentation}
let clearedSelection = null; // keep an explicit clear across a language remount

export function mount(container) {
  scope.renew();
  summaryFailure = null;
  rateDraft = null; quickInputError = ''; rateInputError = '';
  const cached = store.dataset?.is_depth_profile && store.dataset.analysis_supported !== false
    && store.depthSummary;
  const hasCache = cached && cached.datasetRevision === store.datasetRevision && Array.isArray(cached.curves);
  curves = hasCache ? cached.curves : [];
  depthMeta = hasCache ? cached.depthMeta : null;
  xUnit = hasCache ? cached.xUnit : 'cycle';
  sputterRate = hasCache ? cached.sputterRate : 0;
  logY = hasCache ? cached.logY : true;
  preferredUnit = hasCache ? cached.preferredUnit || 'auto' : 'auto';
  quickHalfWidth = hasCache && Number.isFinite(cached.quickHalfWidth) && cached.quickHalfWidth >= 0.01
    ? cached.quickHalfWidth : DEFAULT_QUICK_HALF_WIDTH;
  axisRanges = hasCache ? { x: cached.axisRanges?.x?.slice() || null, y: cached.axisRanges?.y?.slice() || null }
    : { x: null, y: null };
  axisDraft = hasCache && cached.axisDraft ? { ...cached.axisDraft } : null;
  rangeError = false;
  clearedSelection = hasCache ? cached.clearedSelection ?? null : null;
  failedWindows.clear();
  if (hasCache) for (const [label, window] of cached.failedWindows || []) failedWindows.set(label, window);
  viewEl = document.createElement('div');
  viewEl.className = 'view-split profiles-workspace';
  viewEl.innerHTML = `
    <div class="panel depth-main-panel" style="flex:1">
      <div class="ctx-bar">
        <b data-i18n="profiles.title">${t('profiles.title')}</b>
        <span class="depth-status" role="status" tabindex="-1" style="color:var(--text-dim)"></span>
        <span style="flex:1"></span>
        <label class="quick-add">${t('profiles.quick')}
          <input type="number" class="ctl quick-mass" step="any" min="0" required aria-label="m/z" aria-describedby="profile-quick-input-error" style="width:86px" placeholder="m/z">
          <span style="color:var(--text-dim)">±</span>
          <input type="number" class="ctl quick-half" step="any" min="0.01" required aria-label="${t('profiles.input.window.label')}" aria-describedby="profile-quick-input-error" value="${quickHalfWidth}" style="width:60px">
          <button class="tb-btn tb-small btn-add">＋</button>
        </label>
        <label><input type="checkbox" class="ctl-log" checked> ${t('spectrum.log')}</label>
        <label>${t('profiles.sputter.rate')}
          <input type="number" class="ctl rate-input" min="0" step="any" required aria-describedby="profile-rate-input-error" style="width:80px" value="0">
        </label>
        <button class="tb-btn tb-small btn-clear" title="${t('profiles.clear')}">✕ ${t('profiles.clear')}</button>
      </div>
      <div id="profile-quick-input-error" class="profile-input-error quick-input-error" role="alert" hidden></div>
      <div id="profile-rate-input-error" class="profile-input-error rate-input-error" role="alert" hidden></div>
      <div class="profile-axis-hint summary-error" role="alert" hidden style="color:var(--danger)">
        <span class="summary-error-message"></span>
        <button class="tb-btn tb-small btn-summary-retry">${t('action.retry')}</button>
      </div>
      <div class="profile-axis-hint curve-error" role="alert" hidden style="color:var(--danger)">
        <span class="curve-error-message"></span>
        <button class="tb-btn tb-small btn-curve-retry">${t('profiles.curves.retry')}</button>
      </div>
      <div class="profile-axis-controls">
        <label class="profile-axis-unit">${t('profiles.axis.unit')}
          <select class="ctl axis-x-unit" aria-label="${t('profiles.axis.unit')}">
            <option value="auto">${t('profiles.axis.unit.auto')}</option>
            <option value="cycle">${t('profiles.axis.cycle')}</option>
            <option value="time">${t('profiles.axis.time')}</option>
            <option value="depth">${t('profiles.axis.depth')}</option>
          </select>
        </label>
        <label>${t('profiles.axis.x.range')} <span class="axis-current-unit"></span>
          <input type="number" step="any" class="ctl axis-x-min" aria-label="${t('profiles.axis.x.min')}">
          <span aria-hidden="true">–</span>
          <input type="number" step="any" class="ctl axis-x-max" aria-label="${t('profiles.axis.x.max')}">
        </label>
        <label>${t('profiles.axis.y.range')}
          <input type="number" step="any" min="0" class="ctl axis-y-min" aria-label="${t('profiles.axis.y.min')}">
          <span aria-hidden="true">–</span>
          <input type="number" step="any" min="0" class="ctl axis-y-max" aria-label="${t('profiles.axis.y.max')}">
        </label>
        <button class="tb-btn tb-small btn-axis-apply">${t('profiles.axis.apply')}</button>
        <button class="tb-btn tb-small btn-axis-reset">${t('profiles.axis.reset')}</button>
      </div>
      <div class="profile-axis-hint"><span>${t('profiles.axis.gestures')}</span>
        <span class="axis-feedback" role="status" aria-live="polite"></span>
      </div>
      <div class="panel-body" style="overflow:hidden"><div class="chart-box depth-box"></div></div>
    </div>
    <div class="panel side-panel" style="width:340px">
      <div class="panel-head">${t('profiles.curve')}</div>
      <div class="panel-body curve-table-wrap"></div>
      <div class="hint-strip curve-guidance">${t('profiles.empty')}</div>
    </div>`;
  container.appendChild(viewEl);

  const box = viewEl.querySelector('.depth-box');
  canvas = document.createElement('canvas');
  box.appendChild(canvas);
  ctx = canvas.getContext('2d');
  canvas.setAttribute('aria-label', `${t('profiles.title')}. ${t('profiles.axis.gestures')}`);
  canvas.style.touchAction = 'none';
  bindCanvas();
  bindAxisControls();
  resizeObserver = new ResizeObserver(draw);
  resizeObserver.observe(box);
  // repaint once the hidden-at-mount container gains real size
  const mountedView = viewEl;
  const firstPaint = () => {
    if (viewEl !== mountedView) return;
    if (box.clientWidth > 0 && box.clientHeight > 0) { draw(); return; }
    paintFrame = requestAnimationFrame(firstPaint);
  };
  paintFrame = requestAnimationFrame(firstPaint);

  viewEl.querySelector('.btn-summary-retry').addEventListener('click', () => {
    if (viewEl === mountedView && summaryFailure) runDepthSummary();
  });

  const rateInput = viewEl.querySelector('.rate-input');
  rateInput.addEventListener('input', () => { rateDraft = rateInput.value; });
  rateInput.addEventListener('change', (ev) => {
    const value = numericInputValue(ev.target);
    if (!Number.isFinite(value) || value < 0) {
      rateDraft = ev.target.value;
      rateInputError = 'profiles.input.rate.invalid';
      rateInput.setAttribute('aria-invalid', 'true');
      renderInputErrors();
      return;
    }
    rateDraft = null; rateInputError = '';
    rateInput.setAttribute('aria-invalid', 'false');
    renderInputErrors();
    sputterRate = value;
    axisDraft = null;
    cancelDrag?.();
    rebuildAxes();
    cacheState();
    renderCurveTable();
    draw();
  });
  viewEl.querySelector('.btn-clear').addEventListener('click', () => {
    scope.renew(); pendingWindows.clear(); pumping = null; scheduledPump = null; summaryTask = null;
    summaryFailure = null; renderSummaryFailure();
    failedWindows.clear(); renderCurveFailure();
    curves = [];
    axisRanges = { x: null, y: null }; axisDraft = null; rangeError = false;
    cancelDrag?.();
    clearedSelection = selectionKey();
    cacheState();
    setStatus(t('status.ready'));
    renderCurveTable();
    draw();
  });
  viewEl.querySelector('.btn-curve-retry').addEventListener('click', () => {
    if (store.loadingDataset || pumping?.current() || scheduledPump?.current()) return;
    for (const [label, window] of [...failedWindows]) requestCurve(label, window.lo, window.hi);
  });
  viewEl.querySelector('.ctl-log').addEventListener('change', (ev) => {
    logY = ev.target.checked;
    cancelDrag?.();
    if (logY && axisRanges.y?.[0] <= 0) axisRanges.y = null;
    rangeError = false;
    cacheState();
    draw();
  });
  const quickMass = viewEl.querySelector('.quick-mass');
  const quickHalf = viewEl.querySelector('.quick-half');
  const quickAdd = async () => {
    const mass = numericInputValue(quickMass);
    const half = numericInputValue(quickHalf);
    quickMass.setAttribute('aria-invalid', 'false');
    quickHalf.setAttribute('aria-invalid', 'false');
    if (!Number.isFinite(mass) || mass <= 0) {
      quickMass.setAttribute('aria-invalid', 'true');
      quickInputError = 'profiles.input.mass.invalid';
      renderInputErrors();
      return;
    }
    if (!Number.isFinite(half) || half < 0.01 || half > mass) {
      quickHalf.setAttribute('aria-invalid', 'true');
      quickInputError = 'profiles.input.window.invalid';
      renderInputErrors();
      return;
    }
    const lo = mass - half, hi = mass + half;
    if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo < 0 || hi <= lo) {
      quickMass.setAttribute('aria-invalid', 'true');
      quickHalf.setAttribute('aria-invalid', 'true');
      quickInputError = 'profiles.input.window.range.invalid';
      renderInputErrors();
      return;
    }
    // No depthMeta requirement: the exact window pass carries its own cycle
    // count and sputter interval, so curves can start before the coarse
    // summary finishes (it still runs for interfaces/entry state).
    if (!requestCurve(quickLabel(mass), lo, hi)) {
      quickInputError = 'profiles.input.unavailable';
      renderInputErrors();
      return;
    }
    quickHalfWidth = half;
    quickInputError = '';
    renderInputErrors();
    quickMass.value = '';
    quickMass.focus();
  };
  viewEl.querySelector('.btn-add').addEventListener('click', quickAdd);
  for (const input of [quickMass, quickHalf]) {
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); quickAdd(); }
    });
  }

  syncControls();
  if (hasCache) {
    refresh();
    if (clearedSelection !== selectionKey()) onSelectionChanged();
  } else {
    onDataset(store.dataset);
  }
  unsubscribers.push(store.on('dataset', onDataset));
  unsubscribers.push(store.on('loadingDataset', renderSummaryFailure));
  unsubscribers.push(store.on('selectedPeaks', onSelectionChanged));
  unsubscribers.push(store.on('llmWindows', (windows) => {
    if (!windows?.length) return;
    store.set({ llmWindows: [] });
    for (const w of windows) requestCurve(w.label, w.lo, w.hi);
  }));
  // consume windows that fired before this view mounted
  if (store.llmWindows && store.llmWindows.length) {
    const pending = store.llmWindows;
    store.set({ llmWindows: [] });
    for (const w of pending) requestCurve(w.label, w.lo, w.hi);
  }
  unsubscribers.push(store.on('langchange', refresh));
}

export function unmount() {
  scope.dispose(); pendingWindows.clear(); pumping = null; scheduledPump = null; summaryTask = null;
  summaryFailure = null;
  failedWindows.clear();
  resizeObserver?.disconnect(); resizeObserver = null;
  cancelAnimationFrame(paintFrame); paintFrame = null;
  canvasCleanup?.(); canvasCleanup = null; cancelDrag = null; plotGeometry = null;
  depthMeta = null;
  unsubscribers.forEach((off) => off());
  unsubscribers = [];
  if (viewEl) { viewEl.remove(); viewEl = null; }
  canvas = null; ctx = null; curves = [];
}

/* ---- data flow ---------------------------------------------------------- */

async function onDataset(dataset) {
  scope.renew(); pumping = null; scheduledPump = null; summaryTask = null;
  summaryFailure = null; renderSummaryFailure();
  curves = [];
  depthMeta = null;
  xUnit = 'cycle'; sputterRate = 0; logY = true;
  quickHalfWidth = DEFAULT_QUICK_HALF_WIDTH;
  rateDraft = null; quickInputError = ''; rateInputError = '';
  for (const selector of ['.quick-mass', '.quick-half', '.rate-input']) {
    viewEl.querySelector(selector).setAttribute('aria-invalid', 'false');
  }
  renderInputErrors();
  preferredUnit = 'auto'; axisRanges = { x: null, y: null }; axisDraft = null; rangeError = false;
  cancelDrag?.();
  clearedSelection = null;
  pendingWindows.clear(); // never apply the previous dataset's queued windows
  failedWindows.clear(); renderCurveFailure();
  syncControls();
  draw();
  renderCurveTable();
  if (!dataset || store.loadingDataset || dataset.analysis_supported === false) return;
  if (!dataset.is_depth_profile) {
    setStatus(t('profiles.need.depth'));
    return;
  }
  await runDepthSummary();
}

async function runDepthSummary() {
  if (!viewEl || !store.dataset?.is_depth_profile || store.loadingDataset
      || store.dataset.analysis_supported === false) return;
  if (depthMeta) return;
  if (summaryTask?.ticket.current()) return summaryTask.promise;
  const ticket = scope.capture();
  const task = { ticket };
  summaryTask = task;
  renderSummaryFailure();
  task.promise = (async () => {
    setStatus(t('status.working'));
    try {
      const job = await scopedJob(api, () => api.depth(), ticket,
        (p) => setStatus(`${p.message || ''} ${Math.round((p.progress || 0) * 100)}%`), { kind: 'depth' });
      if (!ticket.current() || !job) return;
      if (job.status === 'failed') { showSummaryFailure('job.failed', job.error); return; }
      if (job.status === 'cancelled' || job.result?.stale) { showSummaryFailure('job.cancelled'); return; }
      summaryFailure = null; renderSummaryFailure();
      depthMeta = {
        cycles: job.result.cycles,
        sputter_interval_s: job.result.sputter_interval_s,
        segmentation: job.result.segmentation,
      };
      rebuildAxes();
      cacheState();
      draw();
      setStatus(t('job.done'));
      onSelectionChanged();
    } catch (err) {
      if (ticket.current()) showSummaryFailure('job.failed', err.message);
    } finally {
      if (summaryTask === task) { summaryTask = null; renderSummaryFailure(); }
    }
  })();
  return task.promise;
}

function showSummaryFailure(key, detail = '') {
  // Exact-window curves carry the same required depth metadata and can finish
  // while the optional summary request is still pending.
  if (depthMeta) return;
  summaryFailure = { key, detail };
  setStatus(detail || t(key));
  renderSummaryFailure();
}

function renderSummaryFailure() {
  if (!viewEl) return;
  const warning = viewEl.querySelector('.summary-error');
  const retry = viewEl.querySelector('.btn-summary-retry');
  const busy = !!summaryTask?.ticket.current() || store.loadingDataset;
  if ((!summaryFailure || busy) && document.activeElement === retry) viewEl.querySelector('.depth-status').focus();
  warning.hidden = !summaryFailure;
  viewEl.querySelector('.summary-error-message').textContent = summaryFailure
    ? [t(summaryFailure.key), summaryFailure.detail].filter(Boolean).join(' · ') : '';
  retry.textContent = t('action.retry');
  retry.disabled = busy;
  if (summaryFailure && !busy) setStatus(summaryFailure.detail || t(summaryFailure.key));
}

/* Multi-selection aware: selected windows share bounded RAW scan batches. */
async function onSelectionChanged() {
  if (!viewEl || !store.dataset?.is_depth_profile || store.loadingDataset
      || store.dataset.analysis_supported === false) return;
  if (!store.selectedPeaks?.length && !store.selectedPeak) return;
  const ticket = scope.capture();
  if (!depthMeta) await runDepthSummary();
  if (!ticket.current() || !depthMeta) return;
  const peaks = store.selectedPeaks?.length ? store.selectedPeaks
    : (store.selectedPeak ? [store.selectedPeak] : []);
  for (const peak of peaks) {
    const [lo, hi] = integrationWindow(peak);
    const label = peak.ion_label || peak.formula || `${Number(peak.mass).toFixed(2)}`;
    if (curves.some((curve) => curve.label === label && curve.window[0] === lo && curve.window[1] === hi)) continue;
    requestCurve(label, lo, hi);
  }
}

/* Exact-window curves: pending windows are coalesced into ONE streaming
 * pass per batch, so queueing five ions costs one RAW scan, not five. */
const pendingWindows = new Map(); // label -> {lo, hi}
const failedWindows = new Map(); // label -> last failed {lo, hi, error}; explicit retry only
// Keep each submission within the backend's bounded depth-window allocation.
const MAX_WINDOWS_PER_REQUEST = 128;
let pumping = null;
let scheduledPump = null;

function requestCurve(label, lo, hi) {
  if (!viewEl || !store.dataset?.is_depth_profile || store.loadingDataset
      || store.dataset.analysis_supported === false) return false;
  const active = pumping?.current() && pumping.windows?.get(label);
  if (active && active.lo === lo && active.hi === hi) {
    pendingWindows.delete(label);
    return true;
  }
  pendingWindows.set(label, { lo, hi });
  if (pumping?.current() || scheduledPump?.current()) return true;
  // Collect every synchronously selected window before the RAW pass starts.
  const ticket = scope.capture();
  scheduledPump = ticket;
  renderCurveFailure();
  queueMicrotask(() => {
    if (scheduledPump !== ticket || !ticket.current()) return;
    scheduledPump = null;
    pump();
  });
  return true;
}

function numericInputValue(input) {
  // Explicit parsing also protects non-browser consumers from prefix parsing
  // and empty strings. Native validity adds bad-input/minimum enforcement.
  if (!input.value.trim() || (input.checkValidity && !input.checkValidity())) return NaN;
  return Number(input.value);
}

function renderInputErrors() {
  if (!viewEl) return;
  for (const [selector, key] of [['.quick-input-error', quickInputError], ['.rate-input-error', rateInputError]]) {
    const message = viewEl.querySelector(selector);
    message.hidden = !key;
    message.textContent = key ? t(key) : '';
  }
}

async function pump() {
  if (pumping?.current()) return; // current pump picks up newly pending windows
  const ticket = scope.capture();
  pumping = ticket;
  renderCurveFailure();
  try {
    while (ticket.current() && pendingWindows.size) {
      const wanted = [...pendingWindows.entries()]
        .slice(0, MAX_WINDOWS_PER_REQUEST)
        .map(([label, w]) => ({ label, lo: w.lo, hi: w.hi }));
      for (const { label } of wanted) pendingWindows.delete(label);
      ticket.windows = new Map(wanted.map((window) => [window.label, window]));
      try {
        setStatus(t('status.working'));
        await withJobActivity('depth_batch', ticket, async (activity) => {
        const response = await api.depthCurves(wanted);
        if (!ticket.current()) {
          if (response.job_id) api.cancelJob(response.job_id).catch(() => {});
          return;
        }
        let payload;
        if (response.job_id) {
          const job = await scopedJob(api, async () => response, ticket,
            (p) => setStatus(`${p.message || ''} ${Math.round((p.progress || 0) * 100)}%`), { activity });
          if (!ticket.current() || !job) return;
          if (job.status === 'failed') { recordCurveFailure(wanted, job.error || t('job.failed')); return; }
          if (job.status === 'cancelled' || job.result?.stale) { setStatus(t('job.cancelled')); return; }
          payload = await api.depthWindowCurves({ signal: ticket.signal });
        } else {
          payload = response;
        }
        if (!ticket.current()) return;
        // A new window for this label supersedes the result of this pass.
        applyExactCurves(payload, wanted.filter((w) => !pendingWindows.has(w.label)));
        setStatus(t('job.done'));
        });
      } catch (err) {
        if (ticket.current()) recordCurveFailure(wanted, err.message || t('job.failed'));
      }
    }
  } finally {
    if (pumping === ticket) { pumping = null; renderCurveFailure(); }
  }
}

function recordCurveFailure(wanted, error) {
  // Queued edits own the latest bounds; never offer obsolete bounds for retry.
  for (const window of wanted) if (!pendingWindows.has(window.label)) {
    failedWindows.set(window.label, { lo: window.lo, hi: window.hi, error });
  }
  cacheState(); renderCurveFailure(); setStatus(error);
}

function renderCurveFailure() {
  if (!viewEl) return;
  const warning = viewEl.querySelector('.curve-error');
  warning.hidden = failedWindows.size === 0;
  const error = [...failedWindows.values()].at(-1)?.error || '';
  viewEl.querySelector('.curve-error-message').textContent = failedWindows.size
    ? `${t('profiles.curves.partial')} (${failedWindows.size})${error ? ` · ${error}` : ''}` : '';
  viewEl.querySelector('.btn-curve-retry').disabled = !!pumping?.current() || !!scheduledPump?.current();
}

function applyExactCurves(payload, wanted) {
  if (!payload || !payload.curves) return;
  if (!depthMeta) {
    depthMeta = {
      cycles: payload.cycles.length,
      sputter_interval_s: payload.sputter_interval_s,
      segmentation: {},
    };
  }
  summaryFailure = null; renderSummaryFailure();
  const exact = new Map();
  // The API retains its historical +1 display convention and explicitly labels
  // that offset. Restore true counts in a fresh view-owned array exactly once;
  // never alter the response arrays used by other consumers or assume an offset
  // for older payloads which do not declare one.
  const displayOffset = Number.isFinite(payload.display_offset) && payload.display_offset >= 0
    ? payload.display_offset : 0;
  for (const entry of wanted) {
    const sourceValues = payload.curves[entry.label];
    if (sourceValues) {
      exact.set(entry.label, { entry, values: sourceValues.map((value) => value - displayOffset) });
      failedWindows.delete(entry.label);
    }
  }
  // merge: keep existing colours/order, add/update from this pass
  const merged = [];
  for (const c of curves) {
    if (exact.has(c.label)) {
      const { entry, values } = exact.get(c.label);
      merged.push({
        label: c.label,
        color: c.color,
        payload: { mass: (entry.lo + entry.hi) / 2, cycles: payload.cycles, intensity: values },
        window: [entry.lo, entry.hi],
        interfaces: [],
      });
      exact.delete(c.label);
    } else {
      merged.push(c);
    }
  }
  for (const [label, { entry, values }] of exact) {
    merged.push({
      label,
      color: CURVE_COLORS[merged.length % CURVE_COLORS.length],
      payload: { mass: (entry.lo + entry.hi) / 2, cycles: payload.cycles, intensity: values },
      window: [entry.lo, entry.hi],
      interfaces: [],
    });
  }
  curves = merged;
  clearedSelection = null;
  rebuildAxes();
  cacheState();
  renderCurveFailure();
  renderCurveTable();
  draw();
}

/* Label a manually entered mass with the closest assigned peak, if any. */
function quickLabel(mass) {
  const peaks = (store.annotation && store.annotation.peaks) || [];
  let best = null;
  for (const p of peaks) {
    if (Math.abs(p.mass - mass) < 0.12 && (!best || p.intensity > best.intensity)) best = p;
  }
  if (best && (best.ion_label || best.formula)) return best.ion_label || best.formula;
  return `${Number(mass).toFixed(2)}`;
}

function xValues(payload) {
  const scale = profileScale(xUnit, depthMeta?.sputter_interval_s, sputterRate);
  return payload.cycles.map((cycle) => cycle * scale);
}

function xLabel() {
  if (xUnit === 'depth') return t('profiles.axis.depth');
  if (xUnit === 'time') return t('profiles.axis.time');
  return t('profiles.axis.cycle');
}

function rebuildAxes() {
  const units = availableUnits();
  if (preferredUnit !== 'auto' && !units.includes(preferredUnit)) preferredUnit = 'auto';
  xUnit = preferredUnit === 'auto' ? units.at(-1) : preferredUnit;
  syncControls();
}

function availableUnits() {
  const units = ['cycle'];
  const interval = depthMeta?.sputter_interval_s;
  if (Number.isFinite(interval) && interval > 0) {
    units.push('time');
    if (sputterRate > 0 && Number.isFinite(interval * sputterRate) && interval * sputterRate > 0) units.push('depth');
  }
  return units;
}

function currentRange() {
  const automatic = profileBounds(curves, logY);
  const scale = profileScale(xUnit, depthMeta?.sputter_interval_s, sputterRate);
  return {
    xMin: (axisRanges.x?.[0] ?? automatic.xMin) * scale,
    xMax: (axisRanges.x?.[1] ?? automatic.xMax) * scale,
    yMin: axisRanges.y?.[0] ?? automatic.yMin,
    yMax: axisRanges.y?.[1] ?? automatic.yMax,
  };
}

function applyViewport(range) {
  if (!curves.length || !validProfileRange(range, logY)) return false;
  const scale = profileScale(xUnit, depthMeta?.sputter_interval_s, sputterRate);
  const cycleRange = [range.xMin / scale, range.xMax / scale];
  if (!cycleRange.every(Number.isFinite) || cycleRange[1] <= cycleRange[0]) return false;
  axisRanges = { x: cycleRange, y: [range.yMin, range.yMax] };
  axisDraft = null;
  rangeError = false;
  cacheState(); draw();
  return true;
}

function resetViewport() {
  if (!curves.length) return;
  cancelDrag?.(); axisRanges = { x: null, y: null }; axisDraft = null; rangeError = false;
  cacheState(); draw();
}

function bindAxisControls() {
  const apply = () => {
    const values = AXIS_FIELDS.map(([name]) => {
      const text = viewEl.querySelector(`.axis-${name}`).value.trim();
      return text === '' ? NaN : Number(text);
    });
    const [xMin, xMax, yMin, yMax] = values;
    cancelDrag?.();
    if (!applyViewport({ xMin, xMax, yMin, yMax })) {
      rangeError = true;
      syncAxisFeedback();
    }
  };
  viewEl.querySelector('.btn-axis-apply').addEventListener('click', apply);
  viewEl.querySelector('.btn-axis-reset').addEventListener('click', resetViewport);
  for (const [name] of AXIS_FIELDS) {
    const input = viewEl.querySelector(`.axis-${name}`);
    input.addEventListener('input', () => {
      // Freeze the entire form once editing starts: an asynchronously added
      // curve must not silently replace another bound between this edit and Apply.
      axisDraft = Object.fromEntries(AXIS_FIELDS.map(([field]) => [field, viewEl.querySelector(`.axis-${field}`).value]));
      cacheState();
    });
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') apply();
    });
  }
  viewEl.querySelector('.axis-x-unit').addEventListener('change', (ev) => {
    preferredUnit = ev.target.value;
    cancelDrag?.(); axisDraft = null; rangeError = false;
    rebuildAxes(); cacheState(); draw();
  });
}

function syncAxisFeedback() {
  if (!viewEl) return;
  const feedback = viewEl.querySelector('.axis-feedback');
  feedback.textContent = rangeError ? t(logY ? 'profiles.axis.invalid.log' : 'profiles.axis.invalid')
    : curves.length && logY ? t('profiles.axis.log.zero') : '';
  feedback.className = `axis-feedback${rangeError ? ' axis-error' : ''}`;
}

function syncAxisControls(range = currentRange()) {
  if (!viewEl) return;
  const enabled = curves.length > 0;
  for (const [name, key] of AXIS_FIELDS) {
    const input = viewEl.querySelector(`.axis-${name}`);
    input.disabled = !enabled;
    input.value = enabled ? axisDraft?.[name] ?? String(Number(range[key].toPrecision(12))) : '';
  }
  for (const selector of ['.btn-axis-apply', '.btn-axis-reset', '.axis-x-unit', '.ctl-log']) {
    viewEl.querySelector(selector).disabled = !enabled;
  }
  viewEl.querySelector('.axis-current-unit').textContent = xLabel();
  syncAxisFeedback();
}

/* ---- rendering ----------------------------------------------------------- */

function setStatus(text) {
  if (viewEl) viewEl.querySelector('.depth-status').textContent = failedWindows.size
    && (text === t('job.done') || text === t('status.ready')) ? t('profiles.curves.partial') : text || '';
}

function renderCurveTable() {
  if (!viewEl) return;
  viewEl.querySelector('.curve-guidance').textContent = t(curves.length ? 'profiles.ready.hint' : 'profiles.empty');
  const wrap = viewEl.querySelector('.curve-table-wrap');
  if (!curves.length) { wrap.innerHTML = ''; return; }
  const rows = curves.map((c) => `
    <tr>
      <td><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:${c.color};margin-right:4px;vertical-align:-1px"></span>${escapeHtml(c.label)}</td>
      <td class="num">${c.payload.mass.toFixed(4)}</td>
      <td class="num">${c.window[0].toFixed(3)}</td>
      <td class="num">${c.window[1].toFixed(3)}</td>
      <td class="ctr">${(c.interfaces || []).length ? `${t('profiles.interface')} ×${c.interfaces.length}` : ''}</td>
    </tr>`).join('');
  wrap.innerHTML = `
    <table class="data">
      <thead><tr><th>${t('profiles.curve')}</th><th class="num">m/z</th>
      <th class="num">${t('peaks.col.lo')}</th><th class="num">${t('peaks.col.hi')}</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

const PAD = { left: 66, right: 16, top: 16, bottom: 36 };

function draw() {
  if (!canvas || !viewEl) return;
  plotGeometry = null;
  const range = currentRange();
  syncAxisControls(range);
  const box = canvas.parentElement;
  const dpr = window.devicePixelRatio || 1;
  const w = box.clientWidth || 300;
  const h = box.clientHeight || 200;
  canvas.width = w * dpr; canvas.height = h * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = THEME.chartBg;
  ctx.fillRect(0, 0, w, h);
  if (!curves.length) {
    delete canvas.dataset.xRange; delete canvas.dataset.yRange;
    ctx.fillStyle = THEME.axisText;
    ctx.font = '13px "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    const lines = [], maxWidth = Math.max(1, w - 32);
    let line = '';
    // Keep English words together and allow CJK text to wrap between glyphs.
    // The measured fallback also handles a word wider than a narrow canvas.
    for (const token of t('profiles.empty').match(/[A-Za-z0-9-]+|[^A-Za-z0-9-]/gu) || []) {
      if (line && ctx.measureText(line + token).width > maxWidth) {
        lines.push(line.trimEnd()); line = '';
      }
      for (const glyph of token) {
        if (!line && /\s/u.test(glyph)) continue;
        if (line && ctx.measureText(line + glyph).width > maxWidth) {
          lines.push(line.trimEnd()); line = '';
        }
        line += glyph;
      }
    }
    if (line) lines.push(line.trimEnd());
    const lineHeight = 20, firstY = h / 2 - (lines.length - 1) * lineHeight / 2;
    lines.forEach((text, index) => ctx.fillText(text, w / 2, firstY + index * lineHeight));
    return;
  }

  const plotW = w - PAD.left - PAD.right;
  const plotH = h - PAD.top - PAD.bottom;
  if (plotW <= 0 || plotH <= 0 || !validProfileRange(range, logY)) return;
  const { xMin, xMax, yMin, yMax } = range;
  plotGeometry = { range, plotW, plotH, width: w, height: h };
  canvas.dataset.xRange = JSON.stringify([xMin, xMax]);
  canvas.dataset.yRange = JSON.stringify([yMin, yMax]);
  canvas.dataset.xUnit = xUnit;
  canvas.dataset.yScale = logY ? 'log' : 'linear';
  const px = (x) => PAD.left + ((x - xMin) / (xMax - xMin)) * plotW;
  // Exact counts are never offset: zero/nonpositive values create a gap on a
  // logarithmic axis, because log(0) cannot be represented.
  const logLo = Math.log10(yMin);
  const logHi = Math.log10(yMax);
  const py = (y) => PAD.top + plotH - (
    logY
      ? (Math.log10(y) - logLo) / (logHi - logLo)
      : (y - yMin) / (yMax - yMin)
  ) * plotH;

  // grid + ticks
  ctx.font = '11px "Cascadia Mono", Consolas, monospace';
  ctx.fillStyle = THEME.axisText;
  ctx.strokeStyle = THEME.grid;
  for (const tick of axisTickLayout(xMin, xMax, plotW, { measureText: (text) => ctx.measureText(text).width })) {
    const x = px(tick.value);
    ctx.beginPath(); ctx.moveTo(x, PAD.top); ctx.lineTo(x, PAD.top + plotH); ctx.stroke();
    ctx.textAlign = 'center';
    ctx.fillText(tick.label, PAD.left + tick.labelPosition, h - PAD.bottom + 16);
  }
  let yTicks = logY
    ? axisTickLayout(logLo, logHi, plotH, { vertical: true, kind: 'log' })
      .map((tick) => ({ value: 10 ** tick.value, label: tick.label }))
    : axisTickLayout(yMin, yMax, plotH, { vertical: true, kind: 'counts' });
  // Small log windows need readable counts between powers of ten too.
  if (logY && yTicks.length < 2) yTicks = axisTickLayout(yMin, yMax, plotH, { vertical: true, kind: 'counts' });
  for (const tick of yTicks) {
    const y = py(tick.value);
    ctx.beginPath(); ctx.moveTo(PAD.left, y); ctx.lineTo(PAD.left + plotW, y); ctx.stroke();
    ctx.textAlign = 'right';
    ctx.fillText(tick.label || formatAxisValue(tick.value, yMax - yMin, 'counts'), PAD.left - 7, y + 4);
  }
  ctx.strokeStyle = THEME.panelBorder;
  ctx.strokeRect(PAD.left, PAD.top, plotW, plotH);

  // axis titles
  ctx.textAlign = 'center';
  ctx.fillText(xLabel(), PAD.left + plotW / 2, h - 6);
  ctx.save();
  ctx.translate(12, PAD.top + plotH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText(t('spectrum.intensity'), 0, 0);
  ctx.restore();

  // Pan and manual ranges must never paint curves/markers over axis labels.
  ctx.save();
  ctx.beginPath(); ctx.rect(PAD.left, PAD.top, plotW, plotH); ctx.clip();

  // interface markers (from the strongest curve)
  const withInterfaces = curves.find((c) => (c.interfaces || []).length);
  if (withInterfaces) {
    ctx.strokeStyle = THEME.interface;
    ctx.setLineDash([4, 4]);
    for (const iface of withInterfaces.interfaces) {
      const xs = xValues(withInterfaces.payload);
      const idx = iface.cycle;
      if (idx < 0 || idx >= xs.length) continue;
      const x = px(xs[idx]);
      ctx.beginPath(); ctx.moveTo(x, PAD.top); ctx.lineTo(x, PAD.top + plotH); ctx.stroke();
    }
    ctx.setLineDash([]);
  }

  // The adjacent colour-keyed table identifies curves at every zoom level.
  for (const c of curves) {
    const xs = xValues(c.payload);
    ctx.strokeStyle = c.color;
    ctx.fillStyle = c.color;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    let started = false;
    xs.forEach((x, i) => {
      const value = c.payload.intensity[i];
      if (!Number.isFinite(x) || !Number.isFinite(value) || (logY && value <= 0)) { started = false; return; }
      const xx = px(x); const yy = py(value);
      if (!Number.isFinite(xx) || !Number.isFinite(yy)) { started = false; return; }
      if (!started) { ctx.moveTo(xx, yy); started = true; } else ctx.lineTo(xx, yy);
      if (logY && !(c.payload.intensity[i - 1] > 0) && !(c.payload.intensity[i + 1] > 0)) {
        ctx.fillRect(xx - 1.5, yy - 1.5, 3, 3);
      }
    });
    ctx.stroke();
  }
  ctx.restore();
}

function bindCanvas() {
  const target = canvas;
  let drag = null;
  const handlers = [];
  const on = (name, callback, options) => {
    target.addEventListener(name, callback, options);
    handlers.push(() => target.removeEventListener(name, callback, options));
  };
  const point = (ev) => {
    if (!plotGeometry) return null;
    const rect = target.getBoundingClientRect?.();
    // Keep hit testing in the same CSS-pixel coordinates as the drawn axes,
    // including when browser zoom or a CSS transform scales the canvas.
    const x = rect?.width > 0 && Number.isFinite(ev.clientX)
      ? (ev.clientX - rect.left) * plotGeometry.width / rect.width : ev.offsetX;
    const y = rect?.height > 0 && Number.isFinite(ev.clientY)
      ? (ev.clientY - rect.top) * plotGeometry.height / rect.height : ev.offsetY;
    return Number.isFinite(x) && Number.isFinite(y) ? { x, y } : null;
  };
  const inside = (position) => position && plotGeometry
    && position.x >= PAD.left && position.y >= PAD.top
    && position.x <= PAD.left + plotGeometry.plotW && position.y <= PAD.top + plotGeometry.plotH;
  const wheelAxis = (position) => {
    if (!position || position.x < 0 || position.y < 0
        || position.x > plotGeometry.width || position.y > plotGeometry.height) return null;
    const onX = position.x >= PAD.left && position.x <= PAD.left + plotGeometry.plotW;
    const onY = position.y >= PAD.top && position.y <= PAD.top + plotGeometry.plotH;
    // Axis labels and outer margins belong to the chart too. Each axis strip
    // zooms its own range; the plot and corner areas zoom both ranges.
    return onX && !onY ? 'x' : onY && !onX ? 'y' : 'both';
  };
  cancelDrag = () => {
    if (drag && target.hasPointerCapture?.(drag.pointerId)) target.releasePointerCapture(drag.pointerId);
    drag = null; target.style.cursor = 'grab';
  };
  on('wheel', (ev) => {
    const position = point(ev);
    const hoveredAxis = wheelAxis(position);
    // Some browsers report Shift+wheel or horizontal trackpads as deltaX.
    const delta = ev.deltaY || ev.deltaX;
    if (!hoveredAxis || !Number.isFinite(delta) || delta === 0) return;
    const { range, plotW, plotH } = plotGeometry;
    const pixels = delta * (ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? plotH : 1);
    // Small trackpad deltas make small changes. Bound a single burst, without
    // restricting the accumulated viewport or snapping it to data bounds.
    const factor = Math.exp(Math.max(-1.2, Math.min(1.2, pixels * 0.002)));
    ev.preventDefault(); cancelDrag();
    const next = zoomProfileRange(range, Math.max(0, Math.min(1, (position.x - PAD.left) / plotW)),
      Math.max(0, Math.min(1, 1 - (position.y - PAD.top) / plotH)), factor, logY,
      ev.altKey ? 'y' : ev.shiftKey ? 'x' : hoveredAxis);
    if (next) applyViewport(next);
  }, { passive: false });
  on('pointerdown', (ev) => {
    const position = point(ev);
    if (ev.button !== 0 || !inside(position)) return;
    drag = { ...position, pointerId: ev.pointerId, ...plotGeometry };
    target.setPointerCapture(ev.pointerId); target.style.cursor = 'grabbing';
    ev.preventDefault();
  });
  on('pointermove', (ev) => {
    if (!drag || ev.pointerId !== drag.pointerId) return;
    const position = point(ev);
    if (!position) return;
    const next = panProfileRange(drag.range, (position.x - drag.x) / drag.plotW,
      (position.y - drag.y) / drag.plotH, logY);
    if (next) applyViewport(next);
  });
  for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) on(name, cancelDrag);
  on('dblclick', (ev) => { if (wheelAxis(point(ev))) resetViewport(); });
  canvasCleanup = () => { cancelDrag(); handlers.forEach((off) => off()); };
  target.style.cursor = 'grab';
}

function refresh() {
  if (!viewEl) return;
  if (store.dataset && store.dataset.is_depth_profile && store.dataset.analysis_supported !== false && !store.loadingDataset) {
    if (!summaryTask && !pumping && !scheduledPump) setStatus(t('status.ready'));
  } else {
    setStatus(store.dataset ? t('profiles.need.depth') : '');
  }
  renderCurveTable();
  renderCurveFailure();
  renderSummaryFailure();
  renderInputErrors();
  draw();
}

function syncControls() {
  if (!viewEl) return;
  viewEl.querySelector('.rate-input').value = rateDraft ?? String(sputterRate);
  viewEl.querySelector('.ctl-log').checked = logY;
  viewEl.querySelector('.axis-x-unit').value = preferredUnit;
  const units = availableUnits();
  for (const option of viewEl.querySelector('.axis-x-unit').querySelectorAll('option')) {
    option.disabled = option.value !== 'auto' && !units.includes(option.value);
  }
}

function cacheState() {
  if (!store.dataset?.is_depth_profile || store.dataset.analysis_supported === false) return;
  store.set({ depthSummary: { datasetRevision: store.datasetRevision, curves, depthMeta, xUnit,
    sputterRate, logY, clearedSelection, preferredUnit, quickHalfWidth,
    failedWindows: [...failedWindows.entries()],
    axisDraft: axisDraft ? { ...axisDraft } : null,
    axisRanges: { x: axisRanges.x?.slice() || null, y: axisRanges.y?.slice() || null } } });
}

function selectionKey() {
  const peaks = store.selectedPeaks?.length ? store.selectedPeaks
    : (store.selectedPeak ? [store.selectedPeak] : []);
  return JSON.stringify(peaks.map((peak) => [
    peak.ion_label || peak.formula || Number(peak.mass).toFixed(2), ...integrationWindow(peak),
  ]));
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
