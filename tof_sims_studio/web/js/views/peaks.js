/* Peaks view: TOF-DR-style peak table + formula candidates panel. */

import { api } from '../api.js';
import { t } from '../i18n.js';
import { store } from '../store.js';
import { showLlmDialog } from '../components/llm-dialog.js';
import { showCandidateReviewDialog } from '../components/candidate-review-dialog.js';
import { showIonReportDialog } from '../components/ion-report-dialog.js';
import { showCubeTunerDialog } from '../components/cube-tuner-dialog.js';

let viewEl = null;
let sortKey = 'intensity';
let sortDesc = true;
let unsubscribers = [];
let closeEditor = null;
let closeReview = null;
let editing = false;
let searchText = '';
let statusFilter = 'all';
let selectedOnly = false;
let filterDatasetRevision = null;

const PEAK_STATUSES = ['assigned', 'ambiguous', 'unassigned', 'flagged'];
const PEAK_SOURCES = ['auto', 'manual'];

const COLUMNS = [
  { key: 'mass', label: 'peaks.col.mass', numeric: true },
  { key: 'ion_label', label: 'peaks.header.ion' },
  { key: 'formula', label: 'peaks.header.formula' },
  { key: 'confidence', label: 'peaks.header.confidence', center: true },
  { key: 'mass_error_ppm', label: 'peaks.col.ppm', numeric: true },
  { key: 'snr', label: 'peaks.col.snr', numeric: true },
  { key: 'fwhm_da', label: 'peaks.col.fwhm', numeric: true },
  { key: 'status', label: 'peaks.header.status', center: true },
  { key: 'provenance', label: 'peaks.header.source', center: true },
];

