/* Manual calibration: original-axis anchors, preview, explicit apply and restore. */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, withJobActivity } from '../async-state.js';

const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (value, digits = 4) => Number.isFinite(value) ? value.toFixed(digits) : '—';

export function showCalibrationDialog() {
  if (!store.dataset || store.dataset.analysis_supported === false) return;
  const root = document.getElementById('modal-root');
  const previousFocus = document.activeElement;
  const scope = new RequestScope(() => store.datasetRevision);
  const initialRevision = store.datasetRevision;
  const overlay = document.createElement('div');
  let context = null;
  let preview = null;
  let runningJob = null;
  let busy = false;
  let disposed = false;
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `
    <section class="modal calibration-modal" role="dialog" aria-modal="true" aria-labelledby="calibration-title">
      <div class="modal-head"><span id="calibration-title">${t('cal.title')}</span>
        <button class="tb-btn tb-ghost tb-small" data-cal-close>${t('action.close')}</button></div>
      <div class="modal-body">
        <p class="cal-source"></p><p class="cal-explanation">${t('cal.axis.note')}</p>
        <div class="cal-actions">
          <button class="tb-btn tb-small" data-cal-add>${t('cal.add')}</button>
          <label class="tb-btn tb-small cal-import-label">${t('cal.import')}
            <input type="file" accept=".json,application/json" data-cal-import aria-label="${t('cal.import')}"></label>
          <button class="tb-btn tb-small" data-cal-export disabled>${t('cal.export')}</button>
        </div>
        <div class="cal-table-scroll"><table class="cal-table">
          <thead><tr><th>${t('cal.label')}</th><th>${t('cal.observed')}</th><th>${t('cal.exact')}</th><th></th></tr></thead>
          <tbody class="cal-rows"></tbody></table></div>
        <div class="cal-status" role="status" aria-live="polite"></div>
        <div class="cal-preview" hidden></div>
      </div>
      <div class="cal-footer">
        <button class="tb-btn tb-small" data-cal-reset disabled>${t('cal.restore')}</button>
        <span class="cal-footer-spacer"></span>
        <button class="tb-btn" data-cal-preview>${t('cal.preview')}</button>
        <button class="tb-btn tb-primary" data-cal-apply disabled>${t('cal.apply')}</button>
      </div>
    </section>`;
  root.replaceChildren(overlay);
  const query = (selector) => overlay.querySelector(selector);
  const status = (message, error = false) => {
    if (disposed) return;
    query('.cal-status').textContent = message;
    query('.cal-status').classList.toggle('cal-error', error);
  };
  const updateButtons = () => {
    overlay.querySelectorAll('input, [data-cal-add], [data-cal-preview]').forEach((el) => { el.disabled = busy || !context; });
    query('[data-cal-apply]').disabled = busy || !preview;
    query('[data-cal-export]').disabled = busy || !preview;
    query('[data-cal-reset]').disabled = busy || !context?.can_restore;
    overlay.querySelectorAll('[data-cal-remove]').forEach((el) => { el.disabled = busy; });
  };
  const invalidate = () => {
    preview = null;
    query('.cal-preview').hidden = true;
    updateButtons();
  };
  function addRow(reference = {}) {
    const row = document.createElement('tr');
    row.innerHTML = `<td><input data-field="label" type="text" aria-label="${t('cal.label')}" value="${escapeHtml(reference.label || reference.formula || '')}"></td>
      <td><input data-field="observed_mass" type="number" min="0" step="any" aria-label="${t('cal.observed')}" value="${escapeHtml(reference.observed_mass ?? '')}"></td>
      <td><input data-field="exact_mass" type="number" min="0" step="any" aria-label="${t('cal.exact')}" value="${escapeHtml(reference.exact_mass ?? '')}"></td>
      <td><button class="tb-btn tb-ghost tb-small" data-cal-remove aria-label="${t('cal.remove')}">×</button></td>`;
    row.addEventListener('input', invalidate);
    row.querySelector('[data-cal-remove]').addEventListener('click', () => { row.remove(); invalidate(); });
    query('.cal-rows').appendChild(row);
  }
  function setRows(references) {
    query('.cal-rows').replaceChildren();
    (references.length ? references : [{}, {}]).forEach(addRow);
    invalidate();
  }
  function references() {
    return [...query('.cal-rows').children].map((row) => ({
      label: row.querySelector('[data-field="label"]').value.trim(),
      observed_mass: Number(row.querySelector('[data-field="observed_mass"]').value),
      exact_mass: Number(row.querySelector('[data-field="exact_mass"]').value),
    }));
  }
  function showPreview(value) {
    preview = value;
    const box = query('.cal-preview');
    box.hidden = false;
    box.innerHTML = `<div class="cal-metrics">
      <div><span>${t('cal.rms.before')}</span><strong>${fmt(value.rms_before_ppm, 2)} ppm</strong></div>
      <div><span>${t('cal.rms.after')}</span><strong>${fmt(value.rms_residual_ppm, 2)} ppm</strong></div>
      <div><span>${t('cal.correlation')}</span><strong>${fmt(value.correlation, 8)}</strong></div>
      </div><p class="cal-explanation">${t('cal.residual.note')}</p>
      <div class="cal-table-scroll"><table class="cal-table cal-residuals"><thead><tr>
        <th>${t('cal.label')}</th><th>${t('cal.calibrated')}</th><th>${t('cal.residual')}</th>
      </tr></thead><tbody>${(value.matched_locks || []).map((r) => `<tr><td>${escapeHtml(r.label || r.formula)}</td><td>${fmt(r.calibrated_mass, 6)}</td><td>${fmt(r.fit_residual_ppm, 3)}</td></tr>`).join('')}</tbody></table></div>
      ${(value.warnings || []).map((warning) => `<p class="cal-warning">${escapeHtml(t(`cal.warning.${warning.code || warning}`) === `cal.warning.${warning.code || warning}` ? (warning.message || warning) : t(`cal.warning.${warning.code || warning}`))}</p>`).join('')}`;
    updateButtons();
  }
  async function perform(action) {
    if (busy || disposed) return;
    const ticket = scope.capture();
    busy = true;
    updateButtons();
    status(t('status.working'));
    try { await action(ticket); }
    catch (error) {
      if (ticket.current()) {
        status(error.message || t('job.failed'), true);
        if (runningJob) { const jobId = runningJob; runningJob = null; await cancelAndReconcile(jobId); }
      }
    }
    finally { if (ticket.current()) { busy = false; updateButtons(); } }
  }
  const offDataset = store.on('dataset', () => { if (store.datasetRevision !== initialRevision) close(); });
  const removalObserver = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  removalObserver.observe(root, { childList: true });
  function refreshCurrentDataset() {
    if (store.datasetRevision === initialRevision) window.dispatchEvent(new Event('tss:calibrationchange'));
  }
  async function cancelAndReconcile(jobId) {
    await api.cancelJob(jobId).catch(() => {});
    // A fast job may have committed before Close arrived. Reconcile that
    // outcome even after the dialog's read requests have been disposed.
    try { await api.watchJob(jobId); } catch { /* Refresh whatever the server did publish. */ }
    refreshCurrentDataset();
  }
  function close() {
    if (disposed) return;
    disposed = true;
    const ownedFocus = overlay.isConnected;
    scope.dispose();
    offDataset();
    removalObserver.disconnect();
    document.removeEventListener('keydown', onKey);
    if (runningJob) { cancelAndReconcile(runningJob); runningJob = null; }
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function onKey(event) {
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key !== 'Tab') return;
    const items = [...overlay.querySelectorAll('button:not(:disabled),input:not(:disabled)')].filter((el) => el.offsetParent !== null);
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }
  document.addEventListener('keydown', onKey);
  overlay.addEventListener('click', (event) => { if (event.target === overlay || event.target.closest('[data-cal-close]')) close(); });
  query('[data-cal-add]').addEventListener('click', () => { addRow(); invalidate(); });
  query('[data-cal-preview]').addEventListener('click', () => perform(async (ticket) => {
    const result = await api.previewCalibration({ generation: context.generation, references: references() }, { signal: ticket.signal });
    if (!ticket.current()) return;
    showPreview(result);
    status(t('cal.preview.ready'));
  }));
  query('[data-cal-apply]').addEventListener('click', () => perform((ticket) => withJobActivity('calibration', ticket, async (activity) => {
    if (!preview) return;
    // Do not abort a mutation before obtaining its server job id.
    const response = await api.applyCalibration({ generation: context.generation, references: references() });
    if (!ticket.current()) { if (response.job_id) await cancelAndReconcile(response.job_id); return; }
    runningJob = response.job_id;
    activity.update({ status: 'queued' });
    const job = await api.watchJob(runningJob, { signal: ticket.signal, onProgress: (p) => {
      if (ticket.current()) { activity.update(p); status(`${t('status.working')} ${Math.round((p.progress || 0) * 100)}%`); }
    } });
    runningJob = null;
    if (!ticket.current()) return;
    if (job.status !== 'succeeded' || job.result?.stale) throw new Error(job.error || t('job.cancelled'));
    close();
    window.dispatchEvent(new Event('tss:calibrationchange'));
  })));
  query('[data-cal-reset]').addEventListener('click', () => perform(async (ticket) => {
    await api.resetCalibration({ generation: context.generation });
    if (!ticket.current()) { refreshCurrentDataset(); return; }
    close();
    window.dispatchEvent(new Event('tss:calibrationchange'));
  }));
  query('[data-cal-export]').addEventListener('click', () => {
    if (!preview?.calibration_list) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(preview.calibration_list, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url; link.download = 'calibration-references.json'; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  query('[data-cal-import]').addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    perform(async (ticket) => {
      const contents = await file.text();
      if (!ticket.current()) return;
      const result = await api.importCalibration({ generation: context.generation, calibration_list: JSON.parse(contents) }, { signal: ticket.signal });
      if (!ticket.current()) return;
      setRows(result.references);
      status(t('cal.import.ready'));
    });
    event.target.value = '';
  });
  query('[data-cal-close]').focus();
  perform(async (ticket) => {
    const result = await api.calibration({ signal: ticket.signal });
    if (!ticket.current()) return;
    context = result;
    query('.cal-source').textContent = `${t('dataset.file')}: ${result.source}`;
    setRows(result.references || []);
    status(t('cal.ready'));
  });
}
