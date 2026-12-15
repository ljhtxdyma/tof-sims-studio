/* App shell: view router, open flow with job progress, status bar, i18n. */

import { api } from './api.js';
import * as i18n from './i18n.js';
import { store } from './store.js';
import { JobController, LatestIntent, RequestScope, subscribeJobActivity } from './async-state.js';
import { activityLabel, mountJobFeedback, stageLabel } from './components/job-feedback.js';
import { mountTableOverflow } from './components/table-overflow.js';
import { showOpenDialog } from './components/open-dialog.js';
import { showSpectralToolsDialog } from './components/spectral-tools-dialog.js';
import * as spectrumView from './views/spectrum.js';
import * as peaksView from './views/peaks.js';
import * as imagesView from './views/images.js';
import * as profilesView from './views/profiles.js';
import * as volumeView from './views/volume.js';
import * as qcView from './views/qc.js';
import * as compareView from './views/compare.js';
import * as systemView from './views/system.js';

const VIEW_ICONS = {
  spectrum: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 20V10M8 20V4M13 20v-9M18 20V7M22 20H2"/></svg>',
  peaks: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 20l4-9 3 6 4-13 3 8 4-4"/></svg>',
  images: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M3 17l5-4 4 3 5-5 4 4"/></svg>',
  profiles: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 20V3M3 20h18"/><path d="M5 16c3 0 4-9 7-9s4 5 7 5" /></svg>',
  '3d': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 2l8 4.5v9L12 20l-8-4.5v-9L12 2z"/><path d="M12 11L4 6.5M12 11l8-4.5M12 11v9"/></svg>',
  qc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 12h4l2-6 4 12 2-6h6"/></svg>',
  compare: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 19V5M4 19h16"/><path d="M6 15c3-7 4 2 7-4s4 5 6-5"/></svg>',
  system: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="7" rx="1.5"/><rect x="3" y="14" width="18" height="7" rx="1.5"/><circle cx="7" cy="7.5" r="1" fill="currentColor"/><circle cx="7" cy="17.5" r="1" fill="currentColor"/></svg>',
};

const views = {
  spectrum: spectrumView,
  peaks: peaksView,
  images: imagesView,
  profiles: profilesView,
  '3d': volumeView,
  qc: qcView,
  compare: compareView,
  system: systemView,
};

let currentView = null;
let jobFeedback = null;
let tableOverflow = null;
let shellActivities = [];
const viewHost = () => document.getElementById('view-host');

function switchView(key) {
  if (!views[key] || key === store.view) return;
  store.set({ view: key });
}

function renderTabs() {
  const tabs = document.getElementById('view-tabs');
  for (const [key, label] of Object.entries(orderViews())) {
    const existing = [...tabs.children].find((button) => button.dataset.view === key);
    const btn = existing || document.createElement('button');
    btn.id = `view-tab-${key}`;
    btn.dataset.view = key;
    btn.className = 'view-tab' + (store.view === key ? ' active' : '');
    btn.tabIndex = store.view === key ? 0 : -1;
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-selected', String(store.view === key));
    btn.setAttribute('aria-controls', 'view-host');
    btn.innerHTML = `${VIEW_ICONS[key].replace('<svg ', '<svg aria-hidden="true" ')}<span class="tab-label">${i18n.t(label)}</span>`;
    if (!existing) {
      btn.addEventListener('click', () => switchView(key));
      btn.addEventListener('keydown', (event) => {
        const keys = Object.keys(orderViews());
        const index = keys.indexOf(key);
        const next = event.key === 'ArrowRight' ? keys[(index + 1) % keys.length]
          : event.key === 'ArrowLeft' ? keys[(index + keys.length - 1) % keys.length]
          : event.key === 'Home' ? keys[0] : event.key === 'End' ? keys.at(-1) : null;
        if (!next || event.altKey || event.ctrlKey || event.metaKey) return;
        event.preventDefault();
        switchView(next);
        [...tabs.children].find((button) => button.dataset.view === next)?.focus();
      });
      tabs.appendChild(btn);
    }
  }
  viewHost().setAttribute('role', 'tabpanel');
  viewHost().setAttribute('aria-labelledby', `view-tab-${store.view}`);
}

function orderViews() {
  return {
    spectrum: 'view.spectrum',
    peaks: 'view.peaks',
    images: 'view.images',
    profiles: 'view.profiles',
    '3d': 'view.3d',
    qc: 'view.qc',
    compare: 'view.compare',
    system: 'view.system',
  };
}