export function mount(container) {
  viewEl = document.createElement('div');
  viewEl.className = 'view-split peaks-view';
  viewEl.innerHTML = `
    <div class="panel" style="flex:2.2">
      <div class="panel-head">
        <span data-i18n="peaks.title">${t('peaks.title')}</span>
        <span class="peaks-count" role="status" aria-live="polite" aria-atomic="true" style="color:var(--text-dim);font-weight:400"></span>
        <span class="sel-count" style="color:var(--accent);font-weight:600"></span>
      </div>
      <div class="peak-filter-toolbar">
        <label class="peak-search-label"><span class="peak-search-text">${t('peaks.search.label')}</span>
          <input class="peak-search" type="search" autocomplete="off" spellcheck="false" placeholder="${t('peaks.search.placeholder')}" aria-label="${t('peaks.search.label')}"></label>
        <label class="peak-assignment-label"><span class="peak-assignment-text">${t('peaks.filter.assignment')}</span>
          <select class="peak-filter-assignment"><option value="all">${t('peaks.filter.all')}</option>
            ${PEAK_STATUSES.map((status) => `<option value="${status}">${t(`peaks.status.${status}`)}</option>`).join('')}
          </select></label>
        <label class="peak-selected-filter"><input class="peak-filter-selected" type="checkbox"><span class="peak-selected-text">${t('peaks.filter.selected')}</span></label>
        <button type="button" class="tb-btn tb-small peak-filter-clear">${t('peaks.filter.clear')}</button>
      </div>
      <div class="peak-edit-toolbar" style="display:flex;gap:6px;flex-wrap:wrap;padding:8px 12px;border-bottom:1px solid var(--border)">
        <button class="tb-btn tb-small peak-add">${t('peaks.edit.add')}</button>
        <button class="tb-btn tb-small peak-undo">${t('peaks.edit.undo')}</button>
        <button class="tb-btn tb-small peak-redo">${t('peaks.edit.redo')}</button>
        <button class="tb-btn tb-small peak-audit">${t('peaks.edit.audit')}</button>
        <button class="tb-btn tb-small peak-ion-report">${t('peaks.ionreport')}</button>
        <button class="tb-btn tb-small peak-cube-tuner">${t('peaks.cubetuner')}</button>
      </div>
      <div class="panel-body peaks-table-wrap"></div>
    </div>
    <div class="panel side-panel" style="flex:1;min-width:300px">
      <div class="panel-head">
        <span data-i18n="peaks.candidates">${t('peaks.candidates')}</span>
        <span class="spacer" style="flex:1"></span>
        <button class="tb-btn tb-small btn-llm" title="${t('llm.advisory')}">✦ ${t('llm.enable')}</button>
      </div>
      <div class="panel-body candidates-body"></div>
    </div>`;
  container.appendChild(viewEl);
  viewEl.querySelector('.peak-search').addEventListener('input', (event) => {
    searchText = event.target.value;
    refresh();
  });
  viewEl.querySelector('.peak-search').addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && searchText) {
      event.preventDefault();
      searchText = '';
      refresh();
    }
  });
  viewEl.querySelector('.peak-filter-assignment').addEventListener('change', (event) => {
    statusFilter = event.target.value;
    refresh();
  });
  viewEl.querySelector('.peak-filter-selected').addEventListener('change', (event) => {
    selectedOnly = event.target.checked;
    refreshSelection();
    refreshFilters();
  });
  viewEl.querySelector('.peak-filter-clear').addEventListener('click', () => {
    searchText = ''; statusFilter = 'all'; selectedOnly = false;
    refresh();
    viewEl.querySelector('.peak-search').focus();
  });
  viewEl.querySelector('.peak-add').addEventListener('click', () => openPeakEditor());
  viewEl.querySelector('.peak-undo').addEventListener('click', () => performEdit('undo'));
  viewEl.querySelector('.peak-redo').addEventListener('click', () => performEdit('redo'));
  viewEl.querySelector('.peak-audit').addEventListener('click', downloadAudit);
  viewEl.querySelector('.peak-ion-report').addEventListener('click', () => {
    if (store.loadingDataset || store.dataset?.analysis_supported === false) return;
    showIonReportDialog();
  });
  viewEl.querySelector('.peak-cube-tuner').addEventListener('click', () => {
    if (store.loadingDataset || store.dataset?.analysis_supported === false) return;
    showCubeTunerDialog();
  });
  viewEl.querySelector('.btn-llm').addEventListener('click', async () => {
    const mounted = viewEl;
    const revision = store.datasetRevision;
    if (store.loadingDataset || store.dataset?.analysis_supported === false) return;
    const status = await api.llmStatus().catch(() => null);
    if (viewEl !== mounted || revision !== store.datasetRevision) return;
    if (!status || !status.server_running || !status.model) {
      store.emit('toast', { message: t('llm.offline'), kind: 'error' });
      return;
    }
    showLlmDialog();
  });

  refresh();
  unsubscribers.push(store.on('annotation', refresh));
  unsubscribers.push(store.on('dataset', refresh));
  unsubscribers.push(store.on('selectedPeak', refreshSelection));
  unsubscribers.push(store.on('selectedPeaks', refreshSelection));
  unsubscribers.push(store.on('langchange', refresh));
  unsubscribers.push(store.on('loadingDataset', refreshEditing));
  unsubscribers.push(store.on('activeJob', refreshEditing));
}

export function unmount() {
  closeEditor?.();
  closeReview?.();
  closeReview = null;
  unsubscribers.forEach((off) => off());
  unsubscribers = [];
  if (viewEl) { viewEl.remove(); viewEl = null; }
}

function peakId(peak) {
  return peak.peak_id ?? peak.mass;
}

function saturationSuspects(annotation) {
  const calibration = annotation && annotation.calibration;
  if (!calibration) return [];
  const excluded = calibration.excluded_locks || [];
  return excluded
    .filter((lock) => String(lock.reason || '').includes('intensity_excluded'))
    .map((lock) => lock.exact_mass ?? lock.exact ?? lock.mass)
    .filter((m) => typeof m === 'number');
}

function localizedEnum(value, allowed, prefix, fallback) {
  const raw = value || fallback;
  return allowed.includes(raw) ? t(`${prefix}.${raw}`) : String(raw);
}

