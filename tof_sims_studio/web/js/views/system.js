/* System view: capability matrix + plugin health. */

import { api } from '../api.js';
import { t } from '../i18n.js';

const STATUS_CLASS = { verified: 'chip-ok', candidate: 'chip-warn', planned: '' };

let viewEl = null;
let controllers = [];

export function mount(container) {
  viewEl = document.createElement('div');
  viewEl.className = 'view-split';
  viewEl.innerHTML = `
    <div class="panel" style="flex:1.4">
      <div class="panel-head">${t('system.capabilities')}</div>
      <div class="panel-body sys-caps"></div>
    </div>
    <div class="panel side-panel" style="flex:1">
      <div class="panel-head">${t('system.plugins')}</div>
      <div class="panel-body sys-plugins"></div>
    </div>`;
  container.appendChild(viewEl);
  loadPane('.sys-caps', (options) => api.capabilities(options), (data) => renderCaps(data.capabilities));
  loadPane('.sys-plugins', (options) => api.plugins(options), (data) => renderPlugins(data.plugins));
}

export function unmount() {
  controllers.forEach((controller) => controller.abort());
  controllers = [];
  if (viewEl) { viewEl.remove(); viewEl = null; }
}

async function loadPane(selector, request, render) {
  if (!viewEl) return;
  const mounted = viewEl;
  const pane = mounted.querySelector(selector);
  if (pane.contains?.(document.activeElement)) { pane.tabIndex = -1; pane.focus(); }
  const controller = new AbortController();
  controllers.push(controller);
  pane.ariaBusy = 'true';
  pane.innerHTML = `<div class="sys-feedback" role="status">${t('status.loading')}</div>`;
  try {
    const data = await request({ signal: controller.signal });
    if (viewEl !== mounted || controller.signal.aborted) return;
    render(data);
  } catch (err) {
    if (viewEl !== mounted || controller.signal.aborted) return;
    pane.innerHTML = `<div class="sys-feedback" role="alert"><p>${t('system.load.error')}</p><p class="sys-error"></p>
      <button type="button" class="tb-btn sys-retry">${t('action.retry')}</button></div>`;
    pane.querySelector('.sys-error').textContent = err.message;
    pane.querySelector('.sys-retry').addEventListener('click', () => loadPane(selector, request, render));
  } finally {
    controllers = controllers.filter((item) => item !== controller);
    if (viewEl === mounted) pane.ariaBusy = 'false';
  }
}

function renderCaps(caps) {
  if (!caps.length) {
    viewEl.querySelector('.sys-caps').innerHTML = `<div class="sys-feedback" role="status">${t('system.empty')}</div>`;
    return;
  }
  const byStage = new Map();
  for (const cap of caps) {
    if (!byStage.has(cap.stage)) byStage.set(cap.stage, []);
    byStage.get(cap.stage).push(cap);
  }
  const rows = [...byStage.entries()].map(([stage, entries]) => entries.map((cap) => `
    <tr>
      <td style="color:var(--text-dim)" title="${escapeHtml(stage)}">${escapeHtml(localized('system.stage.', stage))}</td>
      <td title="${escapeHtml(cap.title)}">${escapeHtml(localized('system.capability.', cap.capability_id, cap.title))}</td>
      <td class="ctr"><span class="chip ${STATUS_CLASS[cap.status] || ''}" title="${escapeHtml(cap.status)}">${escapeHtml(localized('system.status.', cap.status))}</span></td>
      <td style="font-family:var(--mono);font-size:11.5px">${escapeHtml(cap.owner_module.split('.').pop())}</td>
    </tr>`).join('')).join('');
  viewEl.querySelector('.sys-caps').innerHTML = `
    <table class="data">
      <thead><tr><th>${t('system.column.stage')}</th><th>${t('system.column.capability')}</th><th class="ctr">${t('system.column.status')}</th><th>${t('system.column.module')}</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderPlugins(plugins) {
  if (!plugins.length) {
    viewEl.querySelector('.sys-plugins').innerHTML = `<div class="sys-feedback" role="status">${t('system.empty')}</div>`;
    return;
  }
  const rows = plugins.map((plugin) => `
    <tr>
      <td style="font-family:var(--mono)">${escapeHtml(plugin.plugin_id)}</td>
      <td class="ctr"><span class="chip ${plugin.available ? 'chip-ok' : 'chip-warn'}">
        ${t(plugin.available ? 'system.plugin.available' : 'system.plugin.missing')}</span></td>
      <td style="color:var(--text-dim);max-width:180px">${escapeHtml(plugin.message || '')}</td>
    </tr>`).join('');
  viewEl.querySelector('.sys-plugins').innerHTML = `
    <table class="data">
      <thead><tr><th>${t('system.column.plugin')}</th><th class="ctr">${t('system.column.status')}</th><th>${t('system.column.message')}</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

// Registry identifiers and diagnostic text remain intact. Future capabilities
// without a registered translation display their original, escaped label.
function localized(prefix, identifier, fallback = identifier) {
  if (typeof identifier !== 'string') return fallback;
  const key = prefix + identifier;
  const translated = t(key);
  return translated === key ? fallback : translated;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
