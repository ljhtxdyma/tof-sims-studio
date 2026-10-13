import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';
import { RequestScope } from '../../tof_sims_studio/web/js/async-state.js';
import { t as translate, setLang } from '../../tof_sims_studio/web/js/i18n.js';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

// Extend the shared lightweight DOM only in this test process. Native key
// activation itself is checked in browser acceptance; these tests exercise the
// resulting DOM events, focus boundaries, selection and request lifetimes.
function makeDocument() {
  const document = { body: new Element('body'), activeElement: null };
  Element.prototype.matches = function (selectors) {
    return selectors.split(',').some((selector) => {
      const tag = selector.match(/^[\w-]+/)?.[0];
      if (tag && tag !== this.tag) return false;
      const base = selector.replace(/\[[^\]]*\]/g, '');
      if ([...base.matchAll(/\.([\w-]+)/g)].some(([, cls]) => !this.className.split(/\s+/).includes(cls))) return false;
      return [...selector.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)].every(([, key, value]) => {
        const actual = key.startsWith('data-') ? this.dataset[key.slice(5)] : this.attrs[key];
        return value === undefined ? actual !== undefined : actual === value;
      });
    });
  };
  Element.prototype.contains = function (target) { return this === target || this.children.some((child) => child.contains(target)); };
  Element.prototype.closest = function (selector) { return this.matches(selector) ? this : this.parent?.closest(selector) || null; };
  Element.prototype.append = function (...children) { children.forEach((child) => this.appendChild(child)); };
  Element.prototype.focus = function () { document.activeElement = this; };
  Object.defineProperty(Element.prototype, 'isConnected', { configurable: true, get() { return document.body.contains(this); } });
  document.createElement = (tag) => new Element(tag);
  document.createTextNode = (text) => { const node = new Element('text'); node.textContent = text; return node; };
  document.getElementById = (id) => document.body.querySelector(`[id="${id}"]`);
  return document;
}

async function dispatch(target, type, properties = {}) {
  const event = { target, key: '', shiftKey: false, defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...properties };
  const pending = [];
  for (let node = target; node && !event.stopped; node = node.parent) {
    for (const callback of node.listeners.get(type) || []) pending.push(callback(event));
  }
  await Promise.all(pending);
  return event;
}

async function load(file, context, mocks) {
  const module = new vm.SourceTextModule(await readFile(new URL(`../../tof_sims_studio/web/js/${file}`, import.meta.url), 'utf8'), { context });
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () {
      for (const [key, value] of Object.entries(values)) this.setExport(key, value);
    }, { context });
  });
  await module.evaluate();
  return module.namespace;
}

async function dialogFixture({ recent = ['/recent.raw'] } = {}) {
  const document = makeDocument();
  const launcher = document.body.appendChild(new Element('button'));
  const root = document.body.appendChild(new Element('div', { id: 'modal-root' }));
  launcher.focus();
  const requests = [], opened = [];
  const api = { fs(path, options) { const request = { path, options, ...deferred() }; requests.push(request); return request.promise; } };
  const module = await load('components/open-dialog.js', vm.createContext({ document }), {
    '../api.js': { api }, '../i18n.js': { t: (key) => key === 'open.search.count' ? '{visible} / {total}' : key },
    '../store.js': { store: { recent } }, '../async-state.js': { RequestScope },
  });
  const close = module.showOpenDialog({ onOpen: (path) => opened.push(path) });
  return { document, launcher, root, requests, opened, close, el: (selector) => root.querySelector(selector) };
}

