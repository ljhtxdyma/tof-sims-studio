import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
Element.prototype.replaceChildren = function (...children) { this.children = []; children.forEach((child) => this.appendChild(child)); };
const contextPayload = { generation: 7, supported: true, n_cycles: 2, source: 'A.imzML', max_count: { pca: 2, kmeans: 4, mcr: 2 } };

async function fixture({ context = contextPayload, load = true } = {}) {
  const root = new Element(), requests = {}, cancelled = [], results = [], listeners = new Map(), documentEvents = new Map();
  const document = {
    activeElement: null, getElementById: () => root, createElement: (tag) => new Element(tag),
    addEventListener: (event, callback) => documentEvents.set(event, callback),
    removeEventListener: (event) => documentEvents.delete(event),
  };
  const store = {
    dataset: { generation: 7 }, datasetRevision: 1,
    on(topic, callback) { listeners.set(topic, callback); return () => listeners.delete(topic); },
    set(patch) { Object.assign(this, patch); for (const key of Object.keys(patch)) listeners.get(key)?.(this[key]); },
  };
  const api = {};
  for (const method of ['multivariateContext', 'multivariate', 'watchJob', 'multivariateResult']) {
    requests[method] = [];
    api[method] = (...args) => {
      const gate = deferred(); requests[method].push({ ...gate, args });
      const signal = method === 'watchJob' ? args[1]?.signal : args[0]?.signal;
      signal?.addEventListener('abort', () => gate.reject(new DOMException('Aborted', 'AbortError')), { once: true });
      return gate.promise;
    };
  }
  api.cancelJob = async (id) => { cancelled.push(id); };
  const observers = [];
  class Observer { constructor(callback) { this.callback = callback; observers.push(this); } observe() {} disconnect() {} }
  const sandbox = vm.createContext({ document, MutationObserver: Observer });
  const mocks = { '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key }, '../async-state.js': lifecycle };
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/multivariate-dialog.js', import.meta.url), 'utf8'), { context: sandbox });
  await module.link((specifier) => {
    const exports = mocks[specifier]; assert.ok(exports, specifier);
    return new vm.SyntheticModule(Object.keys(exports), function () { for (const [name, value] of Object.entries(exports)) this.setExport(name, value); }, { context: sandbox });
  });
  await module.evaluate();
  const dialog = module.namespace.showMultivariateDialog({ onResult: (result) => results.push(result) });
  const overlay = root.children[0];
  Object.defineProperty(overlay, 'isConnected', { get: () => root.children.includes(overlay) });
  if (load) { requests.multivariateContext[0].resolve(context); await tick(); }
  return { requests, cancelled, results, store, root, overlay, observers, documentEvents, dialog,
    el: (selector) => overlay.querySelector(selector),
    async submit() {
      const running = overlay.querySelector('.mv-run').fire('click');
      requests.multivariate.at(-1).resolve({ job_id: 'fit' }); await tick(); return { running };
    },
  };
}

test('context clamps counts per algorithm and sends explicit selected cycle without aborting POST', async () => {
  const f = await fixture();
  assert.equal(f.el('.mv-count').value, '2');
  f.el('.mv-algorithm').value = 'kmeans'; await f.el('.mv-algorithm').fire('change');
  f.el('.mv-count').value = '4'; f.el('.mv-cycle').value = '1';
  const { running } = await f.submit();
  assert.deepEqual(JSON.parse(JSON.stringify(f.requests.multivariate[0].args[0])), { generation: 7, algorithm: 'kmeans', count: 4, cycle: 1 });
  assert.equal(f.requests.multivariate[0].args[0].signal, undefined);
  f.requests.watchJob[0].resolve({ status: 'succeeded', result: { result_id: '7:1' } }); await tick();
  f.requests.multivariateResult[0].resolve({ generation: 7, result_id: '7:1', images: [] });
  await running;
  assert.equal(f.results.length, 1); assert.equal(f.root.children.length, 0);
});

test('closing pending submission cancels its late id and never publishes', async () => {
  const f = await fixture();
  const running = f.el('.mv-run').fire('click');
  f.dialog.close();
  f.requests.multivariate[0].resolve({ job_id: 'late' }); await running;
  assert.deepEqual(f.cancelled, ['late']); assert.equal(f.results.length, 0);
  assert.equal(f.documentEvents.size, 0); assert.equal(f.requests.watchJob.length, 0);
});

test('cancel during fit aborts observation, preserves parameters and enables retry', async () => {
  const f = await fixture(); const { running } = await f.submit();
  await f.el('.mv-cancel').fire('click'); await running;
  assert.deepEqual(f.cancelled, ['fit']); assert.equal(f.results.length, 0);
  assert.equal(f.el('.mv-count').value, '2'); assert.equal(f.el('.mv-run').disabled, false);
  const retry = await f.submit();
  f.requests.watchJob[1].resolve({ status: 'failed', error: 'retry failed' }); await retry.running;
  assert.equal(f.el('.mv-status').textContent, 'retry failed'); f.dialog.close();
});

test('dataset replacement cancels fit and prevents stale writes', async () => {
  const f = await fixture(); const { running } = await f.submit();
  f.store.set({ datasetRevision: 2, dataset: { generation: 8 } }); await running;
  assert.deepEqual(f.cancelled, ['fit']); assert.equal(f.root.children.length, 0);
  assert.equal(f.requests.multivariateResult.length, 0); assert.equal(f.results.length, 0);
});

test('failed fit keeps values and allows retry; a mismatched result id is rejected', async () => {
  const f = await fixture(); const first = await f.submit();
  f.requests.watchJob[0].resolve({ status: 'failed', error: 'no variation' }); await first.running;
  assert.equal(f.el('.mv-status').textContent, 'no variation'); assert.equal(f.el('.mv-run').disabled, false);
  const second = await f.submit();
  f.requests.watchJob[1].resolve({ status: 'succeeded', result: { result_id: '7:2' } }); await tick();
  f.requests.multivariateResult[0].resolve({ generation: 7, result_id: '7:3' }); await second.running;
  assert.equal(f.results.length, 0); assert.equal(f.el('.mv-status').textContent, 'mv.stale'); f.dialog.close();
});

test('failed context load can be retried and unsupported streamed data never submits', async () => {
  const f = await fixture({ load: false });
  f.requests.multivariateContext[0].reject(new Error('offline')); await tick();
  assert.equal(f.el('.mv-retry').hidden, false);
  const retry = f.el('.mv-retry').fire('click');
  f.requests.multivariateContext[1].resolve({ ...contextPayload, supported: false, reason: 'dense_required' }); await retry;
  assert.equal(f.el('.mv-status').textContent, 'mv.unsupported.dense_required');
  assert.equal(f.el('.mv-run').disabled, true);
  await f.el('.mv-run').fire('click'); assert.equal(f.requests.multivariate.length, 0); f.dialog.close();
});

test('invalid fractional inputs do not submit a job', async () => {
  const f = await fixture(); f.el('.mv-count').value = '1.5';
  await f.el('.mv-run').fire('click'); assert.equal(f.requests.multivariate.length, 0);
  assert.equal(f.el('.mv-status').textContent, 'mv.invalid'); f.dialog.close();
});

test('external modal removal closes observation and cancels the tracked job', async () => {
  const f = await fixture(); const { running } = await f.submit();
  f.root.replaceChildren(); f.observers[0].callback(); await running;
  assert.deepEqual(f.cancelled, ['fit']); assert.equal(f.documentEvents.size, 0);
});