function matchesFilters(peak) {
  if (statusFilter !== 'all' && (peak.status || 'unassigned') !== statusFilter) return false;
  const terms = searchText.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return true;
  const mass = Number(peak.mass);
  const text = [peak.ion_label, peak.formula, peak.mass, Number.isFinite(mass) ? mass.toFixed(4) : '']
    .map((value) => String(value ?? '').toLocaleLowerCase()).join(' ');
  return terms.every((term) => text.includes(term));
}

function refreshFilters() {
  const search = viewEl.querySelector('.peak-search');
  if (search.value !== searchText) search.value = searchText;
  search.placeholder = t('peaks.search.placeholder');
  search.ariaLabel = t('peaks.search.label');
  viewEl.querySelector('.peak-search-text').textContent = t('peaks.search.label');
  viewEl.querySelector('.peak-assignment-text').textContent = t('peaks.filter.assignment');
  const assignment = viewEl.querySelector('.peak-filter-assignment');
  for (const option of assignment.querySelectorAll('option')) {
    option.textContent = t(option.value === 'all' ? 'peaks.filter.all' : `peaks.status.${option.value}`);
  }
  assignment.value = statusFilter;
  viewEl.querySelector('.peak-filter-selected').checked = selectedOnly;
  viewEl.querySelector('.peak-selected-text').textContent = t('peaks.filter.selected');
  const clear = viewEl.querySelector('.peak-filter-clear');
  clear.textContent = t('peaks.filter.clear');
  clear.disabled = !searchText && statusFilter === 'all' && !selectedOnly;
}

function refreshCounts() {
  const selected = new Set((store.selectedPeaks || []).map((peak) => String(peakId(peak))));
  const total = store.annotation?.peaks?.length || 0;
  const rows = viewEl.querySelector('.peaks-table-wrap').querySelector('tbody')?.querySelectorAll('tr') || [];
  const shown = Array.from(rows).filter((row) => !row.hidden).length;
  viewEl.querySelector('.peaks-count').textContent = total ? `${t('peaks.filter.shown')} ${shown} / ${total}` : '';
  viewEl.querySelector('.sel-count').textContent = total || selected.size ? `${t('peaks.selected')} ${selected.size}` : '';
  const empty = viewEl.querySelector('.peak-filter-empty');
  if (empty) { empty.textContent = t('peaks.search.empty'); empty.hidden = shown > 0; }
}