test('open dialog labels its input, announces loading and traps Tab across native file controls', async () => {
  const f = await dialogFixture();
  assert.equal(f.el('.fs-feedback').textContent, 'status.loading');
  assert.equal(f.el('.fs-list').ariaBusy, 'true');
  assert.equal(f.document.activeElement, f.el('.open-path'));
  assert.equal(f.el('label').attrs.for, f.el('.open-path').attrs.id);
  f.requests[0].resolve({ path: '/', dirs: [{ name: 'Folder', path: '/folder' }],
    files: [{ name: 'Sample', path: '/sample.raw', supported: true, size: 12 }] });
  await tick();
  const rows = f.root.querySelectorAll('.fs-row');
  assert.equal(rows.length, 3);
  assert.ok(rows.every((row) => row.tag === 'button' && row.type === 'button'));
  assert.equal(f.el('.fs-list').ariaBusy, 'false');
  rows.at(-1).focus();
  assert.equal((await dispatch(rows.at(-1), 'keydown', { key: 'Tab' })).defaultPrevented, true);
  assert.equal(f.document.activeElement, f.el('[data-close]'));
  await dispatch(f.document.activeElement, 'keydown', { key: 'Tab', shiftKey: true });
  assert.equal(f.document.activeElement, rows.at(-1));
  await dispatch(rows[0], 'keydown', { key: 'Escape' });
  assert.equal(f.root.children.length, 0);
  assert.equal(f.document.activeElement, f.launcher);
  assert.equal(f.requests[0].options.signal.aborted, true);
});

test('file and recent native buttons open their exact path and restore launcher focus', async () => {
  for (const recent of [false, true]) {
    const f = await dialogFixture();
    f.requests[0].resolve({ path: '/', dirs: [], files: [{ name: 'Sample', path: '/sample.raw', supported: true, size: 12 }] });
    await tick();
    const path = recent ? '/recent.raw' : '/sample.raw';
    await dispatch(f.el(`[data-open="${path}"]`), 'click');
    assert.deepEqual(f.opened, [path]);
    assert.equal(f.root.children.length, 0);
    assert.equal(f.document.activeElement, f.launcher);
  }
});

test('directory failures stay visible with a focused retry and retry uses the failed path', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/', dirs: [{ name: 'Folder', path: '/folder' }], files: [] });
  await tick();
  const folder = f.el('.fs-row'); folder.focus();
  const navigating = dispatch(folder, 'click');
  assert.equal(f.el('.fs-feedback').textContent, 'status.loading');
  f.requests[1].reject(new Error('Folder is unavailable'));
  await navigating;
  assert.equal(f.el('.fs-feedback').textContent, 'Folder is unavailable');
  assert.equal(f.document.activeElement, f.el('.fs-retry'));
  const retrying = dispatch(f.el('.fs-retry'), 'click');
  assert.equal(f.requests[2].path, '/folder');
  assert.equal(f.el('.fs-list').ariaBusy, 'true');
  f.requests[2].resolve({ path: '/folder', dirs: [], files: [] });
  await retrying;
  assert.equal(f.el('.fs-feedback').textContent, '');
  assert.equal(f.el('.fs-list').ariaBusy, 'false');
  assert.equal(f.document.activeElement, f.el('.open-path'));
});

test('directory response preserves input focus when the user moved away during loading', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/', dirs: [{ name: 'Folder', path: '/folder' }], files: [] });
  await tick();
  const folder = f.el('.fs-row'); folder.focus();
  const navigating = dispatch(folder, 'click');
  f.el('.open-path').focus();
  f.requests[1].resolve({ path: '/folder', dirs: [{ name: 'Nested', path: '/folder/nested' }], files: [] });
  await navigating;
  assert.equal(f.document.activeElement, f.el('.open-path'));
});

test('parent folder is a native button, disabled while loading and at root, and navigates to the API parent', async () => {
  const f = await dialogFixture();
  const parent = f.el('.fs-parent');
  assert.equal(parent.tag, 'button');
  assert.equal(parent.attrs.type, 'button');
  assert.equal(parent.disabled, true);
  f.requests[0].resolve({ path: '/project/Examples', parent: '/project', dirs: [], files: [] });
  await tick();
  assert.equal(parent.disabled, false);
  parent.focus();
  const goingUp = dispatch(parent, 'click');
  assert.equal(f.requests[1].path, '/project');
  assert.equal(parent.disabled, true);
  assert.equal(f.document.activeElement, f.el('.open-path'));
  await dispatch(parent, 'click');
  assert.equal(f.requests.length, 2, 'loading parent cannot submit duplicate navigation');
  f.requests[1].resolve({ path: '/project', parent: '/', dirs: [], files: [] });
  await goingUp;
  assert.equal(parent.disabled, false);
  const goingToRoot = dispatch(parent, 'click');
  f.requests[2].resolve({ path: '/', parent: null, dirs: [], files: [] });
  await goingToRoot;
  assert.equal(parent.disabled, true);
  assert.equal(f.el('.fs-crumb').textContent, '/');
});

