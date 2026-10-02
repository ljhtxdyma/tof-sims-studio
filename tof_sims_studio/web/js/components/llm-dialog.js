/* AI advisor dialog: sample-context species suggestions from the local LLM.
 *
 * Advisory only — the deterministic identification engine stays authoritative.
 * LLM-reported masses are recomputed from formulas server-side; rows show both.
 */

import { RequestScope, scopedJob } from '../async-state.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { store } from '../store.js';

export function showLlmDialog() {
  const root = document.getElementById('modal-root');
  if (!root || store.loadingDataset) return () => {};
  const previousFocus = document.activeElement;
  root.innerHTML = '';
  const overlay = document.createElement('div');
  let disposed = false;
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="llm-dialog-title" style="width:min(760px,94vw)">
      <div class="modal-head"><span id="llm-dialog-title">${t('llm.title')}</span>
        <button class="tb-btn tb-ghost tb-small close" data-close>${t('action.close')}</button>
      </div>
      <div class="modal-body">
        <label for="llm-description" style="display:block;font-weight:600;font-size:12.5px;margin-bottom:5px">
          ${t('llm.desc.label')}
        </label>
        <textarea id="llm-description" class="llm-desc" rows="3" style="width:100%;font:inherit;font-size:12.5px;padding:8px 10px;border:1px solid var(--border-solid);border-radius:6px;background:var(--bg1);color:var(--text);resize:vertical"></textarea>
        <div style="display:flex;gap:8px;margin:10px 0 12px;align-items:center">
          <button class="tb-btn tb-primary tb-small llm-go">${t('llm.generate')}</button>
          <span class="spin llm-spin" hidden></span>
          <span class="llm-status" role="status" aria-live="polite" style="color:var(--text-dim);font-size:12px"></span>
        </div>
        <div class="llm-result"></div>
      </div>
    </div>`;
  root.appendChild(overlay);
  const scope = new RequestScope(() => `${store.datasetRevision}:${overlay.isConnected}`);

  const ds = store.dataset;
  const textarea = overlay.querySelector('.llm-desc');
  if (ds) {
    textarea.value = `${ds.instrument}, ${ds.polarity} mode, `
      + `${ds.n_cycles > 1 ? `${ds.n_cycles}-cycle depth profile` : 'surface spectrum'}, `
      + `mass range ${ds.mass_range_amu[0].toFixed(0)}-${ds.mass_range_amu[1].toFixed(0)} amu`;
  }
  const close = () => {
    if (disposed) return;
    disposed = true;
    const ownedFocus = overlay.isConnected;
    scope.dispose(); offDataset(); observer.disconnect(); overlay.remove();
    // Replacing a modal must not let its deferred observer steal the new focus.
    if (ownedFocus && previousFocus?.isConnected) previousFocus.focus();
  };
  const offDataset = store.on('datasetRevision', close);
  const observer = new MutationObserver(() => { if (!overlay.isConnected) close(); });
  observer.observe(root, { childList: true });
  overlay.addEventListener('click', (ev) => {
    if (ev.target === overlay || ev.target.closest('[data-close]')) close();
  });
  overlay.addEventListener('keydown', (event) => {
    event.stopPropagation();
    if (event.key === 'Escape') { event.preventDefault(); close(); return; }
    if (event.key !== 'Tab' || disposed) return;
    const items = [...overlay.querySelectorAll('button,textarea')]
      .filter((element) => !element.disabled && !element.hidden && element.offsetParent !== null);
    const first = items[0], last = items.at(-1);
    if (!first) return;
    if (!items.includes(document.activeElement)) { event.preventDefault(); (event.shiftKey ? last : first).focus(); }
    else if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  overlay.querySelector('.llm-go').addEventListener('click', generate);
  textarea.focus();

  async function generate() {
    if (disposed || !overlay.isConnected || store.loadingDataset) return;
    const ticket = scope.renew();
    const description = textarea.value.trim();
    const status = overlay.querySelector('.llm-status');
    const spin = overlay.querySelector('.llm-spin');
    if (!description) return;
    overlay.querySelector('.llm-go').disabled = true;
    spin.hidden = false;
    try {
      const job = await scopedJob(api, () => api.llmSuggest(description), ticket,
        (p) => { status.textContent = `${p.message || ''} ${Math.round((p.progress || 0) * 100)}%`; });
      if (!ticket.current() || !job) return;
      if (job.status === 'cancelled' || job.result?.stale) { status.textContent = t('job.cancelled'); return; }
      if (job.status === 'failed') {
        status.textContent = '';
        overlay.querySelector('.llm-result').innerHTML =
          `<div style="color:var(--danger);padding:8px">${escapeHtml(llmErrorMessage(job.error || 'failed'))}</div>`;
        return;
      }
      render(job.result);
    } catch (err) {
      if (!ticket.current()) return;
      status.textContent = llmErrorMessage(err.message);
    } finally {
      if (ticket.current()) {
        overlay.querySelector('.llm-go').disabled = false;
        spin.hidden = true;
      }
    }
  }

  function render(result) {
    const box = overlay.querySelector('.llm-result');
    overlay.querySelector('.llm-status').textContent = '';
    const species = result?.species || [];
    const resultTicket = scope.capture();
    if (!species.length) {
      box.innerHTML = `<div style="color:var(--danger);padding:8px">${escapeHtml(t('llm.no.species'))}</div>`;
      return;
    }
    const rows = species.map((sp, i) => {
      const mz = sp.verified_mz ?? sp.llm_mz ?? 0;
      const matchable = Number.isFinite(sp.verified_mz) && sp.verified_mz > 0;
      const badge = sp.correction === 'mass-recomputed-from-formula'
        ? `<span class="chip chip-warn" style="font-size:10px">${t('llm.corrected')}</span>`
        : (sp.correction ? `<span class="chip" style="font-size:10px">${t('llm.unverified')}</span>` : '');
      return `<tr>
        <td class="ctr">${i + 1}</td>
        <td style="font-family:var(--mono)">${escapeHtml(sp.ion)}</td>
        <td class="num">${typeof mz === 'number' ? mz.toFixed(4) : '—'} ${badge}</td>
        <td class="num" style="color:var(--text-dim)">${typeof sp.llm_mz === 'number' ? sp.llm_mz.toFixed(3) : '—'}</td>
        <td style="color:var(--text-dim);max-width:220px;white-space:normal">${escapeHtml(sp.reason || '')}</td>
        <td class="ctr">
          <button class="tb-btn tb-small llm-locate" data-mz="${mz}">${t('llm.locate')}</button>
          <button class="tb-btn tb-small llm-match" data-mz="${matchable ? sp.verified_mz : ''}" data-ion="${escapeHtml(sp.ion)}"${matchable ? '' : ` disabled title="${escapeHtml(t('llm.unverified'))}"`}>${t('llm.match')}</button>
        </td>
      </tr>`;
    }).join('');
    const verified = species.filter((sp) => Number.isFinite(sp.verified_mz) && sp.verified_mz > 0);
    const depthReason = depthUnavailableReason() || (!verified.length ? t('llm.unverified') : '');
    box.innerHTML = `
      <div style="font-size:11.5px;color:var(--text-dim);margin-bottom:8px">${t('llm.advisory')}</div>
      <div style="margin-bottom:10px">
        <button class="tb-btn tb-primary tb-small llm-apply-depth"${depthReason ? ` disabled title="${escapeHtml(depthReason)}"` : ''}>${t('llm.apply.depth')}</button>
        ${depthReason ? `<div class="llm-depth-reason" style="font-size:11.5px;color:var(--text-dim);margin-top:5px">${escapeHtml(depthReason)}</div>` : ''}
      </div>
      <table class="data">
        <thead><tr><th>#</th><th>Ion</th><th class="num">${t('llm.verified')}</th>
        <th class="num">${t('llm.llm.mz')}</th><th>Reason</th><th class="ctr"></th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`;
    box.querySelector('.llm-apply-depth').addEventListener('click', () => {
      if (!resultTicket.current()) return;
      const unavailable = depthUnavailableReason();
      if (unavailable) { overlay.querySelector('.llm-status').textContent = unavailable; return; }
      const windows = verified
        .map((sp) => ({ label: sp.ion, lo: sp.verified_mz - 0.1, hi: sp.verified_mz + 0.1 }));
      if (!windows.length) return;
      close();
      // mount the profiles view FIRST — store.set emits keys in order, so a
      // single patch would fire llmWindows before the listener exists
      store.set({ view: 'profiles' });
      store.set({ llmWindows: windows });
    });
    box.querySelectorAll('.llm-locate').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!resultTicket.current()) return;
        close();
        // view first, then the payload event — store.set emits keys in order
        store.set({ view: 'spectrum' });
        store.set({ gotoMass: parseFloat(btn.dataset.mz) });
      });
    });
    box.querySelectorAll('.llm-match').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!resultTicket.current()) return;
        const mz = parseFloat(btn.dataset.mz);
        if (!Number.isFinite(mz) || mz <= 0) return;
        const peaks = (store.annotation && store.annotation.peaks) || [];
        let best = null;
        let distance = Infinity;
        let intensity = -Infinity;
        for (const p of peaks) {
          if (!Number.isFinite(p.mass)) continue;
          const delta = Math.abs(p.mass - mz);
          const counts = Number.isFinite(p.intensity) ? p.intensity : 0;
          // Nearest verified mass wins; equal distances use intensity, then
          // retain original annotation order when both values are equal.
          if (delta < 0.35 && (delta < distance || (delta === distance && counts > intensity))) {
            best = p; distance = delta; intensity = counts;
          }
        }
        close();
        if (!best) {
          // nothing detected nearby: fall back to a spectrum zoom on the mass
          store.set({ view: 'spectrum' });
          store.set({ gotoMass: mz });
          return;
        }
        // matched: select it in the peak table (stay there for review)
        store.set({ view: 'peaks' });
        store.set({ selectedPeak: best, selectedPeaks: [best] });
      });
    });
  }
  return close;
}

function llmErrorMessage(message) {
  if (message === 'No species suggestions were returned. Please retry.') return t('llm.no.species');
  if (message === 'No candidate reviews were returned. Please retry.') return t('llm.no.reviews');
  return message;
}

function depthUnavailableReason() {
  const ds = store.dataset;
  if (!ds || ds.analysis_supported === false) return t('err.no.dataset');
  if (store.loadingDataset) return t('status.loading');
  const raw = ds.raw_analysis_supported ?? /\.raw$/i.test(ds.source_path || ds.name || '');
  if (!raw) return t('notice.raw.only');
  return ds.is_depth_profile ? '' : t('profiles.need.depth');
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
