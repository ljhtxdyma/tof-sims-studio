import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import * as lifetime from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const clone = (value) => JSON.parse(JSON.stringify(value));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const sourceContext = () => ({ generation: 9, source: '<sample.raw>',
  display: { supported: true, mass_range: [2, 100], axis_kind: 'calibrated_mass_axis' },
  dense: { supported: true, mass_range: [1, 99], n_cycles: 3, image_shape: [4, 5], axis_kind: 'original_mass_axis' },
  limits: { max_input_values: 64000000, max_spectrum_points: 1000000 },
});
const result = (id = 'r0', patch = {}) => ({ result_id: id, generation: 9,
  mass: [2, 10, 20], intensity: [0.125, 3, 9], full_range: [2, 20], n_points: 9000,
  decimated: true, unit: 'counts',
  parameters: { source: 'display', aggregation: 'sum', cycle: null, roi: null },
  evidence: { source_counts: 200, selected_counts: 100, intensity_sum: 12.125, selected_pixels: 20, selected_cycles: 3 },
  provenance: 'deterministic', ...patch,
});

async function fixture({ contexts = [], initialRange, ignoreAbort = false } = {}) {
  let document;
  class DialogElement extends Element {
    get tagName() { return this.tag.toUpperCase(); }
    setAttribute(key, value) { this.attrs[key] = String(value); }
    replaceChildren(...children) { this.children.forEach((child) => { child.parent = null; }); this.children = []; this._text = ''; children.forEach((child) => this.appendChild(child)); }
    remove() { super.remove(); this.parent = null; }
    get isConnected() { return this === root || !!(this.parent?.children.includes(this) && this.parent.isConnected); }
    focus() { document.activeElement = this; }
    click() { if (this.tag === 'a') saved.push({ href: this.href, filename: this.download }); }
    querySelectorAll(selector) {
      const selectors = selector.split(',').map((part) => part.trim());
      return this.children.flatMap((child) => [
        ...(selectors.some((part) => child.matches(part)) ? [child] : []), ...child.querySelectorAll(selector),
      ]);
    }
  }
  const root = new DialogElement();
  const listeners = new Map(), creates = [], watchers = [], cancelled = [], contextCalls = [], resultCalls = [];
  const observers = [], charts = [], downloads = [], saved = [], blobUrls = [], revoked = [];
  const replies = [];
  const store = {
    dataset: { name: 'sample.raw', generation: 9 }, datasetRevision: 4, loadingDataset: false,
    view: 'spectrum', annotation: { peaks: [{ mass: 12 }] },
    spectrum: { mass: [1, 12, 20], intensity: [1, 2, 3] },
    on(topic, callback) { if (!listeners.has(topic)) listeners.set(topic, new Set()); listeners.get(topic).add(callback); return () => listeners.get(topic).delete(callback); },
    set(patch) { Object.assign(this, patch); for (const key of Object.keys(patch)) for (const callback of listeners.get(key) || []) callback(this[key]); },
  };
  const api = {
    subspectraContext(options) { contextCalls.push(options); const value = contexts.shift(); return value?.promise || (value instanceof Error ? Promise.reject(value) : Promise.resolve(value || sourceContext())); },
    deriveSubspectrum(body) { const gate = deferred(); creates.push({ body, ...gate }); return gate.promise; },
    watchJob(id, options) {
      const gate = deferred(); watchers.push({ id, options, ...gate });
      if (!ignoreAbort) options.signal.addEventListener('abort', () => gate.reject(lifetime.abortError()), { once: true });
      return gate.promise;
    },
    cancelJob: async (id) => { cancelled.push(id); },
    subspectrumResult(id, options) {
      resultCalls.push({ id, options }); const value = replies.shift();
      return value?.promise || (value instanceof Error ? Promise.reject(value) : Promise.resolve(value || result(id)));
    },
    subspectrumDownload(id, kind, options) { const gate = deferred(); downloads.push({ id, kind, options, ...gate }); return gate.promise; },
  };
  class Chart {
    constructor(host) { this.host = host; this.options = {}; charts.push(this); }
    setOptions(options) { Object.assign(this.options, options); }
    setData(data) { this.data = data; }
    setRange(...range) { this.range = range; }
    destroy() { this.destroyed = true; }
  }
  document = { activeElement: null, getElementById: () => root, createElement: (tag) => new DialogElement(tag) };
  class Observer { constructor(callback) { this.callback = callback; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } }
  const context = vm.createContext({ document, MutationObserver: Observer,
    URL: { createObjectURL(blob) { blobUrls.push(blob); return 'blob:derived'; }, revokeObjectURL(url) { revoked.push(url); } },
    setTimeout(callback) { callback(); return 1; },
  });
  const mocks = { '../async-state.js': lifetime, '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key }, './spectrum-chart.js': { SpectrumChart: Chart } };
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/subspectra-dialog.js', import.meta.url), 'utf8'), { context });
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () { for (const [key, value] of Object.entries(values)) this.setExport(key, value); }, { context });
  });
  await module.evaluate();
  const close = module.namespace.showSubspectraDialog({ initialRange });
  const overlay = root.children[0]; await tick();
  return { close, root, overlay, document, store, creates, watchers, cancelled, contextCalls, resultCalls, replies, downloads, saved, charts,
    observers, listeners, blobUrls, revoked, original: clone([store.annotation, store.spectrum]),
    el: (selector) => overlay.querySelector(selector),
    async change(selector, value) { const el = overlay.querySelector(selector); el.value = String(value); await el.fire(el.tag === 'select' ? 'change' : 'input'); },
  };
}
async function start(f, index = f.creates.length) {
  const completion = f.el('.subs-submit').fire('click');
  f.creates[index].resolve({ job_id: `j${index}` }); await tick();
  return { completion, watcher: f.watchers.at(-1) };
}
async function finish(f, value = result()) {
  const request = await start(f); f.replies.push(value);
  request.watcher.resolve({ status: 'succeeded', result: { generation: 9, result_id: value.result_id } });
  await request.completion;
}