test('late directory success cannot overwrite the current parent and API paths remain plain text', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/project', parent: '/',
    dirs: [{ name: 'A', path: '/A' }, { name: 'B', path: '/B' }], files: [] });
  await tick();
  const rows = f.el('.fs-list').children;
  const first = dispatch(rows[0], 'click'), second = dispatch(rows[1], 'click');
  f.requests[2].resolve({ path: '/B/<img>', parent: '/B/<parent>', dirs: [], files: [] });
  await second;
  f.requests[1].resolve({ path: '/A', parent: '/stale', dirs: [], files: [] });
  await first;
  assert.equal(f.el('.fs-crumb').textContent, '/B/<img>');
  assert.equal(f.el('.fs-crumb').innerHTML, '');
  const up = dispatch(f.el('.fs-parent'), 'click');
  assert.equal(f.requests[3].path, '/B/<parent>');
  f.requests[3].resolve({ path: '/B/<parent>', parent: null, dirs: [], files: [] });
  await up;
  assert.equal(f.el('.fs-parent').disabled, true);
});

test('folder name filter is local, case-insensitive and keeps the file exact path', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/project', dirs: [{ name: 'Sample folders', path: '/nested' }], files: [
    { name: 'Sapphire.raw', path: '/original/Sapphire.raw', supported: true, size: 1024 },
    { name: 'PET.raw', path: '/PET.raw', supported: true, size: 512 },
    { name: 'Sapphire.ibd', path: '/Sapphire.ibd', supported: false, size: 512 },
  ] });
  await tick();
  assert.equal(f.el('.fs-count').textContent, '3 / 3');
  const input = f.el('.fs-search'); input.focus(); input.value = '  SAPPHIRE ';
  await dispatch(input, 'input');
  assert.equal(f.requests.length, 1, 'name filtering must not fetch or open anything');
  assert.equal(f.el('.fs-count').textContent, '1 / 3');
  assert.equal(f.el('.fs-list').children.length, 1);
  assert.equal(f.document.activeElement, input);
  await dispatch(f.el('[data-open="/original/Sapphire.raw"]'), 'click');
  assert.deepEqual(f.opened, ['/original/Sapphire.raw']);
});

test('no matches can be cleared by Escape without closing, and empty directories are distinguished', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/', dirs: [], files: [{ name: 'PET.raw', path: '/PET.raw', supported: true, size: 512 }] });
  await tick();
  const search = f.el('.fs-search'); search.value = 'absent';
  await dispatch(search, 'input');
  assert.equal(f.el('.fs-empty').textContent, 'open.search.empty');
  assert.equal(f.el('.fs-count').textContent, '0 / 1');
  assert.equal((await dispatch(search, 'keydown', { key: 'Escape' })).defaultPrevented, true);
  assert.equal(search.value, '');
  assert.equal(f.root.children.length, 1);
  assert.equal(f.el('.fs-count').textContent, '1 / 1');
  await dispatch(search, 'keydown', { key: 'Escape' });
  assert.equal(f.root.children.length, 0);
  const empty = await dialogFixture();
  empty.requests[0].resolve({ path: '/', dirs: [], files: [{ name: 'ignored.ibd', supported: false }] });
  await tick();
  assert.equal(empty.el('.fs-empty').textContent, 'open.empty.dir');
  assert.equal(empty.el('.fs-count').textContent, '0 / 0');
});

test('clear filter returns focus to search and directory navigation clears old criteria', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/', dirs: [{ name: 'PET', path: '/PET' }], files: [] });
  await tick();
  const search = f.el('.fs-search'); search.value = 'no-match';
  await dispatch(search, 'input');
  await dispatch(f.el('.fs-search-clear'), 'click');
  assert.equal(f.document.activeElement, search);
  assert.equal(search.value, '');
  search.value = 'PET'; await dispatch(search, 'input');
  const browsing = dispatch(f.el('.fs-row'), 'click');
  assert.equal(search.value, ''); assert.equal(search.disabled, true);
  f.requests[1].resolve({ path: '/PET', dirs: [], files: [{ name: 'Other.raw', path: '/PET/Other.raw', supported: true, size: 1 }] });
  await browsing;
  assert.equal(search.disabled, false);
  assert.equal(f.el('.fs-count').textContent, '1 / 1');
  assert.ok(f.el('[data-open="/PET/Other.raw"]'));
});

