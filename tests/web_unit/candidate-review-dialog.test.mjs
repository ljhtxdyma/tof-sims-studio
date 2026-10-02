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
const carbon = () => ({ peak_id: 'c', mass: 12.001, snr: 20, confidence: 'high',
  ion_label: 'C+', formula: 'C', provenance: 'deterministic',
  candidates: [['C+', 'high', 3.1], ['CH+', 'low', 11.2]] });

async function fixture({ peaks = [carbon()], selected, statuses = [], ignoreAbort = false } = {}) {
  let document;
  class ReviewElement extends Element {
    setAttribute(key, value) { this.attrs[key] = String(value); }
    replaceChildren(...children) { this.children.forEach((child) => { child.parent = null; }); this.children = []; this._text = ''; children.forEach((child) => this.appendChild(child)); }
    remove() { super.remove(); this.parent = null; }
    get isConnected() { return this === root || !!(this.parent?.children.includes(this) && this.parent.isConnected); }
    focus() { document.activeElement = this; }
    querySelectorAll(selector) { return selector.includes(',')
      ? [...new Set(selector.split(',').flatMap((part) => super.querySelectorAll(part.trim())))]
      : super.querySelectorAll(selector); }
  }
  const root = new ReviewElement();
  const listeners = new Map(), creates = [], watchers = [], cancelled = [], providerCalls = [], observers = [], edits = [], viewEvents = [];
  const store = {
    dataset: { name: 'sample.raw', polarity: 'Positive', generation: 9, analysis_supported: true },
    datasetRevision: 4, view: 'peaks', loadingDataset: false,
    annotation: { peaks }, selectedPeaks: selected ?? [peaks[0]], selectedPeak: (selected ?? [peaks[0]])[0],
    spectrum: { mass: [1, 12, 20], intensity: [1, 2, 3] },
    on(topic, callback) { if (!listeners.has(topic)) listeners.set(topic, new Set()); listeners.get(topic).add(callback); return () => listeners.get(topic).delete(callback); },
    set(patch) { Object.assign(this, patch); for (const key of Object.keys(patch)) for (const callback of listeners.get(key) || []) callback(this[key]); viewEvents.push({ ...patch }); },
  };
  const api = {
    llmStatus(options) { providerCalls.push(options); const value = statuses.shift(); return value?.promise || Promise.resolve(value ?? { server_running: true, model: 'local-test-model' }); },
    llmReview(sample, rows, generation) { const gate = deferred(); creates.push({ sample, rows, generation, ...gate }); return gate.promise; },
    watchJob(id, options) {
      const gate = deferred(); watchers.push({ id, options, ...gate });
      if (!ignoreAbort) options.signal.addEventListener('abort', () => gate.reject(lifetime.abortError()), { once: true });
      return gate.promise;
    },
    cancelJob: async (id) => { cancelled.push(id); },
  };
  document = { activeElement: null, getElementById: () => root, createElement: (tag) => new ReviewElement(tag) };
  class Observer { constructor(callback) { this.callback = callback; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } }
  const context = vm.createContext({ document, MutationObserver: Observer });
  const mocks = { '../async-state.js': lifetime, '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key } };
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/candidate-review-dialog.js', import.meta.url), 'utf8'), { context });
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () { for (const [key, value] of Object.entries(values)) this.setExport(key, value); }, { context });
  });
  await module.evaluate();
  const show = () => module.namespace.showCandidateReviewDialog({ onEditPeak: (peak) => edits.push(peak) });
  const close = show();
  const overlay = root.children[0];
  await tick();
  return { root, document, store, creates, watchers, cancelled, providerCalls, observers, edits, viewEvents, show, close, overlay,
    original: clone([store.annotation, store.spectrum]), listeners, el: (selector) => overlay.querySelector(selector) };
}

async function start(f, index = f.creates.length) {
  const completion = f.el('.candidate-review-submit').fire('click');
  f.creates[index].resolve({ job_id: `review-${index}` });
  await tick();
  return { completion, watcher: f.watchers.at(-1) };
}
async function finish(f, reviews, index) {
  const request = await start(f, index);
  request.watcher.resolve({ status: 'succeeded', result: { reviews, model: 'local-test-model' } });
  await request.completion;
}
const opinion = (mass = 12.001, extra = {}) => ({ mass, preferred: 'C+', verdict: 'agree', reason: 'Consistent with sample context', provenance: 'llm-advised', ...extra });

