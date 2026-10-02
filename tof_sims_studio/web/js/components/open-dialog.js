/* Open-data modal: path input, server-side directory browser, recent list. */

import { api } from '../api.js';
import { t } from '../i18n.js';
import { store } from '../store.js';
import { RequestScope } from '../async-state.js';

export function showOpenDialog({ onOpen } = {}) {
  const previousFocus = document.activeElement;
  const root = document.getElementById('modal-root');
  root.innerHTML = '';

  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="open-dialog-title">
      <div class="modal-head"><span id="open-dialog-title">${t('open.title')}</span>
        <button class="tb-btn tb-ghost tb-small close" data-close>${t('action.close')}</button>
      </div>
      <div class="modal-body">
        <p class="open-format-hint">${t('open.formats')}</p>
        <label for="open-file-path">${t('open.path.label')}</label>
        <div class="path-row">
          <input id="open-file-path" type="text" class="open-path" spellcheck="false"
                 placeholder="D:\\data\\sample.raw">
          <button class="tb-btn open-go" data-i18n="action.open">${t('action.open')}</button>
        </div>
        <label for="open-folder-path">${t('open.folder.label')}</label>
        <div class="path-row fs-location-row">
          <input id="open-folder-path" type="text" class="fs-location" spellcheck="false">
          <button type="button" class="tb-btn fs-location-go" disabled>${t('open.folder.go')}</button>
        </div>
        <div class="fs-nav">
          <button type="button" class="tb-btn tb-small fs-parent" disabled>${t('open.browse.parent')}</button>
          <div class="fs-crumb"></div>
        </div>
        <div class="fs-filter">
          <label for="open-folder-search">${t('open.search.label')}</label>
          <input id="open-folder-search" type="search" class="ctl fs-search" disabled
                 placeholder="${t('open.search.placeholder')}">
          <button type="button" class="tb-btn tb-small fs-search-clear" disabled>${t('open.search.clear')}</button>
        </div>
        <div class="fs-count" role="status" aria-live="polite"></div>
        <div class="fs-feedback" role="status" aria-live="polite"></div>
        <div class="fs-warning" role="alert" hidden></div>
        <div class="fs-list fs-browser-list"></div>
        <div class="modal-recent" style="margin-top:10px"></div>
      </div>
    </div>`;
  root.appendChild(overlay);
  const scope = new RequestScope(() => overlay.isConnected);

  const input = overlay.querySelector('.open-path');
  const listEl = overlay.querySelector('.fs-list');
  const crumb = overlay.querySelector('.fs-crumb');
  const parentButton = overlay.querySelector('.fs-parent');
  const feedback = overlay.querySelector('.fs-feedback');
  const recentEl = overlay.querySelector('.modal-recent');
  const location = overlay.querySelector('.fs-location');
  const locationGo = overlay.querySelector('.fs-location-go');
  const search = overlay.querySelector('.fs-search');
  const clearSearch = overlay.querySelector('.fs-search-clear');
  const count = overlay.querySelector('.fs-count');
  const warning = overlay.querySelector('.fs-warning');
  let parentPath = null;
  let listing = null;
  let browsing = false;
  let disposed = false;
  parentButton.addEventListener('click', () => {
    if (!parentButton.disabled && parentPath) return browse(parentPath);
  });

  const close = () => {
    if (disposed) return false;
    disposed = true;
    const restoreFocus = overlay.isConnected;
    scope.dispose();
    removalObserver?.disconnect();
    overlay.remove();
    if (restoreFocus && previousFocus?.isConnected !== false) previousFocus?.focus();
    return true;
  };
  const removalObserver = typeof MutationObserver === 'function' ? new MutationObserver(() => {
    if (!overlay.isConnected) close();
  }) : null;
  removalObserver?.observe(root, { childList: true });
  overlay.addEventListener('click', (ev) => {
    if (ev.target === overlay || ev.target.closest('[data-close]')) close();
    if (ev.target.closest('.fs-row[data-open]')) {
      const path = ev.target.closest('.fs-row[data-open]').dataset.open;
      if (close() && onOpen) onOpen(path);
    }
  });
  overlay.querySelector('.open-go').addEventListener('click', () => {
    const value = input.value.trim().replace(/^"|"$/g, '');
    if (value && close() && onOpen) onOpen(value);
  });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') overlay.querySelector('.open-go').click();
  });
  const goToFolder = () => {
    const path = location.value.trim().replace(/^"|"$/g, '');
    if (path && !browsing) return browse(path);
  };
  location.addEventListener('input', () => { locationGo.disabled = browsing || !location.value.trim(); });
  locationGo.addEventListener('click', goToFolder);
  location.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); return goToFolder(); }
  });
  search.addEventListener('input', renderListing);
  search.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && search.value) {
      event.preventDefault(); event.stopPropagation(); search.value = ''; renderListing();
    }
  });
  clearSearch.addEventListener('click', () => { search.value = ''; renderListing(); search.focus(); });
  overlay.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); return; }
    if (ev.key !== 'Tab') return;
    const items = [...overlay.querySelectorAll('button,input,summary')].filter((el) => {
      if (el.disabled) return false;
      for (let ancestor = el; ancestor && ancestor !== overlay; ancestor = ancestor.parentElement) {
        if (ancestor.hidden) return false;
      }
      return true;
    });
    const first = items[0], last = items.at(-1);
    if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last?.focus(); }
    else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first?.focus(); }
  });

  function renderRecent() {
    if (!store.recent.length) { recentEl.innerHTML = ''; return; }
    const title = document.createElement('div');
    title.style.cssText = 'font-weight:600;margin-bottom:4px';
    title.textContent = t('open.recent');
    const list = document.createElement('div');
    list.className = 'fs-list';
    for (const path of store.recent) {
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'fs-row';
      row.dataset.open = path;
      row.innerHTML = `<span class="fs-icon">🕘</span><span class="fs-name">${escapeHtml(path)}</span>`;
      list.appendChild(row);
    }
    recentEl.innerHTML = '';
    recentEl.append(title, list);
  }

  function renderListing() {
    if (!listing || disposed) return;
    const restoreRowFocus = listEl.contains?.(document.activeElement);
    const query = search.value.trim().toLocaleLowerCase();
    const dirs = listing.dirs.filter((entry) => entry.name.toLocaleLowerCase().includes(query));
    const files = listing.files.filter((entry) => entry.name.toLocaleLowerCase().includes(query));
    const total = listing.dirs.length + listing.files.length;
    const visible = dirs.length + files.length;
    clearSearch.disabled = !search.value;
    count.textContent = t('open.search.count').replace('{visible}', visible.toLocaleString()).replace('{total}', total.toLocaleString());
    listEl.innerHTML = '';
    if (!visible) {
      const empty = document.createElement('div');
      empty.className = 'fs-row dim fs-empty';
      empty.textContent = query && total ? t('open.search.empty') : t('open.empty.dir');
      listEl.appendChild(empty);
    }
    for (const dir of dirs) {
      const row = document.createElement('button');
      row.type = 'button'; row.className = 'fs-row'; row.title = dir.name;
      row.innerHTML = `<span class="fs-icon" aria-hidden="true">📁</span><span class="fs-name">${escapeHtml(dir.name)}</span>`;
      row.addEventListener('click', () => browse(dir.path));
      listEl.appendChild(row);
    }
    for (const file of files) {
      const row = document.createElement('button');
      row.type = 'button'; row.className = 'fs-row'; row.title = file.name;
      row.dataset.open = file.path;
      row.innerHTML = `<span class="fs-icon" aria-hidden="true">📄</span><span class="fs-name">${escapeHtml(file.name)}</span>
                       <span class="fs-size">${formatSize(file.size)}</span>`;
      listEl.appendChild(row);
    }
    if (restoreRowFocus) (listEl.querySelector('button') || input).focus();
  }

  async function browse(path) {
    if (disposed) return;
    const ticket = scope.renew();
    const submittedLocation = location.value;
    browsing = true;
    listing = null;
    search.value = '';
    search.disabled = true;
    clearSearch.disabled = true;
    if (document.activeElement === locationGo) location.focus();
    locationGo.disabled = true;
    count.textContent = '';
    warning.hidden = true;
    warning.textContent = '';
    // A disabled control must not retain the dialog's keyboard focus.
    if (document.activeElement === parentButton) input.focus();
    parentButton.disabled = true;
    listEl.ariaBusy = 'true';
    feedback.textContent = t('status.loading');
    feedback.role = 'status';
    try {
      const payload = await api.fs(path, { signal: ticket.signal });
      if (!ticket.current()) return;
      crumb.textContent = payload.path || '/';
      // Focus/selection starts editing before the first input event. Replacing
      // the value then can move the caret and prefix an imminent paste.
      if (location.value === submittedLocation && document.activeElement !== location) {
        location.value = payload.path || '/';
      }
      parentPath = typeof payload.parent === 'string' && payload.parent && payload.parent !== payload.path
        ? payload.parent : null;
      listing = { dirs: payload.dirs, files: payload.files.filter((f) => f.supported) };
      if (payload.skipped_count > 0) {
        warning.hidden = false;
        warning.innerHTML = `<p>${escapeHtml(t('open.browse.skipped').replace('{count}', payload.skipped_count.toLocaleString()))}</p>
          <details><summary>${t('open.browse.details')}</summary><ul>${(payload.warnings || []).map((item) =>
            `<li>${escapeHtml(item.name)}: ${escapeHtml(warningMessage(item))}</li>`).join('')}</ul></details>`;
      }
      search.disabled = false;
      renderListing();
      feedback.textContent = '';
    } catch (err) {
      if (!ticket.current()) return;
      const restoreRowFocus = listEl.contains?.(document.activeElement);
      feedback.textContent = err.message;
      feedback.role = 'alert';
      listEl.innerHTML = '';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'tb-btn fs-retry';
      retry.textContent = t('action.retry');
      retry.addEventListener('click', () => browse(path));
      listEl.appendChild(retry);
      if (restoreRowFocus) retry.focus();
    } finally {
      if (ticket.current()) {
        browsing = false;
        listEl.ariaBusy = 'false';
        parentButton.disabled = !parentPath;
        locationGo.disabled = !location.value.trim();
      }
    }
  }

  // default browse root = project folder (cwd of the server)
  renderRecent();
  browse(null);
  input.focus();
  return close;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function formatSize(bytes) {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  if (bytes >= 1e6) return `${(bytes / 1e6).toFixed(0)} MB`;
  if (bytes >= 1e3) return `${(bytes / 1e3).toFixed(0)} kB`;
  return `${bytes} B`;
}

function warningMessage(item) {
  const key = `fs.warning.${item.code}`;
  const translated = t(key);
  return translated === key ? item.message || item.code : translated;
}