test('display crop captures current generation and preserves the main spectrum and annotations', async () => {
  const f = await fixture({ initialRange: [10, 20] });
  assert.equal(f.el('.subs-mass-mode').value, 'custom');
  assert.equal(f.el('.subs-aggregation').disabled, true);
  await finish(f);
  assert.deepEqual(clone(f.creates[0].body), { generation: 9, source: 'display', cycle: null, roi: null, mass_range: [10, 20], aggregation: 'sum' });
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
  assert.deepEqual(clone(f.charts[0].data), { mass: [2, 10, 20], intensity: [0.125, 3, 9] });
  assert.match(f.el('.subs-preview-note').textContent, /subs.preview.decimated/);
  assert.match(f.el('.subs-preview-note').textContent, /subs.preview.export/);
  assert.equal(f.overlay.querySelector('sample'), null);
  f.close(); assert.equal(f.charts[0].destroyed, true);
});

for (const initialRange of [[0, 100], [10, 9], [NaN, 20], undefined]) {
  test(`invalid or out-of-source initial chart range ${initialRange} defaults to full spectrum`, async () => {
    const f = await fixture({ initialRange });
    assert.equal(f.el('.subs-mass-mode').value, 'all');
    assert.equal(f.el('.subs-mass-lo').value, '2');
    assert.equal(f.el('.subs-mass-hi').value, '100');
    f.close();
  });
}

test('source switching resets crop limits to the selected axis and never leaks dense fields into display requests', async () => {
  const f = await fixture({ initialRange: [10, 20] });
  await f.change('.subs-source-select', 'dense');
  assert.equal(f.el('.subs-mass-mode').value, 'all');
  assert.equal(f.el('.subs-mass-lo').value, '1');
  assert.equal(f.el('.subs-mass-hi').value, '99');
  await f.change('.subs-aggregation', 'mean');
  await f.change('.subs-cycle-mode', 'single'); await f.change('.subs-cycle', 1);
  await f.change('.subs-spatial-mode', 'pixel'); await f.change('.subs-pixel-x', 2); await f.change('.subs-pixel-y', 3);
  await finish(f, result('dense', { unit: 'counts_per_pixel_cycle' }));
  assert.deepEqual(clone(f.creates[0].body), { generation: 9, source: 'dense', cycle: 1, roi: { x0: 2, x1: 3, y0: 3, y1: 4 }, mass_range: null, aggregation: 'mean' });
  assert.equal(f.charts[0].options.yLabel, 'subs.unit.counts_per_pixel_cycle');
  assert.equal(f.charts[0].options.fractionalLogY, true);
  assert.match(f.charts[0].options.valueFormatter(0.125), /^0.125 subs.unit.counts_per_pixel_cycle$/);
  await f.change('.subs-source-select', 'display');
  assert.equal(f.charts[0].destroyed, true);
  assert.equal(f.el('.subs-results').hidden, true);
  assert.equal(f.el('.subs-mass-lo').value, '2');
  assert.equal(f.el('.subs-aggregation').value, 'sum');
  await finish(f);
  assert.deepEqual(clone(f.creates[1].body), { generation: 9, source: 'display', cycle: null, roi: null, mass_range: null, aggregation: 'sum' });
  f.close();
});