test('review submits only current selected IDs, original candidates, context and snapshot generation', async () => {
  const first = carbon(), second = { ...carbon(), peak_id: 'other', mass: 20 };
  const f = await fixture({ peaks: [first, second], selected: [{ ...first, mass: 999, candidates: [] }] });
  assert.match(f.el('.candidate-review-evidence').textContent, /12\.0010/);
  assert.doesNotMatch(f.el('.candidate-review-evidence').textContent, /20\.0000|999\.0000/);
  f.el('.candidate-review-desc').value = '  Carbon coating  ';
  const request = await start(f);
  assert.equal(f.creates[0].sample, 'Carbon coating');
  assert.equal(f.creates[0].generation, 9);
  assert.deepEqual(clone(f.creates[0].rows), [{ peak_id: 'c', mass: 12.001, snr: 20, candidates: first.candidates }]);
  request.watcher.options.onProgress({ progress: 0.47, message: 'model progress' });
  assert.match(f.el('.candidate-review-status').textContent, /47%/);
  assert.equal(f.el('.candidate-review-progress').value, 0.47);
  assert.equal(f.el('.candidate-review-submit').disabled, true);
  request.watcher.resolve({ status: 'succeeded', result: { model: 'local-test-model', reviews: [opinion()] } });
  await request.completion;
  assert.match(f.el('.candidate-review-results').textContent, /llm-advised/);
  assert.match(f.el('.candidate-review-results').textContent, /llm.review.unverified/);
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
  f.close();
});

test('review uses text nodes for model output and retains visible deterministic evidence', async () => {
  const peak = carbon();
  peak.candidates[0][0] = '<img src=x onerror=alert(1)>';
  const f = await fixture({ peaks: [peak] });
  const evidenceBefore = f.el('.candidate-review-evidence').textContent;
  await finish(f, [opinion(peak.mass, { preferred: peak.candidates[0][0], reason: '<script>unsafe()</script>' })]);
  assert.match(f.el('.candidate-review-results').textContent, /<script>unsafe\(\)<\/script>/);
  assert.equal(f.overlay.querySelector('img'), null);
  assert.equal(f.overlay.querySelector('script'), null);
  assert.equal(f.el('.candidate-review-evidence').textContent, evidenceBefore);
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
  assert.equal(f.edits.length, 0);
  await f.el('.candidate-review-edit').fire('click');
  assert.deepEqual(f.edits, [peak]);
  assert.equal(f.root.children.length, 0);
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
});

for (const preferred of [null, 'Invented+', 42]) {
  test(`unsupported preferred value ${preferred} never becomes a candidate or a confirmed assignment`, async () => {
    const f = await fixture();
    await finish(f, [opinion(12.001, { preferred, verdict: '<unknown>' })]);
    assert.match(f.el('.candidate-review-preferred').textContent, /llm.review.no.preference/);
    assert.match(f.el('.candidate-review-results').textContent, /llm.review.unknown/);
    assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
    f.close();
  });
}

test('partial responses keep every selected peak visible with an explicit missing-review state', async () => {
  const first = carbon(), second = { ...carbon(), peak_id: 'other', mass: 20, candidates: [] };
  const f = await fixture({ peaks: [first, second], selected: [first, second] });
  await finish(f, [opinion(), opinion(999)]);
  assert.equal(f.el('.candidate-review-results').querySelectorAll('.candidate-review-peak').length, 2);
  assert.match(f.el('.candidate-review-results').textContent, /llm.review.no.result/);
  assert.match(f.el('.candidate-review-evidence').textContent, /llm.review.no.candidates/);
  assert.doesNotMatch(f.el('.candidate-review-results').textContent, /999/);
  f.close();
});

test('legacy mass-only review is not assigned to either of two equal-mass peaks', async () => {
  const peaks = [carbon(), { ...carbon(), peak_id: 'duplicate' }];
  const f = await fixture({ peaks, selected: peaks });
  await finish(f, [opinion()]);
  assert.equal(f.el('.candidate-review-results').querySelectorAll('.candidate-review-preferred').length, 0);
  assert.equal(f.el('.candidate-review-results').textContent.match(/llm.review.duplicate/g).length, 2);
  f.close();
});