function mountView() {
  if (currentView && currentView.unmount) currentView.unmount();
  viewHost().innerHTML = '';
  if (!store.dataset && store.view !== 'system' && store.view !== 'compare') {
    currentView = null;
    viewHost().appendChild(buildIntro());
    return;
  }
  currentView = views[store.view];
  currentView.mount(viewHost(), { store, api, i18n });
}

/* ---------- status bar + jobs ---------- */

function setStatus(message) {
  const active = shellActivities.filter((record) => record.finishedAt === null);
  document.getElementById('status-message').textContent = !store.activeJob && active.length
    ? activityLabel(active.at(-1)) : message;
}

function setBusySpinner(on) {
  document.getElementById('status-spinner').hidden = !on;
  document.getElementById('job-shimmer').classList.toggle('active', !!on);
}

function showProgress({ progress, message }) {
  const fill = document.getElementById('progress-fill');
  document.getElementById('progress-wrap').hidden = false;
  const pct = Math.round((progress || 0) * 100);
  fill.style.width = `${pct}%`;
  document.getElementById('progress-pct').textContent = `${pct}%`;
  if (message) setStatus(`${stageLabel(message, i18n.t) || i18n.t('activity.finalizing')} · ${pct}%`);
}

function hideProgress() {
  document.getElementById('progress-wrap').hidden = true;
}

