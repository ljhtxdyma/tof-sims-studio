/* A second opinion on the selected, current deterministic candidate lists.
 * Advice is rendered separately and never edits annotations or computes masses.
 */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, scopedJob } from '../async-state.js';

const peakId = (peak) => peak?.peak_id ?? peak?.mass;
const fmt = (value, digits = 4) => Number.isFinite(value) ? value.toFixed(digits) : '—';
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

/** onEditPeak opens the normal editor without adopting the model's preference. */
export function showCandidateReviewDialog({ onEditPeak } = {}) {
  const root = document.getElementById('modal-root');
  if (!root || !store.dataset || store.loadingDataset || store.dataset.analysis_supported === false) return () => {};
  const currentPeaks = store.annotation?.peaks || [];
  const selectedIds = new Set((store.selectedPeaks || []).map(peakId));
  const peaks = currentPeaks.filter((peak) => selectedIds.has(peakId(peak)) && Number.isFinite(peak.mass))
    .map((peak) => ({ ...peak, candidates: (peak.candidates || []).map((candidate) => [...candidate]) }));
  const dataset = store.dataset;
  const generation = dataset.generation;
  const revision = store.datasetRevision;
  const originalAnnotation = store.annotation;
  const originalView = store.view;
  const selectionIdentity = () => JSON.stringify([
    peakId(store.selectedPeak), (store.selectedPeaks || []).map(peakId),
  ]);
  const selection = selectionIdentity();
  const previousFocus = document.activeElement;
  const overlay = node('div', 'modal-overlay');
  const modal = node('section', 'modal candidate-review-modal');
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'candidate-review-title');
  overlay.appendChild(modal);
  const head = modal.appendChild(node('div', 'modal-head'));
  const title = head.appendChild(node('span', '', t('llm.review.title')));
  title.id = 'candidate-review-title';
  const closeButton = head.appendChild(button('tb-ghost candidate-review-close', 'action.close'));
  const body = modal.appendChild(node('div', 'modal-body'));
  body.appendChild(node('p', 'candidate-review-source',
    `${dataset.name || ''} · ${dataset.polarity || '—'} · ${t('llm.review.source')}: ${generation ?? revision} · ${t('peaks.selected')}: ${peaks.length}`));
  body.appendChild(node('p', 'candidate-review-note', t('llm.review.note')));
  const providerRow = body.appendChild(node('div', 'candidate-review-controls'));
  const provider = providerRow.appendChild(node('span', 'candidate-review-provider'));
  const providerButton = providerRow.appendChild(button('candidate-review-refresh', 'llm.review.refresh'));
  const label = body.appendChild(node('label', '', t('llm.review.context')));
  label.setAttribute('for', 'candidate-review-description');
  const description = body.appendChild(node('textarea', 'candidate-review-desc'));
  description.id = 'candidate-review-description';
  description.rows = 3;
  const evidence = body.appendChild(node('section', 'candidate-review-evidence'));
  evidence.appendChild(node('h3', '', t('llm.review.evidence')));
  if (!peaks.length) evidence.appendChild(node('p', '', t('llm.review.select')));
  for (const peak of peaks) renderEvidence(evidence, peak);
  const controls = body.appendChild(node('div', 'candidate-review-controls'));
  const submit = controls.appendChild(button('tb-primary candidate-review-submit', 'llm.review.submit'));
  const cancel = controls.appendChild(button('candidate-review-cancel', 'action.cancel'));
  cancel.hidden = true;
  const progress = controls.appendChild(node('progress', 'candidate-review-progress'));
  progress.max = 1;
  progress.value = 0;
  progress.hidden = true;
  progress.setAttribute('aria-label', t('llm.review.running'));
  const status = body.appendChild(node('div', 'candidate-review-status'));
  status.setAttribute('role', 'status');
  status.setAttribute('aria-live', 'polite');
  const results = body.appendChild(node('section', 'candidate-review-results'));
  results.hidden = true;
  root.replaceChildren(overlay);

  let disposed = false, busy = false, checking = false, online = false, attempted = false;
  const identity = () => !disposed && overlay.isConnected && store.datasetRevision === revision
    && store.dataset === dataset && store.dataset.generation === generation
    && store.annotation === originalAnnotation && store.view === originalView
    && !store.loadingDataset && selectionIdentity() === selection;
  const reviewScope = new RequestScope(identity);
  const providerScope = new RequestScope(identity);
  const subscriptions = [];
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  for (const topic of ['datasetRevision', 'dataset', 'annotation', 'selectedPeak', 'selectedPeaks', 'loadingDataset', 'view']) {
    subscriptions.push(store.on(topic, () => { if (!identity()) close(); }));
  }
  subscriptions.push(store.on('langchange', close));

  function close() {
    if (disposed) return;
    disposed = true;
    const ownedFocus = overlay.isConnected;
    reviewScope.dispose();
    providerScope.dispose();
    subscriptions.forEach((unsubscribe) => unsubscribe());
    observer.disconnect();
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function updateControls() {
    submit.disabled = busy || checking || !online || !peaks.length;
    submit.textContent = t(attempted ? 'llm.review.retry' : 'llm.review.submit');
    providerButton.disabled = busy || checking;
    description.disabled = busy;
    cancel.hidden = !busy;
    progress.hidden = !busy;
  }
  function showStatus(message, error = false) {
    status.textContent = message;
    status.className = `candidate-review-status${error ? ' candidate-review-error' : ''}`;
  }
  async function checkProvider() {
    if (!identity() || busy || checking) return;
    const ticket = providerScope.renew();
    checking = true;
    online = false;
    provider.textContent = t('llm.review.checking');
    updateControls();
    try {
      const value = await api.llmStatus({ signal: ticket.signal });
      if (!ticket.current()) return;
      online = !!(value?.server_running && typeof value.model === 'string' && value.model);
      provider.textContent = online ? `${t('llm.review.provider')}: ${value.model}` : t('llm.offline');
    } catch (error) {
      if (!ticket.current()) return;
      provider.textContent = `${t('llm.offline')} ${error.message || ''}`;
    } finally {
      if (ticket.current()) { checking = false; updateControls(); }
    }
  }
  async function review() {
    if (!identity() || busy || checking || !online || !peaks.length) return;
    const ticket = reviewScope.renew();
    busy = true;
    attempted = true;
    results.replaceChildren();
    results.hidden = true;
    progress.value = 0;
    showStatus(t('llm.review.running'));
    updateControls();
    const rows = peaks.map((peak) => ({
      peak_id: peak.peak_id, mass: peak.mass, snr: peak.snr,
      candidates: peak.candidates.map((candidate) => [...candidate]),
    }));
    try {
      const job = await scopedJob(api, () => api.llmReview(description.value.trim(), rows, generation), ticket,
        (value) => {
          progress.value = Number.isFinite(value.progress) ? Math.min(1, Math.max(0, value.progress)) : 0;
          showStatus(`${t('llm.review.running')} ${Math.round(progress.value * 100)}%`);
        });
      if (!ticket.current() || !job) return;
      if (job.status === 'cancelled' || job.result?.stale) { showStatus(t('llm.review.cancelled')); return; }
      if (job.status !== 'succeeded') throw new Error(job.error || t('job.failed'));
      const reviews = Array.isArray(job.result?.reviews) ? job.result.reviews : [];
      if (!reviews.length) throw new Error(t('llm.no.reviews'));
      renderResults(job.result, ticket);
      showStatus('');
    } catch (error) {
      if (!ticket.current()) return;
      const message = error.message === 'No candidate reviews were returned. Please retry.'
        ? t('llm.no.reviews') : error.message || t('job.failed');
      showStatus(message, true);
    } finally {
      if (ticket.current()) { busy = false; updateControls(); }
    }
  }
  function renderResults(result, ticket) {
    results.replaceChildren();
    results.hidden = false;
    results.appendChild(node('h3', '', t('llm.review.results')));
    results.appendChild(node('p', 'candidate-review-provider', `${t('llm.review.model')}: ${result.model || '—'} · llm-advised`));
    for (const peak of peaks) {
      const card = results.appendChild(node('article', 'candidate-review-peak'));
      card.appendChild(node('h4', 'candidate-review-peak-head', `${fmt(peak.mass)} m/z · ${peak.ion_label || peak.formula || '—'}`));
      card.appendChild(node('span', 'chip chip-warn', t('llm.review.unverified')));
      // Legacy replies have only mass identity. Never assign a duplicate-mass
      // opinion to a particular edited peak without explicit server identity.
      const matching = result.reviews.filter((row) => row && row.mass === peak.mass
        && (row.peak_id == null || row.peak_id === peak.peak_id));
      const ambiguous = peaks.filter((other) => other.mass === peak.mass).length > 1
        && !matching.some((row) => row.peak_id != null && row.peak_id === peak.peak_id);
      const review = !ambiguous && matching.length === 1 ? matching[0] : null;
      if (!review) {
        card.appendChild(node('p', 'candidate-review-reason', t(ambiguous ? 'llm.review.duplicate' : 'llm.review.no.result')));
      } else {
        const preferred = typeof review.preferred === 'string'
          && peak.candidates.some((candidate) => candidate[0] === review.preferred) ? review.preferred : null;
        card.appendChild(node('p', 'candidate-review-preferred', `${t('llm.review.preferred')}: ${preferred || t('llm.review.no.preference')}`));
        const verdict = ['agree', 'prefer-other', 'suspicious'].includes(review.verdict) ? review.verdict : 'unknown';
        card.appendChild(node('p', '', t(`llm.review.${verdict}`)));
        card.appendChild(node('p', 'candidate-review-reason', `${t('llm.review.reason')}: ${review.reason || '—'}`));
      }
      const actions = card.appendChild(node('div', 'candidate-review-actions'));
      const locate = actions.appendChild(button('candidate-review-locate', 'llm.locate'));
      locate.addEventListener('click', () => {
        if (!ticket.current() || !identity()) return;
        close();
        store.set({ view: 'spectrum' });
        store.set({ gotoMass: peak.mass });
      });
      if (typeof onEditPeak === 'function') {
        const edit = actions.appendChild(button('candidate-review-edit', 'llm.review.manual'));
        edit.addEventListener('click', () => {
          if (!ticket.current() || !identity()) return;
          const current = store.annotation?.peaks.find((value) => peakId(value) === peakId(peak));
          if (!current) return;
          close();
          onEditPeak(current);
        });
      }
    }
  }
  closeButton.addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  overlay.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key === 'Tab') {
      const focusable = [...overlay.querySelectorAll('button, textarea')].filter((element) => !element.disabled && !element.hidden);
      const first = focusable[0], last = focusable.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
  });
  providerButton.addEventListener('click', checkProvider);
  submit.addEventListener('click', review);
  description.addEventListener('input', () => {
    if (!identity() || busy) return;
    reviewScope.renew();
    results.replaceChildren();
    results.hidden = true;
    showStatus('');
  });
  cancel.addEventListener('click', () => {
    if (!identity() || !busy) return;
    reviewScope.renew();
    busy = false;
    results.replaceChildren();
    results.hidden = true;
    showStatus(t('llm.review.cancelled'));
    updateControls();
  });
  description.focus();
  updateControls();
  void checkProvider();
  return close;
}