test('offline provider can be rechecked without discarding context or submitting work', async () => {
  const f = await fixture({ statuses: [{ server_running: false, model: '' }] });
  f.el('.candidate-review-desc').value = 'Silicon substrate';
  assert.equal(f.el('.candidate-review-submit').disabled, true);
  assert.match(f.el('.candidate-review-provider').textContent, /llm.offline/);
  await f.el('.candidate-review-submit').fire('click');
  assert.equal(f.creates.length, 0);
  await f.el('.candidate-review-refresh').fire('click');
  assert.equal(f.el('.candidate-review-submit').disabled, false);
  assert.match(f.el('.candidate-review-provider').textContent, /local-test-model/);
  assert.equal(f.el('.candidate-review-desc').value, 'Silicon substrate');
  f.close();
});

test('empty selection has an actionable message and cannot submit even with a model online', async () => {
  const f = await fixture({ selected: [] });
  assert.match(f.el('.candidate-review-evidence').textContent, /llm.review.select/);
  assert.equal(f.el('.candidate-review-submit').disabled, true);
  await f.el('.candidate-review-submit').fire('click');
  assert.equal(f.creates.length, 0);
  f.close();
});

for (const job of [
  { status: 'failed', error: 'No candidate reviews were returned. Please retry.' },
  { status: 'succeeded', result: { reviews: [] } },
  { status: 'failed', error: 'Model connection lost' },
  { status: 'cancelled', result: null },
  { status: 'succeeded', result: { stale: true } },
]) {
  test(`${job.status} ${job.error || JSON.stringify(job.result)} restores controls and supports retry`, async () => {
    const f = await fixture();
    f.el('.candidate-review-desc').value = 'Preserved sample description';
    const request = await start(f);
    request.watcher.resolve(job); await request.completion;
    assert.equal(f.el('.candidate-review-submit').disabled, false);
    assert.equal(f.el('.candidate-review-progress').hidden, true);
    assert.equal(f.el('.candidate-review-cancel').hidden, true);
    assert.equal(f.el('.candidate-review-results').hidden, true);
    assert.notEqual(f.el('.candidate-review-status').textContent, '');
    assert.equal(f.el('.candidate-review-desc').value, 'Preserved sample description');
    await finish(f, [opinion()]);
    assert.equal(f.creates.length, 2);
    assert.equal(f.el('.candidate-review-results').hidden, false);
    assert.equal(f.el('.candidate-review-status').textContent, '');
    assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
    f.close();
  });
}

test('POST and watcher failures are visible and do not erase context or deterministic data', async () => {
  const f = await fixture();
  f.el('.candidate-review-desc').value = 'Carbon';
  const creating = f.el('.candidate-review-submit').fire('click');
  f.creates[0].reject(new Error('POST connection failed')); await creating;
  assert.match(f.el('.candidate-review-status').textContent, /POST connection failed/);
  assert.equal(f.el('.candidate-review-submit').disabled, false);
  const request = await start(f);
  request.watcher.reject(new Error('Progress connection failed')); await request.completion;
  assert.match(f.el('.candidate-review-status').textContent, /Progress connection failed/);
  assert.equal(f.el('.candidate-review-desc').value, 'Carbon');
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
  f.close();
});

test('cancel during POST cancels its late job id, while a retry remains visible', async () => {
  const f = await fixture();
  const old = f.el('.candidate-review-submit').fire('click');
  await f.el('.candidate-review-cancel').fire('click');
  assert.equal(f.el('.candidate-review-submit').disabled, false);
  assert.match(f.el('.candidate-review-status').textContent, /llm.review.cancelled/);
  await finish(f, [opinion()]);
  const result = f.el('.candidate-review-results').textContent;
  f.creates[0].resolve({ job_id: 'late-cancelled' }); await old;
  assert.deepEqual(f.cancelled, ['late-cancelled']);
  assert.equal(f.watchers.length, 1);
  assert.equal(f.el('.candidate-review-results').textContent, result);
  f.close();
});