test('rectangular dense extraction uses exclusive integer bounds and null for all cycles', async () => {
  const f = await fixture(); await f.change('.subs-source-select', 'dense');
  await f.change('.subs-spatial-mode', 'roi');
  await f.change('.subs-x0', 1); await f.change('.subs-x1', 5); await f.change('.subs-y0', 2); await f.change('.subs-y1', 4);
  await finish(f);
  assert.deepEqual(clone(f.creates[0].body.roi), { x0: 1, x1: 5, y0: 2, y1: 4 });
  assert.equal(f.creates[0].body.cycle, null);
  assert.equal(f.creates[0].body.aggregation, 'sum'); f.close();
});

for (const [name, configure, key] of [
  ['empty mass', async (f) => { await f.change('.subs-mass-mode', 'custom'); await f.change('.subs-mass-lo', ''); }, 'mass'],
  ['reversed mass', async (f) => { await f.change('.subs-mass-mode', 'custom'); await f.change('.subs-mass-hi', 1); }, 'mass'],
  ['mass outside current source', async (f) => { await f.change('.subs-mass-mode', 'custom'); await f.change('.subs-mass-hi', 101); }, 'mass'],
  ['fractional cycle', async (f) => { await f.change('.subs-source-select', 'dense'); await f.change('.subs-cycle-mode', 'single'); await f.change('.subs-cycle', 0.5); }, 'cycle'],
  ['cycle outside source', async (f) => { await f.change('.subs-source-select', 'dense'); await f.change('.subs-cycle-mode', 'single'); await f.change('.subs-cycle', 3); }, 'cycle'],
  ['pixel outside image', async (f) => { await f.change('.subs-source-select', 'dense'); await f.change('.subs-spatial-mode', 'pixel'); await f.change('.subs-pixel-x', 5); }, 'pixel'],
  ['empty ROI bound', async (f) => { await f.change('.subs-source-select', 'dense'); await f.change('.subs-spatial-mode', 'roi'); await f.change('.subs-x1', ''); }, 'roi'],
  ['reversed ROI', async (f) => { await f.change('.subs-source-select', 'dense'); await f.change('.subs-spatial-mode', 'roi'); await f.change('.subs-y1', 0); }, 'roi'],
]) {
  test(`${name} has actionable validation and submits no job`, async () => {
    const f = await fixture(); await configure(f); await f.el('.subs-submit').fire('click');
    assert.equal(f.creates.length, 0); assert.equal(f.el('.subs-status').textContent, `subs.invalid.${key}`);
    assert.equal(f.el('.subs-submit').disabled, false); f.close();
  });
}

test('unsupported dense source is explicit while display remains available', async () => {
  const context = sourceContext(); context.dense = { supported: false, reason: 'streamed_input' };
  const f = await fixture({ contexts: [context] }); await f.change('.subs-source-select', 'dense');
  assert.equal(f.el('.subs-submit').disabled, true); assert.equal(f.el('.subs-status').textContent, 'subs.unsupported');
  await f.el('.subs-submit').fire('click'); assert.equal(f.creates.length, 0);
  await f.change('.subs-source-select', 'display'); assert.equal(f.el('.subs-submit').disabled, false); f.close();
});

test('context failure can be retried and stale generation context cannot submit', async () => {
  const f = await fixture({ contexts: [new Error('Context failed'), { ...sourceContext(), generation: 10 }, sourceContext()] });
  assert.equal(f.el('.subs-context-retry').hidden, false); assert.match(f.el('.subs-status').textContent, /Context failed/);
  await f.el('.subs-context-retry').fire('click'); assert.equal(f.el('.subs-submit').disabled, true);
  assert.equal(f.el('.subs-status').textContent, 'subs.stale');
  await f.el('.subs-context-retry').fire('click'); assert.equal(f.el('.subs-submit').disabled, false); f.close();
});

for (const job of [
  { status: 'failed', error: 'Derivation failed' }, { status: 'cancelled' },
  { status: 'succeeded', result: { generation: 10, result_id: 'stale' } },
]) {
  test(`${JSON.stringify(job)} restores retry controls without publishing`, async () => {
    const f = await fixture(); const request = await start(f);
    request.watcher.resolve(job); await request.completion;
    assert.equal(f.el('.subs-submit').disabled, false); assert.equal(f.el('.subs-results').hidden, true);
    assert.equal(f.el('.subs-progress').hidden, true); assert.notEqual(f.el('.subs-status').textContent, '');
    await finish(f); assert.equal(f.el('.subs-results').hidden, false); f.close();
  });
}