function refresh() {
  if (!viewEl) return;
  if (filterDatasetRevision !== store.datasetRevision) {
    searchText = ''; statusFilter = 'all'; selectedOnly = false;
    filterDatasetRevision = store.datasetRevision;
  }
  refreshFilters();
  refreshEditing();
  viewEl.querySelector('.peak-add').textContent = t('peaks.edit.add');
  viewEl.querySelector('.peak-undo').textContent = t('peaks.edit.undo');
  viewEl.querySelector('.peak-redo').textContent = t('peaks.edit.redo');
  viewEl.querySelector('.peak-audit').textContent = t('peaks.edit.audit');
  const wrap = viewEl.querySelector('.peaks-table-wrap');
  const countEl = viewEl.querySelector('.peaks-count');
  const candidatesBody = viewEl.querySelector('.candidates-body');
  const annotation = store.annotation;
  const selectedSet = new Set((store.selectedPeaks || []).map(peakId));
  viewEl.querySelector('.sel-count').textContent = selectedSet.size ? `${t('peaks.selected')} ${selectedSet.size}` : '';

  if (!annotation || !annotation.peaks || !annotation.peaks.length) {
    wrap.innerHTML = `<div class="empty-state" style="margin:auto">
      <p>${t(store.dataset?.raw_analysis_supported === false ? 'notice.raw.only' : 'peaks.empty')}</p></div>`;
    countEl.textContent = '';
    candidatesBody.innerHTML = `<div style="padding:12px;color:var(--text-dim)">
      ${t('peaks.candidates.empty')}</div>`;
    return;
  }

  const peaks = annotation.peaks.filter(matchesFilters);
  peaks.sort((a, b) => {
    const av = a[sortKey]; const bv = b[sortKey];
    const an = typeof av === 'number'; const bn = typeof bv === 'number';
    let cmp;
    if (an && bn) cmp = av - bv;
    else cmp = String(av ?? '').localeCompare(String(bv ?? ''));
    return sortDesc ? -cmp : cmp;
  });

  const suspects = saturationSuspects(annotation);
  const table = document.createElement('table');
  table.className = 'data';
  const thead = document.createElement('thead');
  thead.innerHTML = `<tr>${COLUMNS.map((col) => {
    const cls = [col.numeric ? 'num' : '', col.center ? 'ctr' : ''].join(' ');
    const arrow = sortKey === col.key ? (sortDesc ? ' ▾' : ' ▴') : '';
    const direction = sortKey === col.key ? (sortDesc ? 'descending' : 'ascending') : 'none';
    return `<th class="${cls}" data-sort="${col.key}" aria-sort="${direction}"><button type="button" class="peak-sort" data-sort="${col.key}">${t(col.label)}${arrow}</button></th>`;
  }).join('')}</tr>`;
  thead.addEventListener('click', (ev) => {
    const th = ev.target.closest('th[data-sort]');
    if (!th) return;
    const key = th.dataset.sort;
    if (sortKey === key) sortDesc = !sortDesc;
    else { sortKey = key; sortDesc = true; }
    refresh();
    viewEl.querySelector(`button[data-sort="${key}"]`)?.focus();
  });
  table.appendChild(thead);

  const tbody = document.createElement('tbody');
  for (const peak of peaks) {
    const tr = document.createElement('tr');
    tr.dataset.peakId = String(peakId(peak));
    tr.hidden = selectedOnly && !selectedSet.has(peakId(peak));
    if (selectedSet.has(peakId(peak))) {
      tr.className = 'sel';
    }
    const ppm = peak.mass_error_ppm;
    const ppmText = (typeof ppm === 'number' && isFinite(ppm)) ? `${ppm >= 0 ? '+' : ''}${ppm.toFixed(1)}` : '-';
    const suspect = typeof ppm === 'number'
      && suspects.some((m) => Math.abs(peak.mass - m) <= 0.02);
    const cells = [
      { text: Number(peak.mass).toFixed(4), cls: 'num' },
      { text: peak.ion_label || '', cls: '', ion: true },
      { text: peak.formula || '', cls: '' },
      { text: peak.confidence || '-', cls: 'ctr' },
      { text: ppmText, cls: 'num' + (suspect ? ' sat-cell' : '') },
      { text: Number(peak.snr || 0).toFixed(0), cls: 'num' },
      { text: (Number(peak.fwhm_da || 0) * 1000).toFixed(1), cls: 'num' },
      { text: localizedEnum(peak.status, PEAK_STATUSES, 'peaks.status', 'unassigned'), cls: 'ctr', raw: peak.status || 'unassigned' },
      { text: localizedEnum(peak.provenance, PEAK_SOURCES, 'peaks.source', 'auto'), cls: 'ctr', raw: peak.provenance || 'auto' },
    ];
    if (suspect) {
      tr.title = t('peaks.saturation.tip');
    }
    for (const cell of cells) {
      const td = document.createElement('td');
      td.className = cell.cls;
      if (cell.raw) td.title = cell.raw;
      if (cell === cells[0]) {
        const select = document.createElement('input');
        select.type = 'checkbox';
        select.className = 'peak-select';
        select.checked = selectedSet.has(peakId(peak));
        select.ariaLabel = `${t('peaks.select')} ${Number(peak.mass).toFixed(4)} m/z`;
        select.addEventListener('click', (event) => event.stopPropagation());
        select.addEventListener('dblclick', (event) => event.stopPropagation());
        select.addEventListener('change', toggleSelection);
        select.addEventListener('keydown', (event) => {
          if (event.key === 'Enter') { event.preventDefault(); toggleSelection(); }
        });
        td.appendChild(select);
      }
      if (cell.ion && cell.text) {
        // species color chip before the label (official Peak List style)
        const chip = document.createElement('span');
        chip.className = 'ion-chip';
        const assigned = peak.confidence === 'A' || peak.confidence === 'B';
        chip.style.background = assigned ? '#1f8b4c' : peak.confidence === 'C' ? '#b07d10' : '#8296ab';
        td.appendChild(chip);
      }
      td.appendChild(document.createTextNode(cell.text));
      tr.appendChild(td);
    }
    function toggleSelection() {
      const id = peakId(peak);
      // The store is authoritative, including changes made by LLM matching
      // while this table is already mounted. Keep selection order for fallback.
      const existing = store.selectedPeaks || [];
      const removing = existing.some((p) => peakId(p) === id);
      const selected = removing ? existing.filter((p) => peakId(p) !== id) : [...existing, peak];
      const primary = removing
        ? selected.find((p) => store.selectedPeak && peakId(p) === peakId(store.selectedPeak)) || selected.at(-1) || null
        : peak;
      store.set({ selectedPeak: primary, selectedPeaks: selected });
      if (!removing) store.pushPeak(peak);
    }
    tr.addEventListener('click', () => {
      // A selected-only list is also a navigation surface. Inspecting a row
      // must not make it disappear; its checkbox remains the explicit removal.
      if (selectedOnly) {
        store.set({ selectedPeak: peak });
        store.pushPeak(peak);
      } else toggleSelection();
    });
    tr.addEventListener('dblclick', () => {
      // A double-click also emits two click events. Restore its target after
      // those selection toggles before the spectrum consumes the selection.
      const selected = store.selectedPeaks || [];
      store.set({ selectedPeak: peak, selectedPeaks: selected.some((p) => peakId(p) === peakId(peak))
        ? selected : [...selected, peak] });
      store.pushPeak(peak);
      switchTab('spectrum');
    });
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.innerHTML = '';
  wrap.appendChild(table);
  const empty = document.createElement('div');
  empty.className = 'empty-state peak-filter-empty';
  empty.role = 'status';
  wrap.appendChild(empty);
  refreshCounts();

  renderCandidates(candidatesBody);
}

function refreshSelection() {
  if (!viewEl) return;
  const selected = new Set((store.selectedPeaks || []).map((peak) => String(peakId(peak))));
  const body = viewEl.querySelector('.peaks-table-wrap').querySelector('tbody');
  body?.querySelectorAll('tr').forEach((row) => {
    row.className = selected.has(row.dataset.peakId) ? 'sel' : '';
    row.hidden = selectedOnly && !selected.has(row.dataset.peakId);
    const checkbox = row.querySelector('.peak-select');
    if (checkbox) checkbox.checked = selected.has(row.dataset.peakId);
  });
  refreshCounts();
  // Keep row nodes intact so the browser can deliver the second click and
  // dblclick to the same target, and avoid rebuilding thousands of peak cells.
  renderCandidates(viewEl.querySelector('.candidates-body'));
}

function renderCandidates(body) {
  const peak = store.selectedPeak;
  if (!peak) {
    body.innerHTML = `<div style="padding:12px;color:var(--text-dim)">
      ${t('peaks.candidates.empty')}</div>`;
    return;
  }
  const rows = (peak.candidates || [])
    .map((c, i) => {
      const [label, conf, ppm] = c;
      const ppmText = (typeof ppm === 'number' && isFinite(ppm)) ? `${ppm >= 0 ? '+' : ''}${ppm.toFixed(1)} ppm` : '';
      return `<tr><td class="ctr">${i + 1}</td><td>${escapeHtml(label || '')}</td>
        <td class="ctr">${escapeHtml(conf || '')}</td><td class="num">${ppmText}</td></tr>`;
    })
    .join('');
  const win = integrationWindow(peak);
  body.innerHTML = `
    <div style="padding:10px 12px;border-bottom:1px solid var(--border)">
      <div style="font-family:var(--mono);font-size:14px">${Number(peak.mass).toFixed(4)} m/z</div>
      <div style="color:var(--text-dim);font-size:12px">
        ${escapeHtml(peak.ion_label || '')} ${peak.formula ? `· ${escapeHtml(peak.formula)}` : ''}
      </div>
      ${win ? `<div style="font-family:var(--mono);font-size:11.5px;color:var(--text-dim);margin-top:4px">
        ${t('peaks.col.lo')} ${win[0].toFixed(3)} · ${t('peaks.col.hi')} ${win[1].toFixed(3)}</div>` : ''}
      ${(store.selectedPeaks || []).length > 1
        ? `<div style="font-size:11.5px;color:var(--accent);margin-top:8px">
             ${t('peaks.selected')} ${(store.selectedPeaks || []).length} · ${t('peaks.multi.hint')}
           </div>` : ''}
      <div class="peak-actions" style="display:flex;gap:6px;margin-top:9px">
        <button class="tb-btn tb-small act-image" title="${t('peaks.action.hint')}">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M3 17l5-4 4 3 5-5 4 4"/></svg>
          ${t('peaks.action.image')}</button>
        <button class="tb-btn tb-small act-depth">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 20V3M3 20h18"/><path d="M5 16c3 0 4-9 7-9s4 5 7 5"/></svg>
          ${t('peaks.action.depth')}</button>
        <button class="tb-btn tb-small act-3d">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 2l8 4.5v9L12 20l-8-4.5v-9L12 2z"/><path d="M12 11L4 6.5M12 11l8-4.5M12 11v9"/></svg>
          ${t('peaks.action.3d')}</button>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
        <button class="tb-btn tb-small peak-edit">${t('peaks.edit.open')}</button>
        <button class="tb-btn tb-small peak-flag">${t('peaks.edit.flag')}</button>
        <button class="tb-btn tb-small peak-review">${t('peaks.edit.review')}</button>
        <button class="tb-btn tb-small peak-delete">${t('peaks.edit.delete')}</button>
        <button class="tb-btn tb-small candidate-review">${t('llm.review.open')}</button>
      </div>
    </div>
    <table class="data"><thead><tr><th>#</th><th>${t('peaks.header.ion')}</th><th class="ctr">${t('peaks.header.confidence')}</th><th class="num">${t('peaks.col.ppm')}</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="4" style="color:var(--text-dim)">—</td></tr>`}</tbody></table>`;
  body.querySelector('.act-image').addEventListener('click', () => switchTab('images'));
  body.querySelector('.act-depth').addEventListener('click', () => switchTab('profiles'));
  body.querySelector('.act-3d').addEventListener('click', () => switchTab('3d'));
  body.querySelector('.peak-edit').addEventListener('click', () => openPeakEditor(peak));
  body.querySelector('.peak-flag').addEventListener('click', () => performEdit('flag', { peak_id: peak.peak_id }));
  body.querySelector('.peak-review').addEventListener('click', () => performEdit('review', { peak_id: peak.peak_id }));
  body.querySelector('.peak-delete').addEventListener('click', () => performEdit('delete', { peak_id: peak.peak_id }));
  body.querySelector('.candidate-review').addEventListener('click', () => {
    closeReview?.();
    closeReview = showCandidateReviewDialog({ onEditPeak: openPeakEditor });
  });
  refreshEditing();
}

function canEdit() {
  return !!store.annotation?.edit_state && !store.loadingDataset && !store.activeJob && !editing;
}

function refreshEditing() {
  if (!viewEl) return;
  const enabled = canEdit();
  for (const selector of ['.peak-add', '.peak-edit', '.peak-flag', '.peak-review', '.peak-delete']) {
    const button = viewEl.querySelector(selector);
    if (button) button.disabled = !enabled;
  }
  viewEl.querySelector('.peak-undo').disabled = !enabled || !store.annotation?.edit_state?.can_undo;
  viewEl.querySelector('.peak-redo').disabled = !enabled || !store.annotation?.edit_state?.can_redo;
  viewEl.querySelector('.peak-audit').disabled = !store.annotation?.edit_state || store.loadingDataset;
  const review = viewEl.querySelector('.candidate-review');
  if (review) review.disabled = !store.selectedPeak || store.loadingDataset || !!store.activeJob;
}

// Keep selection/history references on the authoritative current rows after
// edit, delete or undo. Dataset identity itself does not change during curation.
function publishPeaks(annotation) {
  const lookup = new Map(annotation.peaks.map((peak) => [peakId(peak), peak]));
  const selected = (store.selectedPeaks || []).map((peak) => lookup.get(peakId(peak))).filter(Boolean);
  const primary = store.selectedPeak && lookup.get(peakId(store.selectedPeak));
  store.set({ annotation, selectedPeaks: selected, selectedPeak: primary || selected.at(-1) || null,
    peakHistory: (store.peakHistory || []).map((peak) => lookup.get(peakId(peak))).filter(Boolean),
    depthSummary: null, volume: null, report: null });
}

async function performEdit(action, values = {}, context = store.annotation?.edit_state, showError = null) {
  if (!canEdit() || !context) return false;
  const datasetRevision = store.datasetRevision;
  const annotation = store.annotation;
  editing = true;
  refreshEditing();
  try {
    const body = { generation: context.generation, revision: context.revision };
    const result = action === 'undo' ? await api.undoPeakEdit(body)
      : action === 'redo' ? await api.redoPeakEdit(body)
        : await api.editPeak({ ...body, action, ...values });
    if (store.datasetRevision !== datasetRevision || store.loadingDataset || store.annotation !== annotation) return false;
    closeEditor?.();
    publishPeaks(result);
    store.emit('toast', { message: t('peaks.edit.saved'), kind: 'success' });
    return true;
  } catch (error) {
    if (store.datasetRevision !== datasetRevision || store.loadingDataset || store.annotation !== annotation) return false;
    if (error.status === 409) {
      closeEditor?.();
      // Another tab may have edited the same list. Reconcile once, but never
      // replay the rejected mutation against the new identity.
      try {
        const current = await api.peaks();
        if (store.datasetRevision === datasetRevision && store.annotation === annotation) {
          if (current.generation !== annotation.generation) {
            // A calibration or dataset switch in another client also changes
            // the spectrum axis. Refresh the whole dataset through the shell.
            window.dispatchEvent(new Event('tss:calibrationchange'));
          } else publishPeaks(current);
        }
      } catch { /* Keep the original conflict visible if reconciliation fails. */ }
    }
    if (showError && closeEditor) showError(error.message);
    else store.emit('toast', { message: error.status === 409 ? t('peaks.edit.conflict') : error.message, kind: 'error' });
    return false;
  } finally {
    editing = false;
    refreshEditing();
  }
}

function openPeakEditor(peak = null) {
  if (!canEdit()) return;
  closeEditor?.();
  const context = store.annotation.edit_state;
  const previousFocus = document.activeElement;
  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  const win = peak ? integrationWindow(peak) : ['', ''];
  overlay.innerHTML = `<section class="modal" role="dialog" aria-modal="true" aria-labelledby="peak-edit-title" style="width:min(540px,95vw)">
    <div class="modal-head"><span id="peak-edit-title">${t(peak ? 'peaks.edit.open' : 'peaks.edit.add')}</span>
      <button class="tb-btn tb-small peak-edit-close">${t('action.close')}</button></div>
    <form class="modal-body peak-edit-form" style="display:grid;gap:12px">
      <p style="color:var(--text-dim);margin:0">${t('peaks.edit.note')}</p>
      <label>${t('peaks.col.mass')}<input class="peak-field-mass" type="number" step="any" min="0" value="${escapeHtml(peak?.mass ?? '')}" ${peak ? 'disabled' : 'required'} style="width:100%"></label>
      <label>${t('peaks.col.ion')}<input class="peak-field-label" type="text" maxlength="256" value="${escapeHtml(peak?.ion_label || '')}" style="width:100%"></label>
      <label>${t('peaks.col.formula')}<input class="peak-field-formula" type="text" maxlength="128" value="${escapeHtml(peak?.formula || '')}" style="width:100%"></label>
      <div style="display:flex;gap:12px">
        <label style="flex:1">${t('peaks.col.lo')}<input class="peak-field-lo" type="number" step="any" min="0" value="${escapeHtml(win[0])}" style="width:100%"></label>
        <label style="flex:1">${t('peaks.col.hi')}<input class="peak-field-hi" type="number" step="any" min="0" value="${escapeHtml(win[1])}" style="width:100%"></label>
      </div>
      <p class="peak-edit-error" role="status" aria-live="polite" style="color:var(--danger);margin:0"></p>
      <button class="tb-btn tb-primary peak-edit-save" type="submit">${t('peaks.edit.save')}</button>
    </form></section>`;
  document.getElementById('modal-root').appendChild(overlay);
  let disposed = false;
  const off = ['dataset', 'datasetRevision', 'annotation', 'loadingDataset', 'selectedPeak', 'view', 'langchange']
    .map((topic) => store.on(topic, close));
  function close() {
    if (disposed) return;
    disposed = true;
    off.forEach((unsubscribe) => unsubscribe());
    overlay.remove();
    if (closeEditor === close) closeEditor = null;
    previousFocus?.focus();
  }
  closeEditor = close;
  overlay.querySelector('.peak-edit-close').addEventListener('click', close);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) close(); });
  overlay.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key !== 'Tab') return;
    const items = [...overlay.querySelectorAll('button,input')].filter((el) => !el.disabled);
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  });
  overlay.querySelector('.peak-edit-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (editing || disposed) return;
    const field = (name) => overlay.querySelector(`.peak-field-${name}`).value.trim();
    const params = peak ? { peak_id: peak.peak_id } : { mass: Number(field('mass')) };
    if (!peak || field('label') !== (peak.ion_label || '')) params.ion_label = field('label');
    if (!peak || field('formula') !== (peak.formula || '')) params.formula = field('formula');
    if ((!peak && (field('lo') || field('hi')))
      || (peak && (Number(field('lo')) !== win[0] || Number(field('hi')) !== win[1]))) {
      params.lo_mass = field('lo') ? Number(field('lo')) : null;
      params.hi_mass = field('hi') ? Number(field('hi')) : null;
    }
    const error = overlay.querySelector('.peak-edit-error');
    if (peak && Object.keys(params).length === 1) { error.textContent = t('peaks.edit.nochange'); return; }
    error.textContent = '';
    const save = overlay.querySelector('.peak-edit-save');
    save.disabled = true;
    await performEdit(peak ? 'update' : 'add', params, context, (message) => { error.textContent = message; });
    if (!disposed) save.disabled = false;
  });
  overlay.querySelector(peak ? '.peak-field-label' : '.peak-field-mass').focus();
}

async function downloadAudit() {
  if (!store.annotation?.edit_state || store.loadingDataset) return;
  const revision = store.datasetRevision;
  try {
    const audit = await api.peakEditState();
    if (revision !== store.datasetRevision || store.loadingDataset) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(audit, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'peak-edit-audit.json';
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    if (revision === store.datasetRevision) store.emit('toast', { message: error.message, kind: 'error' });
  }
}

/* Mirror of Peak.integration_window(): explicit window or apex±1.5FWHM (min ±5 mDa). */
export function integrationWindow(peak) {
  if (peak.lo_mass != null && peak.hi_mass != null && peak.hi_mass > peak.lo_mass) {
    return [peak.lo_mass, peak.hi_mass];
  }
  const apex = peak.apex_mass || peak.mass;
  const half = Math.max(1.5 * (peak.fwhm_da || 0), 0.005);
  return [apex - half, apex + half];
}

function switchTab(key) {
  if (store.view !== key) store.set({ view: key });
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
