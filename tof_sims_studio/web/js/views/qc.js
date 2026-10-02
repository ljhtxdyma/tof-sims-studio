/* QC renders calibration evidence supplied by the deterministic engine. */
import { t } from '../i18n.js';
import { store } from '../store.js';

let viewEl = null;
let unsubscribers = [];

export function mount(container) {
  unmount();
  viewEl = document.createElement('div');
  viewEl.className = 'view-split qc-view';
  viewEl.innerHTML = `<div class="panel">
    <div class="panel-head" data-i18n="qc.title">${t('qc.title')}</div>
    <div class="panel-body qc-body"></div>
  </div>`;
  container.appendChild(viewEl);
  refresh();
  unsubscribers.push(store.on('annotation', refresh));
  unsubscribers.push(store.on('dataset', refresh));
  unsubscribers.push(store.on('langchange', refresh));
}

export function unmount() {
  unsubscribers.forEach((off) => off());
  unsubscribers = [];
  if (viewEl) { viewEl.remove(); viewEl = null; }
}

function refresh() {
  if (!viewEl) return;
  viewEl.querySelector('.panel-head').textContent = t('qc.title');
  viewEl.querySelector('.qc-body').innerHTML = renderCalibration(store.annotation?.calibration);
}

/** Presentation only: missing scientific evidence stays missing, never recomputed here. */
export function renderCalibration(cal) {
  if (!cal) return `<div class="qc-empty">${t('qc.empty')}</div>`;
  const status = cal.status || 'unknown';
  const locks = cal.matched_locks || [];
  const excluded = cal.excluded_locks || [];
  const hasFit = finite(cal.sqrt_slope ?? cal.slope) && finite(cal.sqrt_intercept ?? cal.intercept);
  const summaryRows = [
    ['status', t('qc.status'), translated(`qc.status.${status}`, status)],
    ['rms', t('qc.rms'), num(cal.rms_residual_ppm, 3)],
    ['slope', t('qc.slope'), num(cal.sqrt_slope ?? cal.slope, 9)],
    ['intercept', t('qc.intercept'), num(cal.sqrt_intercept ?? cal.intercept, 9)],
    ['model', t('qc.model'), cal.model || '—'],
    ['matched-count', t('qc.matched'), cal.matched_lock_count ?? locks.length],
    ['excluded-count', t('qc.excluded.count'), cal.excluded_lock_count ?? excluded.length],
  ];
  if (cal.reason) summaryRows.push(['reason', t('qc.reason'), reasonText(cal.reason)]);

  // Legacy locks supply the observed-minus-exact delta in Da. Manual fits
  // additionally supply the calibrated mass. No values are synthesized here.
  const before = locks.some((lock) => finite(lock.uncorrected_error_da));
  const calibrated = locks.some((lock) => finite(lock.calibrated_mass));
  const intensity = locks.some((lock) => finite(lock.peak_intensity));
  const columns = [
    [t('qc.species'), '', (lock) => escapeHtml(lock.label || lock.formula || '—')],
    [t('qc.exact'), 'exact', (lock) => num(lock.exact_mass, 6)],
    [t('qc.observed'), 'observed', (lock) => num(lock.observed_mass, 6)],
    ...(before ? [[t('qc.before.error'), 'before-error-da', (lock) => num(lock.uncorrected_error_da, 6)]] : []),
    ...(calibrated ? [[t('qc.calibrated'), 'calibrated', (lock) => num(lock.calibrated_mass, 6)]] : []),
    [t('qc.after.residual'), 'fit-residual-ppm', (lock) => num(hasFit ? lock.fit_residual_ppm : undefined, 3)],
    ...(intensity ? [[t('qc.intensity'), 'intensity', (lock) => finite(lock.peak_intensity) ? Math.round(lock.peak_intensity).toLocaleString() : '—']] : []),
  ];
  const anchors = locks.map((lock) => `<tr>${columns.map(([, field, cell]) =>
    `<td${field ? ` class="num" data-qc-field="${field}"` : ''}>${cell(lock)}</td>`).join('')}</tr>`).join('');

  const excludedRows = excluded.map((lock) => `<tr>
    <td>${escapeHtml(lock.label || lock.formula || '—')}</td>
    <td class="num">${num(lock.exact_mass, 6)}</td>
    <td class="qc-reason">${escapeHtml(reasonText(lock.reason))}</td>
    <td class="num" data-qc-field="excluded-fit-residual-ppm">${num(hasFit ? lock.fit_residual_ppm : undefined, 3)}</td>
  </tr>`).join('');

  return `
    <table class="kv-table qc-summary" aria-label="${t('qc.calibration')}">
      ${summaryRows.map(([field, key, value]) => `<tr><td>${escapeHtml(key)}</td><td data-qc-field="${field}">${escapeHtml(value)}</td></tr>`).join('')}
    </table>
    ${status !== 'applied' && (hasFit || finite(cal.rms_residual_ppm)) ? `<p class="qc-note qc-note-warn" data-qc-not-applied>${t('qc.fit.unapplied')}</p>` : ''}
    <p class="qc-note" id="qc-evidence-note">${t('qc.evidence.note')}</p>
    ${(cal.warnings || []).map((warning) => `<p class="qc-note qc-note-warn">${escapeHtml(translated(`cal.warning.${warning.code || warning}`, warning.message || warning))}</p>`).join('')}
    <h3 class="qc-section-title">${t('qc.anchors')}</h3>
    <div class="qc-table-scroll" tabindex="0" role="region" aria-label="${t('qc.anchors')}" aria-describedby="qc-evidence-note">
      <table class="data qc-table qc-anchors">
        <thead><tr>${columns.map(([label, field]) => `<th scope="col"${field ? ' class="num"' : ''}>${escapeHtml(label)}</th>`).join('')}</tr></thead>
        <tbody>${anchors || `<tr><td colspan="${columns.length}" class="qc-empty">—</td></tr>`}</tbody>
      </table>
    </div>
    ${excludedRows ? `
      <h3 class="qc-section-title">${t('qc.excluded')}</h3>
      <div class="qc-table-scroll" tabindex="0" role="region" aria-label="${t('qc.excluded')}">
        <table class="data qc-table qc-excluded">
          <thead><tr><th scope="col">${t('qc.species')}</th><th scope="col" class="num">${t('qc.exact')}</th><th scope="col">${t('qc.reason')}</th><th scope="col" class="num">${t('qc.after.residual')}</th></tr></thead>
          <tbody>${excludedRows}</tbody>
        </table>
      </div>` : ''}
  `;
}

function translated(key, fallback) {
  const text = t(key);
  return text === key ? fallback : text;
}

function reasonText(code) {
  return code ? translated(`qc.reason.${String(code).trim()}`, code) : '—';
}

function finite(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function num(value, digits) {
  return finite(value) ? value.toFixed(digits) : '—';
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
