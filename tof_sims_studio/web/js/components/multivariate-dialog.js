/* Dense-data multivariate jobs: preserve inputs, cancel late ids, reject stale results. */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, beginJobActivity } from '../async-state.js';

export function showMultivariateDialog({ onResult = () => {} } = {}) {
  if (!store.dataset || store.loadingDataset || store.dataset.analysis_supported === false) return;
  const root = document.getElementById('modal-root');
  const previousFocus = document.activeElement;
  const initialRevision = store.datasetRevision;
  const scope = new RequestScope(() => store.datasetRevision);
  const overlay = document.createElement('div');
  let context = null, busy = false, disposed = false, attempt = null;
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `<section class="modal multivariate-modal" role="dialog" aria-modal="true" aria-labelledby="mv-title">
    <div class="modal-head"><span id="mv-title">${t('mv.title')}</span>
      <button class="tb-btn tb-ghost tb-small mv-close">${t('action.close')}</button></div>
    <div class="modal-body">
      <p class="mv-note">${t('mv.note')}</p><p class="mv-source"></p>
      <div class="mv-form">
        <label>${t('mv.algorithm')}<select class="ctl mv-algorithm">
          ${['pca', 'kmeans', 'mcr'].map((key) => `<option value="${key}">${t(`mv.algorithm.${key}`)}</option>`).join('')}
        </select></label>
        <label>${t('mv.count')}<input class="ctl mv-count" type="number" min="1" max="10" step="1" value="3"></label>
        <label>${t('mv.cycle')}<input class="ctl mv-cycle" type="number" min="0" step="1" value="0"></label>
      </div><p class="mv-note">${t('mv.cancel.note')}</p>
      <p class="mv-status" role="status" aria-live="polite"></p>
    </div><div class="modal-foot">
      <button class="tb-btn mv-retry" hidden>${t('mv.retry')}</button>
      <button class="tb-btn mv-cancel" hidden>${t('action.cancel')}</button>
      <button class="tb-btn tb-primary mv-run" disabled>${t('mv.run')}</button>
    </div></section>`;
  root.replaceChildren(overlay);
  const query = (selector) => overlay.querySelector(selector);
  const status = (message) => { if (!disposed) query('.mv-status').textContent = message; };
  function update() {
    for (const selector of ['.mv-algorithm', '.mv-count', '.mv-cycle']) query(selector).disabled = busy || !context?.supported;
    query('.mv-run').disabled = busy || !context?.supported || !(context.max_count?.[query('.mv-algorithm').value] > 0);
    query('.mv-cancel').hidden = !attempt;
    query('.mv-retry').hidden = busy || context !== null;
  }
  function syncLimits() {
    if (!context) return;
    const max = context.max_count?.[query('.mv-algorithm').value] || 0;
    query('.mv-count').max = max;
    query('.mv-count').value = String(Math.min(max, Math.max(1, Number(query('.mv-count').value) || 1)));
    query('.mv-cycle').max = Math.max(0, context.n_cycles - 1);
    update();
    query('.mv-run').disabled ||= max < 1;
  }
  async function loadContext() {
    if (busy || disposed) return;
    const ticket = scope.renew();
    busy = true; update(); status(t('status.working'));
    try {
      const response = await api.multivariateContext({ signal: ticket.signal });
      if (!ticket.current()) return;
      context = response;
      query('.mv-source').textContent = response.source || '';
      syncLimits();
      status(response.supported ? '' : t(`mv.unsupported.${response.reason || 'unsupported_input'}`));
    } catch (error) { if (ticket.current()) status(error.message || t('job.failed')); }
    finally { if (ticket.current()) { busy = false; syncLimits(); update(); } }
  }
  async function cancelAttempt() {
    const active = attempt;
    if (!active) return;
    active.cancelled = true;
    status(t('job.cancelled'));
    // Do not abort submission: its eventual id must still be cancelled.
    if (active.id) {
      try { await api.cancelJob(active.id); }
      catch (error) { status(error.message); }
      finally { scope.renew(); }
    }
  }
  async function run() {
    if (busy || !context?.supported || disposed) return;
    const count = Number(query('.mv-count').value), cycle = Number(query('.mv-cycle').value);
    const algorithm = query('.mv-algorithm').value;
    if (!Number.isInteger(count) || count < 1 || count > context.max_count[algorithm]
      || !Number.isInteger(cycle) || cycle < 0 || cycle >= context.n_cycles) {
      status(t('mv.invalid')); return;
    }
    const ticket = scope.renew();
    const active = { id: null, cancelled: false };
    const activity = beginJobActivity('multivariate');
    const abandon = () => activity.close();
    ticket.signal.addEventListener('abort', abandon, { once: true });
    attempt = active; busy = true; update(); status(t('status.working'));
    try {
      const { job_id: id } = await api.multivariate({ generation: context.generation, algorithm, count, cycle });
      active.id = id;
      activity.update({ status: 'queued' });
      if (active.cancelled || !ticket.current()) { await api.cancelJob(id).catch(() => {}); return; }
      const job = await api.watchJob(id, { signal: ticket.signal, onProgress: (p) => {
        if (ticket.current()) { activity.update(p); status(`${t('status.working')} ${Math.round((p.progress || 0) * 100)}%`); }
      } });
      if (!ticket.current() || active.cancelled) return;
      if (job.status !== 'succeeded') throw new Error(job.error || t('job.cancelled'));
      const result = await api.multivariateResult({ signal: ticket.signal });
      if (!ticket.current() || active.cancelled) return;
      if (result.generation !== context.generation || result.result_id !== job.result?.result_id) {
        throw new Error(t('mv.stale'));
      }
      activity.finish('succeeded');
      ticket.signal.removeEventListener('abort', abandon);
      attempt = null;
      onResult(result);
      close();
    } catch (error) {
      if (ticket.current() && !active.cancelled) {
        activity.finish('failed', error);
        status(error.message || t('job.failed'));
        if (active.id) await api.cancelJob(active.id).catch(() => {});
      }
    } finally {
      ticket.signal.removeEventListener('abort', abandon);
      if (active.cancelled) activity.close();
      if (attempt === active) attempt = null;
      if (!disposed) { busy = false; update(); }
    }
  }
  const offDataset = store.on('dataset', () => { if (store.datasetRevision !== initialRevision) close(); });
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  function close() {
    if (disposed) return;
    disposed = true;
    const ownedFocus = overlay.isConnected;
    scope.dispose(); offDataset(); observer.disconnect();
    document.removeEventListener('keydown', onKey);
    if (attempt) {
      attempt.cancelled = true;
      if (attempt.id) api.cancelJob(attempt.id).catch(() => {});
    }
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function onKey(event) {
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key !== 'Tab') return;
    const items = [...overlay.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled)')].filter((el) => el.offsetParent !== null);
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }
  document.addEventListener('keydown', onKey);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  query('.mv-close').addEventListener('click', close);
  query('.mv-run').addEventListener('click', run);
  query('.mv-cancel').addEventListener('click', cancelAttempt);
  query('.mv-retry').addEventListener('click', loadContext);
  query('.mv-algorithm').addEventListener('change', syncLimits);
  query('.mv-close').focus();
  loadContext();
  return { close };
}