test('cancel a running review aborts watching and requests server cancellation', async () => {
  const f = await fixture();
  const request = await start(f);
  await f.el('.candidate-review-cancel').fire('click');
  await request.completion;
  assert.equal(request.watcher.options.signal.aborted, true);
  assert.deepEqual(f.cancelled, ['review-0']);
  assert.equal(f.el('.candidate-review-results').hidden, true);
  f.close();
});

for (const [name, invalidate] of [
  ['selection change', (f) => f.store.set({ selectedPeaks: [] })],
  ['primary selection change', (f) => f.store.set({ selectedPeak: null })],
  ['dataset open intent', (f) => f.store.set({ datasetRevision: 5 })],
  ['dataset change', (f) => f.store.set({ dataset: { ...f.store.dataset, name: 'other.raw' } })],
  ['annotation replacement', (f) => f.store.set({ annotation: { peaks: [carbon()] } })],
  ['loading', (f) => f.store.set({ loadingDataset: true })],
  ['view unmount', (f) => f.store.set({ view: 'spectrum' })],
  ['language remount', (f) => f.store.set({ langchange: 'en' })],
  ['explicit unmount', (f) => f.close()],
  ['modal replacement', (f) => { f.root.replaceChildren(); f.observers[0].callback(); }],
]) {
  test(`${name} invalidates a running review, even when transport ignores abort`, async () => {
    const f = await fixture({ ignoreAbort: true });
    const request = await start(f);
    invalidate(f);
    request.watcher.options.onProgress({ progress: 0.99, message: 'late update' });
    request.watcher.resolve({ status: 'succeeded', result: { reviews: [opinion()] } });
    await request.completion;
    assert.equal(f.root.children.length, 0);
    assert.equal(f.el('.candidate-review-results').children.length, 0);
    assert.deepEqual(f.cancelled, ['review-0']);
    assert.ok(f.observers[0].disconnected);
    assert.ok([...f.listeners.values()].every((callbacks) => callbacks.size === 0));
  });
}

test('late provider replies cannot enable controls after modal removal', async () => {
  const provider = deferred();
  const f = await fixture({ statuses: [provider] });
  const before = f.el('.candidate-review-provider').textContent;
  f.close();
  provider.resolve({ server_running: true, model: 'stale-model' }); await tick();
  assert.equal(f.providerCalls[0].signal.aborted, true);
  assert.equal(f.el('.candidate-review-provider').textContent, before);
  assert.equal(f.root.children.length, 0);
});

test('a new dialog has no stale results and detached old action buttons cannot act', async () => {
  const f = await fixture();
  await finish(f, [opinion()]);
  const locate = f.el('.candidate-review-locate'), edit = f.el('.candidate-review-edit');
  f.close();
  const closeNew = f.show(); await tick();
  await locate.fire('click'); await edit.fire('click');
  assert.equal(f.edits.length, 0);
  assert.equal(f.store.gotoMass, undefined);
  assert.equal(f.root.children[0].querySelector('.candidate-review-results').children.length, 0);
  assert.equal(f.root.children[0].querySelector('.candidate-review-results').hidden, true);
  closeNew();
});

test('editing sample context clears its previous opinion and invalidates retained action buttons', async () => {
  const f = await fixture();
  await finish(f, [opinion()]);
  const oldEdit = f.el('.candidate-review-edit');
  f.el('.candidate-review-desc').value = 'A different sample context';
  await f.el('.candidate-review-desc').fire('input');
  await oldEdit.fire('click');
  assert.equal(f.edits.length, 0);
  assert.equal(f.el('.candidate-review-results').children.length, 0);
  assert.equal(f.el('.candidate-review-results').hidden, true);
  assert.equal(f.el('.candidate-review-submit').disabled, false);
  f.close();
});

test('locate uses the observed peak mass and mounts spectrum before sending navigation', async () => {
  const f = await fixture();
  await finish(f, [opinion()]);
  await f.el('.candidate-review-locate').fire('click');
  assert.deepEqual(f.viewEvents, [{ view: 'spectrum' }, { gotoMass: 12.001 }]);
  assert.deepEqual(clone([f.store.annotation, f.store.spectrum]), f.original);
  assert.equal(f.edits.length, 0);
});