function renderEvidence(parent, peak) {
  const card = parent.appendChild(node('article', 'candidate-review-peak'));
  card.appendChild(node('h4', 'candidate-review-peak-head', `${fmt(peak.mass)} m/z · ${peak.ion_label || peak.formula || '—'}`));
  card.appendChild(node('p', 'candidate-review-note',
    `${t('peaks.col.conf')}: ${peak.confidence || '—'} · ${t('peaks.col.snr')}: ${fmt(peak.snr, 1)} · ${t('peaks.col.source')}: ${peak.provenance || '—'}`));
  if (!peak.candidates.length) { card.appendChild(node('p', '', t('llm.review.no.candidates'))); return; }
  const scroll = card.appendChild(node('div', 'candidate-review-table-scroll'));
  const table = scroll.appendChild(node('table', 'data'));
  const row = table.appendChild(node('thead')).appendChild(node('tr'));
  for (const key of ['peaks.col.ion', 'peaks.col.conf', 'peaks.col.ppm']) row.appendChild(node('th', '', t(key)));
  const tbody = table.appendChild(node('tbody'));
  for (const [label, confidence, ppm] of peak.candidates) {
    const tr = tbody.appendChild(node('tr'));
    tr.appendChild(node('td', '', label));
    tr.appendChild(node('td', '', confidence ?? '—'));
    tr.appendChild(node('td', 'num', fmt(ppm, 2)));
  }
}