/* Non-blocking toast (bottom-right). kind: ok | warn | error | info */
function toast(message, { kind = 'info', sub = '', timeout = 4200 } = {}) {
  const root = document.getElementById('toast-root');
  const el = document.createElement('div');
  el.className = `toast ${kind === 'info' ? '' : kind}`;
  el.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  const icon = { ok: '✓', warn: '⚠', error: '✕', info: 'ℹ' }[kind] || 'ℹ';
  el.innerHTML = `<span style="font-size:13px">${icon}</span>
    <div><div class="toast-msg">${escapeHtml(message)}</div>
    ${sub ? `<div class="toast-sub">${escapeHtml(sub)}</div>` : ''}</div>`;
  root.appendChild(el);
  setTimeout(() => {
    el.classList.add('leaving');
    setTimeout(() => el.remove(), 260);
  }, timeout);
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

const jobs = new JobController({
  api, store,
  onBusy: (busy) => {
    if (busy) showProgress({ progress: 0 }); else hideProgress();
  },
  onProgress: showProgress,
  onError: showError,
});

function showError(error) {
  if (error.name === 'AbortError') return;
  if (error.code === 'network_unavailable') {
    document.getElementById('connection-notice').hidden = false;
  }
  setStatus(`${i18n.t('job.failed')}: ${error.message}`);
  toast(i18n.t('job.failed'), { kind: 'error', sub: error.message });
}

async function runJob(kind, create, { doneMessage, deferSuccess = false } = {}) {
  if (jobs.active) { setStatus(i18n.t('status.working')); return null; }
  const job = await jobs.run(kind, create);
  if (!job) return null;
  if (job.status === 'failed') { showError(new Error(job.error || '')); return null; }
  if (job.status === 'cancelled' || job.result?.stale) {
    setStatus(i18n.t('job.cancelled'));
    return null;
  }
  if (!deferSuccess) {
    setStatus(doneMessage || i18n.t('job.done'));
    if (doneMessage) toast(doneMessage, { kind: 'ok' });
  }
  return job;
}

/* ---------- calibration chip ---------- */

function updateFileTitle() {
  const el = document.getElementById('file-title');
  const ds = store.dataset;
  if (!ds || !ds.name) { el.hidden = true; return; }
  el.hidden = false;
  el.title = ds.source_path || ds.name;
  el.innerHTML = `<span class="ft-dot"></span>${escapeHtml(ds.name)}`
    + (ds.is_depth_profile ? ' · DEPTH' : '');
}

/* Server-computed full-spectrum total. Decimated display bins are never a
 * valid count estimate, and zoomed-window counts have a different meaning. */
function updateTotalCounts() {
  const el = document.getElementById('status-total');
  if (!el) return;
  const total = [store.annotation?.total_counts, store.spectrum?.total_counts]
    .find((value) => Number.isFinite(value) && value >= 0);
  el.hidden = total === undefined;
  el.textContent = total === undefined ? ''
    : `Σ ${total >= 1e6 ? (total / 1e6).toFixed(2) + 'E6' : total >= 1e3 ? (total / 1e3).toFixed(1) + 'E3' : Math.round(total)} cts`;
}

function updateCalChip() {
  const chip = document.getElementById('chip-cal');
  const calibration = store.annotation && store.annotation.calibration;
  const notice = document.getElementById('quality-notice');
  const caution = calibration && (calibration.status !== 'applied' || calibration.warnings?.length
    || !Number.isFinite(calibration.rms_residual_ppm) || calibration.rms_residual_ppm < 0);
  notice.hidden = !store.dataset || store.loadingDataset || !caution;
  notice.textContent = caution ? `⚠ ${i18n.t(calibration.status === 'applied' ? 'chip.cal.warning' : 'chip.cal.unapplied')}` : '';
  const modeChip = document.getElementById('chip-mode');
  if (store.dataset) {
    modeChip.hidden = false;
    modeChip.textContent = store.dataset.is_depth_profile
      ? 'DEPTH PROFILE'
      : `SPECTRUM · ${store.dataset.polarity.toUpperCase()}`;
  } else {
    modeChip.hidden = true;
  }
  if (calibration && calibration.status === 'applied') {
    const rms = calibration.rms_residual_ppm;
    chip.hidden = false;
    const valid = Number.isFinite(rms) && rms >= 0;
    const warning = !valid || !!calibration.warnings?.length;
    chip.className = `chip ${warning ? 'chip-warn' : 'chip-ok'}`;
    chip.textContent = `CAL ${valid ? rms.toFixed(1) + ' ppm' : '—'}${warning ? ' ⚠' : ''}`;
    chip.title = i18n.t(warning ? 'chip.cal.warning' : 'chip.cal.fit');
  } else if (store.dataset) {
    chip.hidden = false;
    chip.className = 'chip chip-warn';
    chip.textContent = i18n.t('chip.no.cal');
    chip.title = i18n.t('chip.cal.unapplied');
  } else {
    chip.hidden = true;
  }
}

/* ---------- open flow ---------- */

const opens = new LatestIntent();
const datasetRequests = new RequestScope(() => store.datasetRevision);
let stateOperations = 0;
let sessionReads = 0;
let passivePending = false;
let passiveRunning = false;
let shellDisposed = false;
let localCalibrationRefresh = null;

function sessionBusy() {
  return stateOperations > 0 || store.loadingDataset || !!jobs.active
    || shellActivities.some((record) => record.finishedAt === null);
}

function queuePassiveSync({ localCalibration = false } = {}) {
  if (shellDisposed) return;
  if (localCalibration) localCalibrationRefresh = {
    dataset: store.dataset,
    activityIds: new Set(shellActivities.filter((record) => record.kind === 'calibration').map((record) => record.id)),
  };
  passivePending = true;
  return flushPassiveSync();
}

async function flushPassiveSync() {
  if (shellDisposed || !passivePending || passiveRunning || sessionReads || sessionBusy()) return;
  passivePending = false;
  passiveRunning = true;
  try { await reloadDatasetState({ passive: true }); }
  catch (error) { showError(error); }
  finally { passiveRunning = false; schedulePassiveSync(); }
}

function schedulePassiveSync() {
  if (passivePending && !shellDisposed) Promise.resolve().then(flushPassiveSync);
}

function sameDatasetIdentity(first, second) {
  return !!first && !!second && typeof first.session_id === 'string' && !!first.session_id
    && Number.isInteger(first.generation) && first.generation >= 0
    && first.session_id === second.session_id && first.generation === second.generation
    && typeof first.source_path === 'string' && first.source_path === second.source_path;
}

function expectedDataset(dataset) {
  if (!sameDatasetIdentity(dataset, dataset)) return null;
  return { expected_session_id: dataset.session_id, expected_generation: dataset.generation,
    expected_source_path: dataset.source_path, expected_peak_revision: store.annotation?.edit_state?.revision ?? null };
}

function annotationIdentity(annotation) {
  if (!annotation) return null;
  // Mutation responses include a one-off operation record; it is not a new
  // scientific revision when the next read returns the same edited peak list.
  const { operation, ...published } = annotation;
  return JSON.stringify(published);
}

function sessionReadFailed() {
  store.set({ sessionSynchronized: false });
  document.getElementById('connection-notice').hidden = false;
}

function dismissSupersededCompletions(dataset) {
  const calibration = localCalibrationRefresh;
  const keepCalibration = dataset && calibration?.dataset
    && dataset.session_id === calibration.dataset.session_id
    && dataset.source_path === calibration.dataset.source_path;
  const status = document.getElementById('status-message').textContent;
  for (const record of shellActivities) {
    // Failures remain actionable; running work must retain its controls. Only
    // result-ready/cancelled history from the replaced analysis is obsolete.
    if (record.finishedAt !== null && record.status !== 'failed'
        && !(keepCalibration && calibration.activityIds.has(record.id))) record.dismiss?.();
  }
  // Activity dismissal publishes a footer update; preserve the read/job's own
  // explanation (or let setStatus retain any current running activity).
  setStatus(status);
}

function validateSession(payload) {
  const { session_id, generation, dataset, spectrum, annotation } = payload || {};
  const valid = typeof session_id === 'string' && !!session_id && Number.isInteger(generation) && generation >= 0
    && (dataset === null ? spectrum === null && annotation === null
      : sameDatasetIdentity(dataset, { ...dataset, session_id, generation })
        && (spectrum === null || typeof spectrum === 'object')
        && (annotation === null || typeof annotation === 'object')
        && (annotation?.generation === undefined || annotation.generation === generation));
  if (!valid) throw new Error(i18n.t('connection.snapshot.invalid'));
  return payload;
}

async function openPath(path) {
  // Invalidate reads immediately; coalesce opens while an earlier POST is
  // returning its id so the latest intended file is always submitted last.
  datasetRequests.renew();
  localCalibrationRefresh = null;
  store.set({ loadingDataset: true, datasetRevision: store.datasetRevision + 1 });
  const cancelling = jobs.cancel().catch(() => {});
  return opens.run(async (current) => {
    stateOperations++;
    try {
      await cancelling;
      // Cancellation during POST returns only after the id is known. run's
      // finally releases the reservation; no new server open overtakes it.
      while (jobs.active && current()) await new Promise((resolve) => setTimeout(resolve, 25));
      if (!current()) return;
      setStatus(`${i18n.t('status.loading')} ${path}`);
      const job = await runJob('open', () => api.open(path), { deferSuccess: true });
      if (!current()) return;
      store.set({ loadingDataset: false });
      if (job?.result && !job.result.stale) store.pushRecent(path);
      await reloadDatasetState({ opened: job?.result || null, current });
    } catch (error) {
      if (current()) showError(error);
    } finally {
      if (current()) store.set({ loadingDataset: false });
      stateOperations--; schedulePassiveSync();
    }
  });
}

async function reloadDatasetState({ opened = null, current = () => true, passive = false } = {}) {
  const ticket = datasetRequests.renew();
  const annotationAtRequest = store.annotation;
  sessionReads++;
  try {
    const payload = await api.session({ signal: ticket.signal });
    if (!ticket.current() || !current() || shellDisposed) return false;
    // Peak edits publish directly without a dataset revision or job activity.
    // A read started before that publication must not roll back the saved edit,
    // even when its request completes after the editor has become idle again.
    if (store.annotation !== annotationAtRequest || (passive && sessionBusy())) {
      passivePending = true; return false;
    }
    const { session_id, generation, dataset, spectrum, annotation } = validateSession(payload);
    const sameSession = store.sessionId === session_id && store.sessionGeneration === generation
      && (dataset === null ? store.dataset === null : sameDatasetIdentity(store.dataset, dataset));
    const unchanged = sameSession && annotationIdentity(store.annotation) === annotationIdentity(annotation);
    const sessionState = { sessionId: session_id, sessionGeneration: generation, sessionSynchronized: true };
    if (unchanged) store.set(sessionState);
    else store.set({ ...sessionState, dataset, spectrum, annotation });
    if ((passive && !sameSession) || (opened && !sameDatasetIdentity(opened, dataset))) {
      dismissSupersededCompletions(dataset);
    }
    localCalibrationRefresh = null;
    document.getElementById('connection-notice').hidden = true;
    document.body.classList.remove('server-stopped');
    // Only this page's explicit successful Open authorizes analysis; opening a
    // page, reconnecting or restoring browser history is always read-only.
    if (opened && sameDatasetIdentity(opened, dataset)) {
      setStatus(i18n.t('job.done')); toast(i18n.t('job.done'), { kind: 'ok' });
      if (supportsRawAnalysis(dataset) && spectrum !== null && annotation === null) autoAnnotate(dataset);
    } else if (opened) {
      setStatus(i18n.t('connection.open.changed'));
      toast(i18n.t('connection.open.changed'), { kind: 'warn', timeout: 8000 });
    }
    return true;
  } catch (error) {
    if (!ticket.current() || !current() || shellDisposed) return false;
    if (store.annotation !== annotationAtRequest) { passivePending = true; return false; }
    sessionReadFailed();
    showError(error);
    return false;
  } finally { sessionReads--; schedulePassiveSync(); }
}

async function autoAnnotate(dataset) {
  if (!supportsRawAnalysis(store.dataset) || store.loadingDataset || !sameDatasetIdentity(dataset, store.dataset)) return;
  const ticket = datasetRequests.capture();
  stateOperations++;
  try {
    const job = await runJob('annotate', () => api.annotate(expectedDataset(dataset)), { doneMessage: i18n.t('job.done') });
    if (!ticket.current()) return;
    const explanation = !job ? document.getElementById('status-message').textContent : null;
    const synchronized = await reloadDatasetState();
    if (synchronized && explanation) setStatus(explanation);
  } catch (error) { if (ticket.current()) showError(error); }
  finally { stateOperations--; schedulePassiveSync(); }
}

async function buildReport() {
  if (!store.dataset || store.loadingDataset || store.dataset.analysis_supported === false) {
    setStatus(i18n.t('err.no.dataset'));
    return;
  }
  if (!supportsRawAnalysis(store.dataset)) {
    setStatus(i18n.t('notice.raw.only'));
    return;
  }
  const expected = expectedDataset(store.dataset);
  if (!store.sessionSynchronized || !expected) {
    sessionReadFailed(); setStatus(i18n.t('connection.snapshot.retry')); return;
  }
  const ticket = datasetRequests.capture();
  stateOperations++;
  try {
    const job = await runJob('report', () => api.report(expected), { doneMessage: i18n.t('report.done') });
    if (!ticket.current()) return;
    if (!job?.result) {
      const explanation = document.getElementById('status-message').textContent;
      if (await reloadDatasetState()) setStatus(explanation);
      return;
    }
    store.set({ report: job.result });
    updateReportLink();
  } catch (error) { if (ticket.current()) showError(error); }
  finally { stateOperations--; schedulePassiveSync(); }
}

function updateReportLink() {
  const link = document.getElementById('report-ready');
  // Only links to this local service's report assets are valid shell actions.
  const url = store.report?.report_url;
  const valid = typeof url === 'string' && /^\/reports\/[^\\?#]+\/report\.html$/.test(url)
    && !url.split('/').some((part) => part === '.' || part === '..');
  link.hidden = !valid || store.loadingDataset;
  link.href = valid ? url : '';
  link.textContent = i18n.t('report.open');
  link.title = i18n.t('report.ready.note');
}

/* ---------- boot ---------- */

function supportsRawAnalysis(dataset) {
  return !!dataset && dataset.analysis_supported !== false
    && dataset.raw_analysis_supported !== false
    && /\.raw$/i.test(dataset.source_path || '');
}

function bindShell() {
  document.getElementById('btn-reconnect').addEventListener('click', async () => {
    const button = document.getElementById('btn-reconnect');
    if (button.disabled || sessionBusy()) return;
    button.disabled = true;
    button.textContent = i18n.t('connection.retrying');
    try {
      // Reconnect only reads the current server state. It never reruns analysis.
      const synchronized = await reloadDatasetState({ passive: true });
      if (synchronized) {
        document.getElementById('connection-notice').hidden = true;
        document.body.classList.remove('server-stopped');
        setStatus(i18n.t('connection.restored'));
      }
    } catch (error) { showError(error); }
    finally { button.disabled = false; button.textContent = i18n.t('connection.retry'); }
  });
  jobFeedback = mountJobFeedback(document.getElementById('job-feedback'));
  const updateActivityStatus = () => {
    const active = shellActivities.filter((record) => record.finishedAt === null);
    setBusySpinner(active.length > 0);
    if (active.length) {
      const owner = active.find((record) => record.id === store.activeJob?.activity?.id);
      // Refresh the report's retained stage when changing language, even if the
      // backend has not emitted another event during an expensive operation.
      if (owner?.kind === 'report' && owner.status === 'running' && owner.message) showProgress(owner);
      else setStatus(activityLabel(active.at(-1)));
    }
    else if (!store.activeJob) setStatus(i18n.t('status.ready'));
  };
  const offActivity = subscribeJobActivity((snapshot) => {
    shellActivities = snapshot; updateActivityStatus(); schedulePassiveSync();
  });
  window.addEventListener('pagehide', (event) => {
    if (event?.persisted) return; // A restored browser history page still owns its live UI.
    shellDisposed = true; passivePending = false; datasetRequests.dispose();
    jobFeedback.dispose(); offActivity();
    tableOverflow?.dispose();
  });
  window.addEventListener('pageshow', (event) => { if (event.persisted) return queuePassiveSync(); });
  window.addEventListener('focus', queuePassiveSync);
  store.on('activeJob', schedulePassiveSync);
  store.on('loadingDataset', schedulePassiveSync);
  document.getElementById('chip-cal').addEventListener('click', () => switchView('qc'));
  document.getElementById('quality-notice').addEventListener('click', () => switchView('qc'));
  document.getElementById('chip-cal').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); switchView('qc'); }
  });
  document.getElementById('btn-open').addEventListener('click', () => {
    showOpenDialog({ onOpen: openPath });
  });
  document.getElementById('btn-open-empty').addEventListener('click', () => {
    showOpenDialog({ onOpen: openPath });
  });
  document.getElementById('btn-report').addEventListener('click', () => {
    buildReport();
  });
  document.getElementById('btn-cancel-job').addEventListener('click', async () => {
    const cancelled = jobs.active;
    const revision = store.datasetRevision;
    if (!cancelled) return;
    try {
      await jobs.cancel();
      // Explicit Cancel gets feedback. A concurrent Open owns its own loading
      // message and must not be overwritten by the prior cancellation reply.
      if (revision === store.datasetRevision
          && (!jobs.active || jobs.active === cancelled)) {
        setStatus(i18n.t('job.cancelled'));
      }
    } catch (error) { showError(error); }
  });
  document.getElementById('btn-stop').addEventListener('click', async () => {
    if (!window.confirm(i18n.t('stop.confirm'))) return;
    try { await api.shutdown(); } catch { /* server may drop mid-request */ }
    setStatus(i18n.t('stop.done'));
    document.body.classList.add('server-stopped');
  });
  document.getElementById('btn-lang').addEventListener('click', () => {
    i18n.setLang(i18n.lang() === 'zh' ? 'en' : 'zh');
    window.dispatchEvent(new Event('tss:langchange'));
  });
  window.addEventListener('tss:langchange', () => {
    i18n.applyToDocument();
    jobFeedback.refresh(); updateReportLink(); updateCalChip();
    updateActivityStatus();
    renderTabs();
    if (!store.dataset) {
      viewHost().innerHTML = '';
      viewHost().appendChild(buildIntro());
    } else {
      mountView();
    }
  });

  // drag & drop open
  window.addEventListener('dragover', (ev) => {
    ev.preventDefault();
    document.body.classList.add('dragging');
  });
  window.addEventListener('dragleave', () => document.body.classList.remove('dragging'));
  window.addEventListener('drop', (ev) => {
    ev.preventDefault();
    document.body.classList.remove('dragging');
    const file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
    if (file && file.path) openPath(file.path);
    else if (file) {
      toast(i18n.t('open.drop.browser'), { kind: 'info', timeout: 8000 });
      showOpenDialog({ onOpen: openPath });
    }
  });

  store.on('view', () => { renderTabs(); mountView(); });
  store.on('dataset', updateCalChip);
  store.on('loadingDataset', updateCalChip);
  store.on('dataset', updateFileTitle);
  store.on('spectrum', updateTotalCounts);
  store.on('annotation', updateTotalCounts);
  const updateScienceButtons = () => {
    const reportButton = document.getElementById('btn-report');
    reportButton.disabled = !supportsRawAnalysis(store.dataset) || !store.sessionSynchronized
      || store.loadingDataset || !!store.activeJob;
    reportButton.title = store.dataset && !supportsRawAnalysis(store.dataset)
      ? i18n.t('notice.raw.only') : i18n.t('action.report');
  };
  store.on('change', updateScienceButtons);
  store.on('report', updateReportLink);
  store.on('loadingDataset', updateReportLink);
  window.addEventListener('tss:langchange', updateScienceButtons);
  updateScienceButtons();
  window.addEventListener('tss:calibrationchange', () => {
    queuePassiveSync({ localCalibration: true });
  });
  store.on('annotation', updateCalChip);
  store.on('toast', ({ message, kind }) => toast(message, { kind: kind || 'info' }));
  // Leaving the boot empty-state automatically once data lands.
  store.on('dataset', (ds) => {
    if (!ds || document.getElementById('boot-empty')) mountView();
  });
}