test('editable folder address navigates without loading a dataset and retains failure retry', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/project', dirs: [], files: [] }); await tick();
  const address = f.el('.fs-location');
  assert.equal(address.value, '/project');
  address.focus(); address.value = '  "D:/研究数据"  '; await dispatch(address, 'input');
  const navigating = dispatch(address, 'keydown', { key: 'Enter' });
  assert.equal(f.requests[1].path, 'D:/研究数据');
  assert.equal(f.el('.fs-location-go').disabled, true);
  assert.deepEqual(f.opened, []);
  f.requests[1].reject(new Error('access denied')); await navigating;
  assert.equal(f.el('.fs-feedback').role, 'alert');
  assert.equal(f.document.activeElement, address);
  f.el('.fs-retry').focus();
  const retry = dispatch(f.el('.fs-retry'), 'click');
  assert.equal(f.requests[2].path, 'D:/研究数据');
  f.requests[2].resolve({ path: 'D:/研究数据', dirs: [], files: [] }); await retry;
  assert.equal(address.value, 'D:/研究数据');
  assert.equal(f.el('.fs-feedback').role, 'status');
});

test('initial directory reply preserves a focused empty address before the first input event', async () => {
  const f = await dialogFixture();
  const address = f.el('.fs-location');
  address.focus();
  assert.equal(address.value, '');
  f.requests[0].resolve({ path: '/project', dirs: [], files: [] });
  await tick();
  assert.equal(address.value, '', 'a pending response must not move the insertion point before typing or paste');
  assert.equal(f.el('.fs-crumb').textContent, '/project');
  assert.equal(f.el('.fs-list').ariaBusy, 'false');
  address.value = '/target'; await dispatch(address, 'input');
  const navigating = dispatch(address, 'keydown', { key: 'Enter' });
  assert.equal(f.requests[1].path, '/target');
  f.requests[1].resolve({ path: '/target', dirs: [], files: [] }); await navigating;
  assert.deepEqual(f.opened, []);
});

test('folder Go transfers focus to its address before disabling and Escape remains in the dialog', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/project', dirs: [], files: [] }); await tick();
  const address = f.el('.fs-location'); address.value = '/target'; await dispatch(address, 'input');
  const go = f.el('.fs-location-go'); go.focus();
  const navigating = dispatch(go, 'click');
  assert.equal(go.disabled, true);
  assert.equal(f.document.activeElement, address);
  f.requests[1].resolve({ path: '/target', dirs: [], files: [] }); await navigating;
  assert.equal(f.document.activeElement, address);
  await dispatch(f.document.activeElement, 'keydown', { key: 'Escape' });
  assert.equal(f.root.children.length, 0);
  assert.equal(f.document.activeElement, f.launcher);
  assert.deepEqual(f.opened, []);
});

test('directory navigation preserves an unchanged address selected for editing while loading', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/project', dirs: [{ name: 'Child', path: '/project/child' }], files: [] });
  await tick();
  const folder = f.el('.fs-row'); folder.focus();
  const navigating = dispatch(folder, 'click');
  const address = f.el('.fs-location'); address.focus();
  f.requests[1].resolve({ path: '/project/child', dirs: [], files: [] }); await navigating;
  assert.equal(address.value, '/project', 'selecting existing text also starts editing before input is dispatched');
  assert.equal(f.el('.fs-crumb').textContent, '/project/child');
  assert.deepEqual(f.opened, []);
});

test('directory reply does not overwrite a folder address edited while loading', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/project', dirs: [], files: [] }); await tick();
  const address = f.el('.fs-location'); address.value = '/first';
  const navigating = dispatch(address, 'keydown', { key: 'Enter' });
  address.value = '/next'; await dispatch(address, 'input');
  f.requests[1].resolve({ path: '/first', dirs: [], files: [] }); await navigating;
  assert.equal(f.el('.fs-crumb').textContent, '/first');
  assert.equal(address.value, '/next');
  const next = dispatch(f.el('.fs-location-go'), 'click');
  assert.equal(f.requests[2].path, '/next');
  f.requests[2].resolve({ path: '/next', dirs: [], files: [] }); await next;
});