test('late cancelled POST is cancelled at the server and cannot overwrite a newer preview', async () => {
  const f = await fixture(); const old = f.el('.subs-submit').fire('click');
  await f.el('.subs-cancel').fire('click'); assert.equal(f.el('.subs-submit').disabled, false);
  await finish(f, result('new'));
  f.creates[0].resolve({ job_id: 'late' }); await old;
  assert.deepEqual(f.cancelled, ['late']); assert.equal(f.watchers.length, 1);
  assert.equal(f.charts.length, 1); assert.equal(f.el('.subs-results').hidden, false); f.close();
});

test('running cancellation aborts progress and cancels the tracked server id', async () => {
  const f = await fixture(); const request = await start(f);
  request.watcher.options.onProgress({ progress: 0.42 }); assert.match(f.el('.subs-status').textContent, /42%/);
  await f.el('.subs-cancel').fire('click'); await request.completion;
  assert.equal(request.watcher.options.signal.aborted, true); assert.deepEqual(f.cancelled, ['j0']);
  assert.equal(f.el('.subs-results').hidden, true); f.close();
});

for (const [name, invalidate] of [
  ['dataset revision', (f) => f.store.set({ datasetRevision: 5 })],
  ['dataset replacement', (f) => f.store.set({ dataset: { ...f.store.dataset } })],
  ['calibration generation change', (f) => { f.store.dataset.generation = 10; f.store.set({ dataset: f.store.dataset }); }],
  ['annotation replacement', (f) => f.store.set({ annotation: { peaks: [] } })],
  ['load intent', (f) => f.store.set({ loadingDataset: true })],
  ['view switch', (f) => f.store.set({ view: 'peaks' })],
  ['language switch', (f) => f.store.set({ langchange: 'en' })],
  ['explicit close', (f) => f.close()],
  ['modal replacement', (f) => { f.root.replaceChildren(); f.observers[0].callback(); }],
]) {
  test(`${name} cancels work and prevents late rendering even if transport ignores abort`, async () => {
    const f = await fixture({ ignoreAbort: true }); const request = await start(f); invalidate(f);
    request.watcher.options.onProgress({ progress: 0.9 });
    request.watcher.resolve({ status: 'succeeded', result: { generation: 9, result_id: 'old' } }); await request.completion;
    assert.equal(f.root.children.length, 0); assert.equal(f.resultCalls.length, 0);
    assert.deepEqual(f.cancelled, ['j0']); assert.equal(f.charts.length, 0);
    assert.ok(f.observers[0].disconnected); assert.ok([...f.listeners.values()].every((items) => items.size === 0));
  });
}

test('result response must match both captured generation and submitted result id', async () => {
  const f = await fixture(); const request = await start(f); f.replies.push(result('other'));
  request.watcher.resolve({ status: 'succeeded', result: { generation: 9, result_id: 'expected' } }); await request.completion;
  assert.equal(f.el('.subs-status').textContent, 'subs.stale'); assert.equal(f.charts.length, 0); f.close();
});

test('CSV and audit downloads recheck exact result identity and save full server payloads', async () => {
  const f = await fixture(); await finish(f);
  for (const kind of ['csv', 'audit']) {
    const action = f.el(`.subs-download-${kind}`).fire('click'); await tick();
    const download = f.downloads.at(-1); assert.equal(download.id, 'r0'); assert.equal(download.kind, kind);
    assert.equal(f.el('.subs-download-csv').disabled, true);
    download.resolve({ type: kind, full: true }); await action;
    assert.equal(f.el('.subs-download-csv').disabled, false);
  }
  assert.deepEqual(f.saved.map((item) => item.filename), ['subspectrum.csv', 'subspectrum-audit.json']);
  assert.equal(f.resultCalls.length, 3); assert.equal(f.blobUrls.length, 2); assert.equal(f.revoked.length, 2);
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original); f.close();
});

test('server replacement invalidates a retained download without requesting export bytes', async () => {
  const f = await fixture(); await finish(f); f.replies.push(result('replaced'));
  await f.el('.subs-download-csv').fire('click');
  assert.equal(f.downloads.length, 0); assert.equal(f.saved.length, 0);
  assert.equal(f.el('.subs-status').textContent, 'subs.stale'); f.close();
});

test('field edits while download validation or bytes are in flight prevent a stale save', async () => {
  const f = await fixture(); await finish(f);
  const first = deferred(); f.replies.push(first);
  const action = f.el('.subs-download-csv').fire('click');
  await f.change('.subs-mass-mode', 'custom'); first.resolve(result()); await action;
  assert.equal(f.downloads.length, 0); assert.equal(f.saved.length, 0);
  await finish(f);
  const second = f.el('.subs-download-audit').fire('click'); await tick();
  const download = f.downloads.at(-1); await f.change('.subs-source-select', 'dense');
  download.resolve({ late: true }); await second;
  assert.equal(download.options.signal.aborted, true); assert.equal(f.saved.length, 0); f.close();
});

