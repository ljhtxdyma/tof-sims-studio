/* Read-only formula evidence and reference-spectrum candidates. Scientific
 * calculations stay on the server; this dialog never changes annotations. */
import { api } from '../api.js';
import { store } from '../store.js';
import { t } from '../i18n.js';
import { RequestScope, scopedJob } from '../async-state.js';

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
const format = (value, digits = 6) => Number.isFinite(value) ? value.toFixed(digits) : '—';
const peakId = (peak) => peak?.peak_id ?? peak?.mass;
const localized = (prefix, value, fallback) => {
  const key = `${prefix}.${value?.code || ''}`;
  const translated = t(key);
  return translated !== key ? translated : value?.message || fallback;
};

/** onOverlay is explicit user intent and only receives current-source markers. */
export function showSpectralToolsDialog({ onOverlay } = {}) {
  const root = document.getElementById('modal-root');
  if (!root || store.loadingDataset) return () => {};
  const dataset = store.dataset, revision = store.datasetRevision;
  const generation = dataset?.generation, annotation = store.annotation, view = store.view;
  const selectionIdentity = () => JSON.stringify([peakId(store.selectedPeak), (store.selectedPeaks || []).map(peakId)]);
  const selection = selectionIdentity();
  const previousFocus = document.activeElement;
  const overlay = node('div', 'modal-overlay');
  const modal = overlay.appendChild(node('section', 'modal spectral-tools-modal'));
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-modal', 'true');
  modal.setAttribute('aria-labelledby', 'spectral-tools-title');
  const head = modal.appendChild(node('div', 'modal-head'));
  const title = head.appendChild(node('span', '', t('spectral.title')));
  title.id = 'spectral-tools-title';
  const closeButton = head.appendChild(button('tb-ghost st-close', 'action.close'));
  const body = modal.appendChild(node('div', 'modal-body'));
  body.appendChild(node('p', 'st-note', t('spectral.readonly')));
  const contextRow = body.appendChild(node('div', 'st-actions'));
  const sourceText = contextRow.appendChild(node('p', 'st-source'));
  const refresh = contextRow.appendChild(button('st-refresh-context', 'spectral.refresh'));
  const contextStatus = statusNode(body, 'st-context-status');

  const formulaSection = body.appendChild(node('section', 'st-section'));
  formulaSection.appendChild(node('h3', '', t('spectral.formula.title')));
  formulaSection.appendChild(node('p', 'st-note', t('spectral.formula.syntax')));
  formulaSection.appendChild(node('p', 'st-note', t('spectral.mass.convention')));
  formulaSection.appendChild(node('p', 'st-note', t('spectral.isotope.limits')));
  const formulaFields = formulaSection.appendChild(node('div', 'st-form'));
  const formula = input(formulaFields, 'st-formula', 'spectral.formula.label', 'text', store.selectedPeak?.formula || '');
  formula.maxLength = 160;
  formula.placeholder = 'C6H12O6';
  formula.autocomplete = 'off';
  formula.spellcheck = false;
  const minimum = input(formulaFields, 'st-minimum', 'spectral.formula.minimum', 'number', '0.01');
  minimum.min = 0.001; minimum.max = 1; minimum.step = 'any';
  const formulaActions = formulaSection.appendChild(node('div', 'st-actions'));
  const calculate = formulaActions.appendChild(button('tb-primary st-formula-submit', 'spectral.formula.calculate'));
  const cancelFormula = formulaActions.appendChild(button('st-formula-cancel', 'action.cancel'));
  cancelFormula.hidden = true;
  const formulaStatus = statusNode(formulaSection, 'st-formula-status');
  const formulaResults = formulaSection.appendChild(node('div', 'st-formula-results'));
  formulaResults.hidden = true;

  const compoundSection = body.appendChild(node('section', 'st-section'));
  compoundSection.appendChild(node('h3', '', t('spectral.compound.title')));
  compoundSection.appendChild(node('p', 'st-note', t('spectral.compound.note')));
  const matchFields = compoundSection.appendChild(node('div', 'st-form'));
  const topN = input(matchFields, 'st-top-n', 'spectral.compound.top', 'number', '10');
  topN.min = 1; topN.max = 20; topN.step = 1;
  const tolerance = input(matchFields, 'st-tolerance', 'spectral.compound.tolerance', 'number', '');
  tolerance.min = 0.001; tolerance.max = 1; tolerance.step = 'any'; tolerance.placeholder = t('spectral.compound.automatic');
  const matchActions = compoundSection.appendChild(node('div', 'st-actions'));
  const match = matchActions.appendChild(button('tb-primary st-match-submit', 'spectral.compound.run'));
  const cancelMatch = matchActions.appendChild(button('st-match-cancel', 'action.cancel'));
  cancelMatch.hidden = true;
  const progress = matchActions.appendChild(node('progress', 'st-progress'));
  progress.max = 1; progress.value = 0; progress.hidden = true;
  progress.setAttribute('aria-label', t('spectral.compound.running'));
  const matchStatus = statusNode(compoundSection, 'st-match-status');
  const matchResults = compoundSection.appendChild(node('div', 'st-compound-results'));
  matchResults.hidden = true;
  root.replaceChildren(overlay);

  let disposed = false, checking = false, formulaBusy = false, matchBusy = false;
  let formulaAttempted = false, matchAttempted = false, context = null, formulaResult = null;
  const identity = () => !disposed && overlay.isConnected && store.dataset === dataset
    && store.datasetRevision === revision && store.dataset?.generation === generation
    && store.annotation === annotation && store.view === view && !store.loadingDataset
    && selectionIdentity() === selection;
  const contextScope = new RequestScope(identity), formulaScope = new RequestScope(identity), matchScope = new RequestScope(identity);
  const subscriptions = [];
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  for (const topic of ['dataset', 'datasetRevision', 'annotation', 'view', 'selectedPeak', 'selectedPeaks', 'loadingDataset']) {
    subscriptions.push(store.on(topic, () => { if (!identity()) close(); }));
  }
  subscriptions.push(store.on('langchange', close));

  function close() {
    if (disposed) return;
    disposed = true;
    const ownedFocus = overlay.isConnected;
    contextScope.dispose(); formulaScope.dispose(); matchScope.dispose();
    subscriptions.forEach((off) => off()); observer.disconnect();
    overlay.remove();
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  }
  function overlaySupported() {
    const axis = store.spectrum?.mass;
    const fullRange = store.spectrum?.full_range;
    const bounds = fullRange?.length === 2 && fullRange.every(Number.isFinite) && fullRange[1] >= fullRange[0]
      ? fullRange : axis?.length ? [axis[0], axis[axis.length - 1]] : null;
    return !!context?.has_spectrum && !!store.spectrum && typeof onOverlay === 'function'
      && dataset != null && context.generation === generation && bounds != null
      && formulaResult?.exact_mass >= bounds[0] && formulaResult.exact_mass <= bounds[1];
  }
  function controls() {
    calculate.disabled = formulaBusy;
    calculate.textContent = t(formulaAttempted ? 'spectral.formula.recalculate' : 'spectral.formula.calculate');
    formula.disabled = formulaBusy; minimum.disabled = formulaBusy;
    cancelFormula.hidden = !formulaBusy;
    match.disabled = checking || matchBusy || !context?.compound_supported;
    match.textContent = t(matchAttempted ? 'spectral.compound.retry' : 'spectral.compound.run');
    topN.disabled = match.disabled; tolerance.disabled = match.disabled;
    cancelMatch.hidden = !matchBusy; progress.hidden = !matchBusy;
    refresh.disabled = checking || matchBusy;
    const overlayButton = formulaResults.querySelector('.st-overlay');
    if (overlayButton) overlayButton.disabled = !formulaResult || !overlaySupported();
    const overlayNote = formulaResults.querySelector('.st-overlay-note');
    if (overlayNote) overlayNote.textContent = t(!context?.has_spectrum || !store.spectrum
      ? 'spectral.overlay.no.spectrum' : !overlaySupported() ? 'spectral.overlay.outside' : 'spectral.overlay.note');
  }
  function status(element, message = '', error = false) {
    element.textContent = message;
    element.className = element.className.replace(/ st-error/g, '') + (error ? ' st-error' : '');
  }
  async function loadContext() {
    if (!identity() || checking || matchBusy) return;
    const ticket = contextScope.renew();
    context = null; checking = true;
    status(contextStatus, t('status.working')); controls();
    try {
      const response = await api.spectralToolsContext({ signal: ticket.signal });
      if (!ticket.current()) return;
      if (dataset && response.generation !== generation) throw new Error(t('spectral.stale'));
      context = response;
      formula.maxLength = response.limits?.max_formula_length || 160;
      topN.max = response.limits?.max_top_n || 20;
      sourceText.textContent = response.source
        ? `${t('spectral.source')}: ${typeof response.source === 'string' ? response.source : response.source.path || dataset?.name || '—'} · ${response.polarity || '—'}`
        : t('spectral.no.spectrum');
      status(contextStatus, '');
      if (!response.compound_supported) {
        status(matchStatus, localized('spectral.reason', response.compound_reason, t('spectral.compound.unavailable')));
      } else status(matchStatus, '');
    } catch (error) {
      if (ticket.current()) status(contextStatus, localized('spectral.error', error, t('job.failed')), true);
    } finally {
      if (ticket.current()) { checking = false; controls(); }
    }
  }
  function clearFormula() {
    formulaScope.renew(); formulaResult = null;
    formulaResults.replaceChildren(); formulaResults.hidden = true;
    status(formulaStatus); controls();
  }
  async function calculateFormula() {
    if (!identity() || formulaBusy) return;
    const value = formula.value.trim(), threshold = Number(minimum.value);
    if (!value || value.length > Number(formula.maxLength) || minimum.value.trim() === ''
      || !Number.isFinite(threshold) || threshold < 0.001 || threshold > 1) {
      status(formulaStatus, t('spectral.formula.invalid'), true); return;
    }
    const ticket = formulaScope.renew();
    formulaBusy = true; formulaAttempted = true; formulaResult = null;
    formulaResults.replaceChildren(); formulaResults.hidden = true;
    status(formulaStatus, t('status.working')); controls();
    try {
      const result = await api.spectralFormula({ formula: value, min_relative_intensity: threshold }, { signal: ticket.signal });
      if (!ticket.current()) return;
      if (!Number.isFinite(result.exact_mass) || result.exact_mass <= 0 || !Array.isArray(result.markers)
        || !result.markers.length || result.markers.length > 9 || result.mass_convention !== 'neutral_monoisotopic'
        || result.markers.some((marker) => !Number.isFinite(marker.mass) || !Number.isFinite(marker.relative_intensity)
          || marker.mass <= 0 || marker.relative_intensity < 0)) {
        throw new Error(t('spectral.invalid.result'));
      }
      formulaResult = result;
      renderFormula(result, ticket);
      status(formulaStatus);
    } catch (error) {
      if (ticket.current()) status(formulaStatus, localized('spectral.error', error, t('job.failed')), true);
    } finally {
      if (ticket.current()) { formulaBusy = false; controls(); }
    }
  }
  function renderFormula(result, ticket) {
    formulaResults.hidden = false;
    formulaResults.appendChild(node('p', 'st-mass', `${result.formula}: ${format(result.exact_mass)} ${result.mass_unit || 'u'}`));
    const table = dataTable(formulaResults, ['spectral.isotope.label', 'spectral.isotope.mass', 'spectral.isotope.relative']);
    for (const marker of result.markers) {
      const row = table.appendChild(node('tr'));
      row.appendChild(node('td', '', marker.label || '—'));
      row.appendChild(node('td', 'num', format(marker.mass)));
      row.appendChild(node('td', 'num', format(marker.relative_intensity, 6)));
    }
    showWarnings(formulaResults, result.warnings);
    const actions = formulaResults.appendChild(node('div', 'st-actions'));
    const addOverlay = actions.appendChild(button('st-overlay', 'spectral.overlay'));
    addOverlay.disabled = !overlaySupported();
    addOverlay.addEventListener('click', () => {
      if (!identity() || !ticket.current() || !overlaySupported() || formulaResult !== result) return;
      try {
        onOverlay({ markers: result.markers.map((marker) => ({ ...marker })), formula: result.formula, generation: context.generation });
        close();
      } catch (error) { status(formulaStatus, error.message || t('job.failed'), true); }
    });
    formulaResults.appendChild(node('p', 'st-note st-overlay-note', t('spectral.overlay.note')));
    showEvidence(formulaResults, { composition: result.composition, isotope_limits: result.isotope_limits, warnings: result.warnings,
      provenance: result.provenance, operation_record: result.operation_record });
  }
  function clearMatch() {
    matchScope.renew(); matchResults.replaceChildren(); matchResults.hidden = true;
    status(matchStatus); controls();
  }
  async function matchCompounds() {
    if (!identity() || checking || matchBusy || !context?.compound_supported) return;
    const count = Number(topN.value), rawTolerance = tolerance.value.trim();
    const delta = rawTolerance === '' ? null : Number(rawTolerance);
    if (!Number.isInteger(count) || count < 1 || count > Number(topN.max)
      || (delta !== null && (!Number.isFinite(delta) || delta < 0.001 || delta > 1))) {
      status(matchStatus, t('spectral.compound.invalid'), true); return;
    }
    const ticket = matchScope.renew();
    let submittedId = null;
    matchBusy = true; matchAttempted = true;
    matchResults.replaceChildren(); matchResults.hidden = true; progress.value = 0;
    status(matchStatus, t('spectral.compound.running')); controls();
    try {
      const job = await scopedJob(api, async () => {
        const submitted = await api.compoundMatch({ generation: context.generation, top_n: count, tolerance_da: delta });
        submittedId = submitted.job_id;
        return submitted;
      }, ticket,
        (value) => {
          progress.value = Number.isFinite(value.progress) ? Math.max(0, Math.min(1, value.progress)) : 0;
          status(matchStatus, `${t('spectral.compound.running')} ${Math.round(progress.value * 100)}%`);
        });
      if (!ticket.current() || !job) return;
      if (job.status === 'cancelled' || job.result?.stale) { status(matchStatus, t('job.cancelled')); return; }
      if (job.status !== 'succeeded') throw new Error(job.error || t('job.failed'));
      const result = await api.compoundMatchResult({ signal: ticket.signal });
      if (!ticket.current()) return;
      if (result.generation !== context.generation || !result.result_id || result.result_id !== job.result?.result_id) {
        throw new Error(t('spectral.stale'));
      }
      if (!['matched', 'no_matches', 'library_unavailable'].includes(result.status) || !Array.isArray(result.matches)) {
        throw new Error(t('spectral.invalid.result'));
      }
      renderMatches(result, ticket);
      status(matchStatus, t(`spectral.compound.${result.status}`));
    } catch (error) {
      if (ticket.current()) {
        status(matchStatus, localized('spectral.error', error, t('job.failed')), true);
        if (submittedId) void api.cancelJob(submittedId).catch(() => {});
      }
    } finally {
      if (ticket.current()) { matchBusy = false; controls(); }
    }
  }
  function renderMatches(result, ticket) {
    matchResults.hidden = false;
    if (result.status === 'matched') {
      for (const candidate of result.matches) {
        const card = matchResults.appendChild(node('article', 'st-candidate'));
        card.appendChild(node('h4', '', candidate.identifier || '—'));
        card.appendChild(node('span', 'chip chip-warn', t('spectral.compound.candidate')));
        card.appendChild(node('p', '', candidate.comment || '—'));
        const metrics = card.appendChild(node('dl', 'st-metrics'));
        for (const [key, value] of [['score', format(candidate.score, 4)], ['count', candidate.matched_peak_count], ['technique', candidate.technique], ['path', candidate.path], ['structure', candidate.structure_path]]) {
          metrics.appendChild(node('dt', '', t(`spectral.compound.${key}`)));
          metrics.appendChild(node('dd', '', value ?? '—'));
        }
        card.appendChild(node('p', 'st-note', t('spectral.compound.locate.note')));
        const masses = card.appendChild(node('div', 'st-actions st-matched-masses'));
        for (const mass of candidate.matched_masses || []) {
          if (!Number.isFinite(mass)) continue;
          const locate = masses.appendChild(button('st-locate', 'llm.locate'));
          locate.textContent = `${t('llm.locate')} ${format(mass, 4)} m/z`;
          locate.addEventListener('click', () => {
            if (!identity() || !ticket.current()) return;
            close(); store.set({ view: 'spectrum' }); store.set({ gotoMass: mass });
          });
        }
      }
    }
    showWarnings(matchResults, result.warnings);
    showEvidence(matchResults, { library: result.library, parameters: result.parameters, source: result.source, warnings: result.warnings,
      provenance: result.provenance, operation_record: result.operation_record });
  }
  closeButton.addEventListener('click', close);
  refresh.addEventListener('click', loadContext);
  calculate.addEventListener('click', calculateFormula);
  match.addEventListener('click', matchCompounds);
  for (const control of [formula, minimum]) control.addEventListener('input', () => { if (identity() && !formulaBusy) clearFormula(); });
  for (const control of [topN, tolerance]) control.addEventListener('input', () => { if (identity() && !matchBusy) clearMatch(); });
  formula.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); void calculateFormula(); } });
  cancelFormula.addEventListener('click', () => {
    if (!identity() || !formulaBusy) return;
    formulaScope.renew(); formulaBusy = false; status(formulaStatus, t('job.cancelled')); controls();
  });
  cancelMatch.addEventListener('click', () => {
    if (!identity() || !matchBusy) return;
    matchScope.renew(); matchBusy = false; status(matchStatus, t('job.cancelled')); controls();
  });
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  overlay.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key !== 'Tab') return;
    const items = [...overlay.querySelectorAll('button, input, summary')].filter((element) => !element.disabled && !element.hidden);
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  });
  controls(); formula.focus(); void loadContext();
  return close;
}