test('unreadable entries keep a visible escaped warning through local filtering', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/', dirs: [], files: [{ name: '<script>.raw', path: '/safe.raw', supported: true, size: 1 }],
    skipped_count: 1, warnings: [{ name: '<img>', message: '<denied>' }] }); await tick();
  const warning = f.el('.fs-warning');
  assert.equal(warning.hidden, false);
  assert.match(warning.innerHTML, /&lt;img&gt;: &lt;denied&gt;/);
  const search = f.el('.fs-search'); search.value = '<script>'; await dispatch(search, 'input');
  assert.equal(f.el('.fs-count').textContent, '1 / 1');
  assert.equal(warning.hidden, false);
  assert.match(f.el('.fs-row').innerHTML, /&lt;script&gt;\.raw/);
});

test('unreadable-only directory details participate in the keyboard focus loop', async () => {
  const f = await dialogFixture({ recent: [] });
  f.requests[0].resolve({ path: '/', dirs: [], files: [], skipped_count: 1,
    warnings: [{ name: 'lost.raw', code: 'not_found' }] }); await tick();
  const search = f.el('.fs-search'); search.focus();
  assert.equal((await dispatch(search, 'keydown', { key: 'Tab' })).defaultPrevented, false,
    'the next native tab stop must remain the warning disclosure');
  const summary = f.el('summary'); summary.focus();
  await dispatch(summary, 'keydown', { key: 'Tab' });
  assert.equal(f.document.activeElement, f.el('[data-close]'));
  await dispatch(f.document.activeElement, 'keydown', { key: 'Tab', shiftKey: true });
  assert.equal(f.document.activeElement, summary);
  f.el('.fs-warning').hidden = true;
  search.focus();
  await dispatch(search, 'keydown', { key: 'Tab' });
  assert.equal(f.document.activeElement, f.el('[data-close]'));
});

test('open dialog closes once and replaced dialog cleanup cannot steal focus or open a file', async () => {
  const f = await dialogFixture();
  const oldButton = f.el('.open-go'); const oldInput = f.el('.open-path');
  oldInput.value = '/sample.raw';
  f.root.innerHTML = '<div><input></div>';
  const replacementInput = f.root.querySelector('input'); replacementInput.focus();
  assert.equal(f.close(), true); assert.equal(f.close(), false);
  assert.equal(f.document.activeElement, replacementInput);
  assert.equal(f.requests[0].options.signal.aborted, true);
  await dispatch(oldButton, 'click');
  assert.deepEqual(f.opened, []);
  assert.equal(f.root.children.length, 1);
});

async function systemFixture({ translate = (key) => key } = {}) {
  const document = makeDocument(), requests = [];
  const container = document.body.appendChild(new Element());
  const request = (kind, options) => { const value = { kind, options, ...deferred() }; requests.push(value); return value.promise; };
  const view = await load('views/system.js', vm.createContext({ document, AbortController }), {
    '../api.js': { api: { capabilities: (options) => request('caps', options), plugins: (options) => request('plugins', options) } },
    '../i18n.js': { t: translate },
  });
  view.mount(container);
  return { document, requests, view, container, el: (selector) => container.querySelector(selector) };
}
const caps = { capabilities: [{ stage: 'analysis', title: 'Spectra', status: 'verified', owner_module: 'core.spectrum' }] };
const plugins = { plugins: [{ plugin_id: 'demo', available: true, message: 'Ready' }] };