async function boot() {
  i18n.applyToDocument();
  bindShell();
  renderTabs();
  mountView();
  tableOverflow = mountTableOverflow(document.body, { translate: i18n.t });
  window.addEventListener('tss:langchange', tableOverflow.refresh);
  setStatus(i18n.t('status.ready'));
  await reloadDatasetState();
}

const STEP_ICONS = {
  1: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 7V5a2 2 0 012-2h2M17 3h2a2 2 0 012 2v2M21 17v2a2 2 0 01-2 2h-2M7 21H5a2 2 0 01-2-2v-2"/><path d="M12 15V4m0 0l-3 3m3-3l3 3"/></svg>',
  2: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 20V10M8 20V4M13 20v-9M18 20V7"/></svg>',
  3: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 6h16M4 12h16M4 18h10"/><circle cx="19" cy="18" r="2.4"/></svg>',
  4: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 20V3M3 20h18"/><path d="M6 16c2-8 5 4 8-4s4 6 6-3"/></svg>',
  5: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M14 3H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2V9z"/><path d="M14 3v6h6M9 15h6M9 11h3"/></svg>',
};

function buildIntro() {
  const el = document.createElement('div');
  el.className = 'empty-state intro';
  el.id = 'boot-empty';
  const steps = [1, 2, 3, 4, 5].map((n) => `
    <div class="intro-step">
      <span class="step-no">${n}</span>
      ${STEP_ICONS[n]}
      <b data-i18n="intro.step${n}.t">${i18n.t(`intro.step${n}.t`)}</b>
      <span data-i18n="intro.step${n}.d">${i18n.t(`intro.step${n}.d`)}</span>
    </div>`).join('');
  const recents = (store.recent || []).slice(0, 6).map((path) => `
    <button type="button" class="fs-row" data-open="${escapeHtml(path)}">
      <span class="fs-icon">🕘</span>
      <span class="fs-name">${escapeHtml(path)}</span>
    </button>`).join('');
  el.innerHTML = `
    <div class="intro-hero">
      <div class="empty-art">
        <svg viewBox="0 0 96 96" aria-hidden="true">
          <rect x="12" y="18" width="72" height="52" rx="5" fill="none" stroke="currentColor" stroke-width="2"/>
          <path d="M18 60l12-18 9 12 8-24 9 30 7-14 15 14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
          <circle cx="20" cy="26" r="2.4" fill="currentColor"/>
          <circle cx="30" cy="26" r="2.4" fill="none" stroke="currentColor" stroke-width="1.2"/>
          <circle cx="40" cy="26" r="2.4" fill="none" stroke="currentColor" stroke-width="1.2"/>
        </svg>
      </div>
      <h1>TOF-SIMS Studio</h1>
      <p data-i18n="intro.tagline">${i18n.t('intro.tagline')}</p>
      <button class="tb-btn tb-primary" id="btn-open-intro" data-i18n="action.open">${i18n.t('action.open')}</button>
      <button class="tb-btn ctl-spectral-tools" data-i18n="spectrum.tools">${i18n.t('spectrum.tools')}</button>
    </div>
    <div class="intro-steps-title" data-i18n="intro.steps.title">${i18n.t('intro.steps.title')}</div>
    <div class="intro-steps">${steps}</div>
    ${recents ? `
    <div class="intro-recent">
      <div class="intro-steps-title" data-i18n="intro.recent.title">${i18n.t('intro.recent.title')}</div>
      <div class="fs-list">${recents}</div>
    </div>` : ''}`;
  el.querySelector('#btn-open-intro').addEventListener('click', () => {
    showOpenDialog({ onOpen: openPath });
  });
  el.querySelector('.ctl-spectral-tools').addEventListener('click', () => showSpectralToolsDialog());
  el.querySelectorAll('.fs-row[data-open]').forEach((row) => {
    row.addEventListener('click', () => openPath(row.dataset.open));
  });
  return el;
}

boot().catch(showError);
