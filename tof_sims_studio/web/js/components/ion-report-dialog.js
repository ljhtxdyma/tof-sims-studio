/* One-click targeted-ion report dialog. The user enters one target per line
 * (chemical formula or mass); the server resolves windows, streams the RAW
 * once for depth curves, renders deterministic 3D cubes and bundles PPTX +
 * raw data. This dialog never changes annotations or the peak list. */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, scopedJob } from '../async-state.js';
import { getCubeRenderParams, clearCubeRenderParams } from '../cube-render-settings.js';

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
const statusNode = (parent, className) => {
  const element = node('p', `st-status ${className}`);
  element.setAttribute('role', 'status');
  element.setAttribute('aria-live', 'polite');
  parent.appendChild(element);
  return element;
};

function prefillLines() {
  const selected = store.selectedPeaks || [];
  return selected
    .map((peak) => (peak?.formula || (Number.isFinite(peak?.mass) ? Number(peak.mass).toFixed(4) : '')))
    .filter(Boolean)
    .join('\n');
}

function parseLines(text) {
  const ions = [];
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    if (/^\d+(\.\d+)?$/.test(line)) ions.push({ mass: Number(line) });
    else ions.push({ formula: line });
  }
  return ions;
}

export function showIonReportDialog() {
  const root = document.getElementById('modal-root');
  if (!root || store.loadingDataset) return () => {};
  const dataset = store.dataset, revision = store.datasetRevision;
  const annotation = store.annotation, view = store.view;
  const previousFocus = document.activeElement;
  const overlay = node('div', 'modal-overlay');
  const modal = overlay.appendChild(node('section', 'modal spectral-tools-modal'));
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'ion-report-title');
  const head = modal.appendChild(node('div', 'modal-head'));
  const title = head.appendChild(node('span', '', t('ionreport.title')));
  title.id = 'ion-report-title';
  head.appendChild(button('tb-ghost ir-close', 'action.close'));
  const body = modal.appendChild(node('div', 'modal-body'));
  body.appendChild(node('p', 'st-note', t('ionreport.note')));

  const form = body.appendChild(node('div', 'st-form'));
  const ionsLabel = form.appendChild(node('label', 'st-field'));
  ionsLabel.appendChild(node('span', '', t('ionreport.ions.label')));
  const ionsInput = ionsLabel.appendChild(document.createElement('textarea'));
  ionsInput.className = 'ir-ions';
  ionsInput.rows = 6;
  ionsInput.spellcheck = false;
  ionsInput.autocomplete = 'off';
  ionsInput.placeholder = 'Al\nLi2F\n26.98';
  ionsInput.value = prefillLines();
  ionsInput.style.cssText = 'width:100%;font-family:monospace;resize:vertical';
  const hwLabel = form.appendChild(node('label', 'st-field'));
  hwLabel.appendChild(node('span', '', t('ionreport.halfwidth')));
  const halfWidth = hwLabel.appendChild(document.createElement('input'));
  halfWidth.type = 'number';
  halfWidth.value = '0.25';
  halfWidth.min = 0.001;
  halfWidth.max = 5;
  halfWidth.step = 'any';

  const paramsNote = form.appendChild(node('div', 'st-actions ir-custom-params'));
  paramsNote.hidden = true;
  paramsNote.appendChild(node('span', 'st-note', t('ionreport.customparams')));
  const paramsClear = paramsNote.appendChild(button('tb-ghost ir-params-clear', 'ionreport.customparams.clear'));
  paramsClear.addEventListener('click', () => {
    clearCubeRenderParams();
    paramsNote.hidden = true;
  });
  if (getCubeRenderParams()) paramsNote.hidden = false;

  const actions = body.appendChild(node('div', 'st-actions'));
  const submit = actions.appendChild(button('tb-primary ir-submit', 'ionreport.submit'));
  const cancel = actions.appendChild(button('ir-cancel', 'action.cancel'));
  cancel.hidden = true;
  const progress = actions.appendChild(node('progress', 'st-progress'));
  progress.max = 1;
  progress.value = 0;
  progress.hidden = true;
  const statusEl = statusNode(body, 'ir-status');
  const results = body.appendChild(node('div', 'st-formula-results'));
  results.hidden = true;
  root.replaceChildren(overlay);

  let disposed = false, busy = false, submittedId = null;
  const identity = () => !disposed && overlay.isConnected && store.dataset === dataset
    && store.datasetRevision === revision && store.annotation === annotation
    && store.view === view && !store.loadingDataset;
  const scope = new RequestScope(identity);
  const subscriptions = [];
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  for (const topic of ['dataset', 'datasetRevision', 'annotation', 'view', 'loadingDataset']) {
    subscriptions.push(store.on(topic, () => { if (!identity()) close(); }));
  }
  subscriptions.push(store.on('langchange', close));

  function close() {
    if (disposed) return;
    disposed = true;
    const ownedFocus = overlay.isConnected;
    scope.dispose();
    subscriptions.forEach((off) => off());
    observer.disconnect();
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function status(message = '', error = false) {
    statusEl.textContent = message;
    statusEl.className = statusEl.className.replace(/ st-error/g, '') + (error ? ' st-error' : '');
  }
  function controls() {
    submit.disabled = busy;
    ionsInput.disabled = busy;
    halfWidth.disabled = busy;
    cancel.hidden = !busy;
    progress.hidden = !busy;
  }
  function renderResult(payload) {
    results.hidden = false;
    results.replaceChildren();
    const total = (payload.ions || []).reduce((sum, ion) => sum + (ion.total_counts || 0), 0);
    results.appendChild(node('p', 'st-mass',
      `${t('ionreport.done')} · ${(payload.ions || []).length} ${t('ionreport.ions.unit')} · Σ${total.toLocaleString()}`));
    const links = results.appendChild(node('div', 'st-actions'));
    for (const [url, key] of [[payload.pptx_url, 'ionreport.open'], [payload.zip_url, 'ionreport.zip']]) {
      if (typeof url !== 'string' || !/^\/reports\/[^\\?#]+\/[^\\?#]+$/.test(url)
        || url.split('/').some((part) => part === '.' || part === '..')) continue;
      const anchor = links.appendChild(node('a', 'tb-btn tb-small tb-primary', t(key)));
      anchor.href = url;
      anchor.target = '_blank';
      anchor.rel = 'noopener';
    }
  }
  async function run() {
    if (!identity() || busy) return;
    const ions = parseLines(ionsInput.value);
    const hw = Number(halfWidth.value);
    if (!ions.length) { status(t('ionreport.empty'), true); return; }
    if (!Number.isFinite(hw) || hw < 0.001 || hw > 5) { status(t('ionreport.invalid'), true); return; }
    const ticket = scope.renew();
    busy = true;
    results.hidden = true;
    results.replaceChildren();
    progress.value = 0;
    status(t('ionreport.running'));
    controls();
    try {
      const job = await scopedJob(api, async () => {
        const renderParams = getCubeRenderParams();
        const submitted = await api.ionReport({
          ions, half_width: hw,
          ...(renderParams ? { render_params: renderParams } : {}),
        }, { signal: ticket.signal });
        submittedId = submitted.job_id;
        return submitted;
      }, ticket, (value) => {
        progress.value = Number.isFinite(value.progress) ? Math.max(0, Math.min(1, value.progress)) : 0;
        status(`${t('ionreport.running')} ${Math.round(progress.value * 100)}%`);
      });
      if (!ticket.current() || !job) return;
      if (job.status === 'cancelled' || job.result?.stale) { status(t('job.cancelled')); return; }
      if (job.status !== 'succeeded') throw new Error(job.error || t('ionreport.failed'));
      status('');
      renderResult(job.result);
    } catch (error) {
      if (ticket.current()) status(error.message || t('ionreport.failed'), true);
    } finally {
      if (ticket.current()) { busy = false; controls(); }
    }
  }

  head.querySelector('.ir-close').addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay && !busy) close(); });
  modal.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !busy) close(); });
  submit.addEventListener('click', run);
  cancel.addEventListener('click', () => { if (submittedId) api.cancelJob(submittedId).catch(() => {}); });
  controls();
  ionsInput.focus();
  return close;
}