for (const failed of ['caps', 'plugins']) {
  test(`system ${failed} failure preserves the other pane and retries only its own request`, async () => {
    const f = await systemFixture();
    const failedPane = f.el(failed === 'caps' ? '.sys-caps' : '.sys-plugins');
    const goodPane = f.el(failed === 'caps' ? '.sys-plugins' : '.sys-caps');
    assert.match(failedPane.textContent, /status.loading/);
    assert.match(goodPane.textContent, /status.loading/);
    f.requests.find((r) => r.kind === failed).reject(new Error('<offline>'));
    f.requests.find((r) => r.kind !== failed).resolve(failed === 'caps' ? plugins : caps);
    await tick();
    assert.equal(failedPane.querySelector('.sys-error').textContent, '<offline>');
    assert.equal(failedPane.querySelector('.sys-error').innerHTML, '');
    assert.match(goodPane.textContent, failed === 'caps' ? /demo/ : /Spectra/);
    const goodHtml = goodPane.innerHTML;
    const retry = failedPane.querySelector('.sys-retry'); retry.focus();
    const retrying = dispatch(retry, 'click');
    assert.equal(f.requests.length, 3);
    assert.equal(f.requests[2].kind, failed);
    assert.equal(failedPane.ariaBusy, 'true');
    assert.equal(f.document.activeElement, failedPane);
    f.requests[2].resolve(failed === 'caps' ? caps : plugins);
    await retrying;
    assert.equal(failedPane.ariaBusy, 'false');
    assert.equal(failedPane.querySelector('.sys-retry'), null);
    assert.equal(goodPane.innerHTML, goodHtml);
    f.view.unmount();
  });
}

test('system unmount aborts both requests and old success or failure cannot replace a remount', async () => {
  const f = await systemFixture();
  f.view.unmount();
  assert.ok(f.requests.every((request) => request.options.signal.aborted));
  f.view.mount(f.container);
  f.requests[0].resolve(caps); f.requests[1].reject(new Error('old failure'));
  await tick();
  assert.match(f.el('.sys-caps').textContent, /status.loading/);
  assert.match(f.el('.sys-plugins').textContent, /status.loading/);
  f.requests[2].resolve({ capabilities: [] }); f.requests[3].resolve({ plugins: [] });
  await tick();
  assert.equal(f.el('.sys-caps').textContent, 'system.empty');
  assert.equal(f.el('.sys-plugins').textContent, 'system.empty');
  f.view.unmount();
});

test('system switches real bilingual labels without rewriting capability and diagnostic evidence', async () => {
  const entries = { capabilities: [
    { capability_id: 'ingest.phi_raw', stage: '01_ingest', title: 'PHI RAW reader and metadata extraction', status: 'verified', owner_module: 'core.io.phi_raw_reader' },
    { capability_id: 'annotation.peak_formula', stage: '05_annotation', title: 'Peak detection and formula candidates', status: 'candidate', owner_module: 'pipeline.peak_annotation' },
  ] };
  const health = { plugins: [{ plugin_id: 'python.pyimzml', available: false, message: 'Python module pyimzml is not installed' }] };
  const evidence = JSON.stringify({ entries, health });
  setLang('zh');
  const f = await systemFixture({ translate });
  try {
    f.requests[0].resolve(entries); f.requests[1].resolve(health);
    await tick();
    assert.match(f.el('.sys-caps').textContent, /阶段.*能力.*状态.*实现模块/s);
    assert.match(f.el('.sys-caps').textContent, /01 数据导入.*PHI RAW 读取与元数据提取.*已验证/s);
    assert.match(f.el('.sys-caps').textContent, /峰检测与候选分子式.*候选/s);
    assert.match(f.el('.sys-plugins').textContent, /诊断原文.*python.pyimzml.*未安装或不可用.*Python module pyimzml is not installed/s);
    assert.match(f.el('.sys-caps').innerHTML, /title="PHI RAW reader and metadata extraction"/);
    f.view.unmount(); setLang('en'); f.view.mount(f.container);
    f.requests[2].resolve(entries); f.requests[3].resolve(health);
    await tick();
    assert.match(f.el('.sys-caps').textContent, /Stage.*Capability.*Status.*Module/s);
    assert.match(f.el('.sys-caps').textContent, /01 Ingest.*PHI RAW reader and metadata extraction.*Verified/s);
    assert.match(f.el('.sys-caps').textContent, /Peak detection and formula candidates.*Candidate/s);
    assert.match(f.el('.sys-plugins').textContent, /Diagnostic \(original\).*Not installed or unavailable/s);
    assert.equal(JSON.stringify({ entries, health }), evidence);
    assert.equal(f.requests.length, 4);
  } finally { f.view.unmount(); setLang('zh'); }
});