test('download HTTP failure stays visible and permits retry', async () => {
  const f = await fixture(); await finish(f);
  const action = f.el('.subs-download-csv').fire('click'); await tick();
  f.downloads[0].reject(new Error('Export no longer available')); await action;
  assert.match(f.el('.subs-status').textContent, /Export no longer available/);
  assert.equal(f.el('.subs-download-csv').disabled, false); assert.equal(f.saved.length, 0); f.close();
});

test('focus trap excludes hidden dense fields and hidden result actions and Escape closes', async () => {
  const f = await fixture(); const listener = f.overlay.listeners.get('keydown')[0];
  let prevented = 0; f.el('.subs-submit').focus();
  listener({ key: 'Tab', shiftKey: false, preventDefault() { prevented += 1; } });
  assert.equal(f.document.activeElement, f.el('.subs-close'));
  listener({ key: 'Tab', shiftKey: true, preventDefault() { prevented += 1; } });
  assert.equal(f.document.activeElement, f.el('.subs-submit')); assert.equal(prevented, 2);
  listener({ key: 'Escape', preventDefault() {} }); assert.equal(f.root.children.length, 0);
});

test('submission limits and bin errors are translated and leave parameters available for correction', async () => {
  const f = await fixture({ initialRange: [10, 20] });
  for (const [error, key] of [
    ['selected ROI and cycles exceed the spectral-value limit', 'subs.input.limit'],
    ['Select a wider mass range containing at least two spectrum points', 'subs.invalid.bins'],
  ]) {
    const action = f.el('.subs-submit').fire('click');
    f.creates.at(-1).reject(new Error(error)); await action;
    assert.equal(f.el('.subs-status').textContent, key);
    assert.equal(f.el('.subs-submit').disabled, false);
    assert.equal(f.el('.subs-mass-lo').value, '10');
  }
  await finish(f); assert.equal(f.el('.subs-results').hidden, false); f.close();
});

test('watch and result fetch failures cancel tracked jobs and permit a fresh successful attempt', async () => {
  const f = await fixture();
  const first = await start(f); first.watcher.reject(new Error('Progress failed')); await first.completion;
  assert.equal(f.el('.subs-status').textContent, 'Progress failed');
  assert.deepEqual(f.cancelled, ['j0']); assert.equal(f.el('.subs-submit').disabled, false);
  const second = await start(f); f.replies.push(new Error('Result failed'));
  second.watcher.resolve({ status: 'succeeded', result: { generation: 9, result_id: 'r1' } }); await second.completion;
  assert.equal(f.el('.subs-status').textContent, 'Result failed'); assert.equal(f.charts.length, 0);
  assert.deepEqual(f.cancelled, ['j0', 'j1']);
  await finish(f); assert.equal(f.charts.length, 1); f.close();
});

for (const patch of [
  { intensity: [1] }, { intensity: [1, NaN, 3] }, { full_range: [2, null] }, { n_points: 1 },
]) {
  test(`malformed result ${JSON.stringify(patch)} is rejected before preview or downloads are enabled`, async () => {
    const f = await fixture(); await finish(f, result('bad', patch));
    assert.equal(f.el('.subs-status').textContent, 'subs.invalid.result');
    assert.equal(f.el('.subs-results').hidden, true); assert.equal(f.el('.subs-download-csv').disabled, true);
    assert.equal(f.charts.length, 0); f.close();
  });
}

test('late context, result and download bodies cannot populate a removed dialog', async () => {
  const context = deferred(); const f = await fixture({ contexts: [context] });
  f.close(); context.resolve(sourceContext()); await tick();
  assert.equal(f.contextCalls[0].signal.aborted, true); assert.equal(f.root.children.length, 0);
  const g = await fixture(); const pending = deferred(); g.replies.push(pending);
  const request = await start(g); request.watcher.resolve({ status: 'succeeded', result: { generation: 9, result_id: 'r0' } });
  await tick(); g.close(); pending.resolve(result()); await request.completion;
  assert.equal(g.resultCalls[0].options.signal.aborted, true); assert.equal(g.charts.length, 0);
  const h = await fixture(); await finish(h);
  const action = h.el('.subs-download-csv').fire('click'); await tick();
  h.close(); h.downloads[0].resolve({ late: true }); await action;
  assert.equal(h.saved.length, 0); assert.equal(h.downloads[0].options.signal.aborted, true);
});