function input(parent, className, key, type, value) {
  const label = parent.appendChild(node('label', '', t(key)));
  const control = label.appendChild(node('input', `ctl ${className}`));
  control.id = `spectral-tools-${className}`;
  label.setAttribute('for', control.id);
  control.type = type; control.value = String(value);
  return control;
}
function statusNode(parent, className) {
  const element = parent.appendChild(node('p', `st-status ${className}`));
  element.setAttribute('role', 'status'); element.setAttribute('aria-live', 'polite');
  return element;
}
function dataTable(parent, keys) {
  const scroll = parent.appendChild(node('div', 'st-table-scroll'));
  const table = scroll.appendChild(node('table', 'data'));
  const head = table.appendChild(node('thead')).appendChild(node('tr'));
  for (const key of keys) head.appendChild(node('th', '', t(key)));
  return table.appendChild(node('tbody'));
}
function showWarnings(parent, warnings) {
  if (!Array.isArray(warnings) || !warnings.length) return;
  const list = parent.appendChild(node('ul', 'st-warnings'));
  for (const warning of warnings) list.appendChild(node('li', '', localized('spectral.warning', warning, String(warning?.code || '—'))));
}
function showEvidence(parent, data) {
  const details = parent.appendChild(node('details', 'st-evidence'));
  details.appendChild(node('summary', '', t('spectral.evidence')));
  details.appendChild(node('pre', '', JSON.stringify(data, null, 2)));
}