test('system preserves and escapes untranslated future capabilities and raw diagnostic details', async () => {
  const f = await systemFixture({ translate });
  f.requests[0].resolve({ capabilities: [{ capability_id: 'future.<test>', stage: '09_<new>', title: '<future title>', status: '<future state>', owner_module: 'future.test' }] });
  f.requests[1].resolve({ plugins: [{ plugin_id: '<plugin>', available: true, message: '<diagnostic>' }] });
  await tick();
  assert.match(f.el('.sys-caps').innerHTML, /&lt;future title&gt;/);
  assert.match(f.el('.sys-caps').innerHTML, /&lt;future state&gt;/);
  assert.match(f.el('.sys-caps').innerHTML, /09_&lt;new&gt;/);
  assert.match(f.el('.sys-plugins').innerHTML, /&lt;diagnostic&gt;/);
  assert.doesNotMatch(f.el('.sys-caps').textContent, /system\.capability\.|system\.stage\./);
  assert.match(f.el('.sys-plugins').textContent, /可用/);
  f.view.unmount();
});

async function peaksFixture() {
  const document = makeDocument();
  const container = document.body.appendChild(new Element());
  const context = vm.createContext({ document });
  const { store } = await load('store.js', context, { './storage.js': { readArray: () => [], safeWrite() {} } });
  const peaks = [12, 28].map((mass, i) => ({ peak_id: i + 1, mass, intensity: 10 - i, candidates: [] }));
  store.set({ view: 'peaks', dataset: { source_path: '/sample.raw', generation: 1 }, annotation: { peaks } });
  const view = await load('views/peaks.js', context, {
    '../api.js': { api: {} }, '../store.js': { store }, '../i18n.js': { t: (key) => key },
    '../components/llm-dialog.js': { showLlmDialog() {} },
    '../components/candidate-review-dialog.js': { showCandidateReviewDialog() {} },
    '../components/ion-report-dialog.js': { showIonReportDialog() {} },
    '../components/cube-tuner-dialog.js': { showCubeTunerDialog() {} },
  });
  view.mount(container);
  return { document, store, peaks, view, container, el: (selector) => container.querySelector(selector) };
}

test('peak checkboxes select once, support Enter, preserve focus and follow external selection', async () => {
  const f = await peaksFixture();
  const checkbox = f.el('.peak-select');
  assert.equal(checkbox.tag, 'input'); assert.equal(checkbox.type, 'checkbox');
  assert.match(checkbox.ariaLabel, /12\.0000/);
  checkbox.focus(); checkbox.checked = true;
  await dispatch(checkbox, 'click');
  await dispatch(checkbox, 'change');
  assert.equal(f.store.selectedPeaks.length, 1);
  assert.equal(f.store.selectedPeak.peak_id, 1);
  assert.equal(checkbox.checked, true);
  assert.equal(f.document.activeElement, checkbox);
  assert.equal((await dispatch(checkbox, 'keydown', { key: 'Enter' })).defaultPrevented, true);
  assert.equal(f.store.selectedPeaks.length, 0);
  assert.equal(checkbox.checked, false);
  f.store.set({ selectedPeaks: [f.peaks[0]], selectedPeak: f.peaks[0] });
  assert.equal(checkbox.checked, true);
  await dispatch(checkbox, 'dblclick');
  assert.equal(f.store.view, 'peaks');
  f.view.unmount();
});

test('peak sort uses native buttons, publishes direction and restores the replaced control focus', async () => {
  const f = await peaksFixture();
  const button = f.el('button[data-sort="mass"]');
  assert.equal(button.tag, 'button');
  button.focus();
  await dispatch(button, 'click');
  let current = f.el('button[data-sort="mass"]');
  assert.equal(f.document.activeElement, current);
  assert.equal(f.el('th[data-sort="mass"]').attrs['aria-sort'], 'descending');
  assert.equal(f.el('tbody').children[0].dataset.peakId, '2');
  await dispatch(current, 'click');
  current = f.el('button[data-sort="mass"]');
  assert.equal(f.document.activeElement, current);
  assert.equal(f.el('th[data-sort="mass"]').attrs['aria-sort'], 'ascending');
  assert.equal(f.el('tbody').children[0].dataset.peakId, '1');
  f.view.unmount();
});
