/* In-layout task feedback: a percentage describes work, never terminal state. */
import { subscribeJobActivity } from '../async-state.js';
import { t } from '../i18n.js';

const terminal = new Set(['succeeded', 'failed', 'cancelled']);
const kinds = new Set(['open', 'annotate', 'report', 'depth', 'depth_batch', 'volume', 'image', 'calibration', 'multivariate', 'comparison']);
const reportStages = new Set(['report.qc', 'report.preparing', 'report.source_hash', 'report.spectrum',
  'report.annotation', 'report.ion_images', 'report.figures', 'report.volumes', 'report.pca', 'report.kmeans',
  'report.metadata', 'report.reference', 'report.provenance', 'report.pdf', 'report.pptx', 'report.html', 'report.publishing']);
const legacyReportStages = new Map([
  ['Running auto analysis...', 'report.analysis'], ['Packaging report...', 'report.packaging'],
]);

export function activityLabel(record, translate = t) {
  const state = record.status === 'running' && record.progress === 1 ? 'finalizing' : record.status;
  return `${translate(`activity.kind.${kinds.has(record.kind) ? record.kind : 'analysis'}`)} · ${translate(`activity.${state}`)}`;
}

export function stageLabel(message, translate = t) {
  // Only the stable protocol and exact legacy messages are translated. Unknown
  // diagnostics retain their original text rather than being mistaken for a stage.
  if (reportStages.has(message)) return translate(message);
  if (legacyReportStages.has(message)) return translate(legacyReportStages.get(message));
  if (/^Reading/i.test(message)) return translate('activity.reading');
  if (/^Streaming/i.test(message)) return translate('activity.streaming');
  if (/^Done$/i.test(message)) return '';
  return message || '';
}

export function mountJobFeedback(host, { subscribe = subscribeJobActivity, translate = t,
  now = Date.now, schedule = setInterval, unschedule = clearInterval } = {}) {
  let records = [], timer = null, disposed = false;
  const rows = new Map();
  host.className = 'job-feedback';
  const updateElapsed = () => {
    for (const record of records) {
      const row = rows.get(record.id);
      if (!row) continue;
      const seconds = Math.max(0, Math.floor(((record.finishedAt ?? now()) - record.startedAt) / 1000));
      const percent = Number.isFinite(record.progress) && !terminal.has(record.status) ? `${Math.round(record.progress * 100)}% · ` : '';
      row.querySelector('.activity-time').textContent = `${percent}${translate('activity.elapsed')} ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    }
  };
  const render = () => {
    if (disposed) return;
    const active = records.filter((record) => !terminal.has(record.status));
    const visible = active.length ? active : records.slice(-1);
    host.hidden = visible.length === 0;
    for (const [id, row] of rows) {
      if (!visible.some((record) => record.id === id)) { row.remove(); rows.delete(id); }
    }
    for (const record of visible) {
      let row = rows.get(record.id);
      if (!row) {
        row = document.createElement('div');
        row.innerHTML = '<div class="activity-copy"><strong class="activity-title" role="status" aria-live="polite"></strong><span class="activity-detail"></span></div><span class="activity-time"></span><button class="tb-btn tb-small activity-action"></button><div class="activity-track" role="progressbar" aria-valuemin="0" aria-valuemax="100"><div class="activity-fill"></div></div>';
        host.appendChild(row); rows.set(record.id, row);
      }
      const done = terminal.has(record.status);
      row.className = `activity-row activity-${record.status}`;
      const title = row.querySelector('.activity-title');
      const label = activityLabel(record, translate);
      if (title.textContent !== label) title.textContent = label;
      const stage = stageLabel(record.message, translate) || translate('activity.wait.note');
      row.querySelector('.activity-detail').textContent = record.error || (record.status === 'failed'
        ? translate('job.failed') : done
          ? translate(record.status === 'cancelled' ? 'activity.cancel.note'
            : record.kind === 'volume' ? 'activity.volume.ready.note' : 'activity.result.note')
          : record.kind === 'report' ? `${stage} · ${translate('report.progress.note')}` : stage);
      const action = row.querySelector('.activity-action');
      action.hidden = !done && !record.cancel;
      action.disabled = record.status === 'cancelling';
      action.textContent = translate(done ? 'activity.dismiss' : 'action.cancel');
      action.onclick = () => { if (done) records.forEach((item) => item.dismiss?.()); else record.cancel?.(); };
      const track = row.querySelector('.activity-track');
      track.hidden = done;
      track.setAttribute('aria-label', label);
      const determinate = Number.isFinite(record.progress);
      if (determinate) track.setAttribute('aria-valuenow', String(Math.round(record.progress * 100)));
      else track.removeAttribute('aria-valuenow');
      track.className = `activity-track${determinate ? '' : ' indeterminate'}`;
      row.querySelector('.activity-fill').style.width = determinate ? `${record.progress * 100}%` : '30%';
      track.setAttribute('aria-valuetext', determinate ? `${Math.round(record.progress * 100)}% · ${label}` : label);
    }
    updateElapsed();
    if (active.length && timer === null) timer = schedule(updateElapsed, 1000);
    if (!active.length && timer !== null) { unschedule(timer); timer = null; }
  };
  const off = subscribe((snapshot) => { records = snapshot; render(); });
  return { refresh: render, dispose() {
    disposed = true; off(); if (timer !== null) unschedule(timer);
    timer = null; host.textContent = ''; host.hidden = true; rows.clear();
  } };
}
