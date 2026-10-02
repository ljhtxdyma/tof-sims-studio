import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };

// Extend the shared DOM boundary only for this test process. The production
// dialog itself executes unchanged, including event handlers and disabled state.
Element.prototype.matches = function (selector) {
  if (selector.includes(':not(:disabled)')) {
    if (this.disabled) return false;
    selector = selector.replace(':not(:disabled)', '');
  }
  const tag = selector.match(/^[\w-]+/)?.[0];
  if (tag && tag !== this.tag) return false;
  for (const [, name] of selector.matchAll(/\.([\w-]+)/g)) if (!this.className.split(/\s+/).includes(name)) return false;
  for (const [, name, value] of selector.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)) {
    if (!(name in this.attrs) || (value !== undefined && this.attrs[name] !== value)) return false;
  }
  return true;
};
const originalQuery = Element.prototype.querySelectorAll;
Element.prototype.querySelectorAll = function (selector) {
  return [...new Set(selector.split(',').flatMap((part) => originalQuery.call(this, part.trim())))];
};
Element.prototype.replaceChildren = function (...children) { this.children = []; children.forEach((child) => this.appendChild(child)); };
Object.defineProperty(Element.prototype, 'classList', { get() { return { toggle() {}, add() {}, remove() {} }; } });

const references = [{ label: 'C+', observed_mass: 12, exact_mass: 12.001 }, { label: 'Al+', observed_mass: 27, exact_mass: 27.002 }];
const preview = { matched_locks: [], rms_before_ppm: 100, rms_residual_ppm: 1, correlation: 1, warnings: [], calibration_list: { references } };

async function fixture({ restore = false } = {}) {
  const root = new Element(), listeners = new Map(), events = [], requests = {}, cancelled = [];
  const documentEvents = new Map();
  const document = {
    activeElement: null,
    getElementById: () => root,
    createElement: (tag) => new Element(tag),
    addEventListener: (event, callback) => documentEvents.set(event, callback),
    removeEventListener: (event, callback) => { if (documentEvents.get(event) === callback) documentEvents.delete(event); },
  };
  Element.prototype.focus = function () { document.activeElement = this; };
  const store = {
    dataset: { name: 'A', generation: 7 }, datasetRevision: 1,
    on(topic, cb) { if (!listeners.has(topic)) listeners.set(topic, new Set()); listeners.get(topic).add(cb); return () => listeners.get(topic).delete(cb); },
    set(patch) { Object.assign(this, patch); for (const key of Object.keys(patch)) for (const cb of listeners.get(key) || []) cb(this[key]); },
  };
  const api = {};
  for (const method of ['calibration', 'previewCalibration', 'applyCalibration', 'resetCalibration', 'importCalibration', 'watchJob']) {
    requests[method] = [];
    api[method] = (...args) => {
      const gate = deferred(); requests[method].push({ ...gate, args });
      const signal = method === 'watchJob' ? args[1]?.signal : method === 'calibration' ? args[0]?.signal : args[1]?.signal;
      signal?.addEventListener('abort', () => gate.reject(new DOMException('Aborted', 'AbortError')), { once: true });
      return gate.promise;
    };
  }
  api.cancelJob = async (id) => { cancelled.push(id); };
  const observers = [];
  class Observer { constructor(callback) { this.callback = callback; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } }
  const context = vm.createContext({ document, window: { dispatchEvent: (event) => events.push(event.type) }, Event, URL, Blob, setTimeout, MutationObserver: Observer });
  const mocks = { '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key }, '../async-state.js': lifecycle };
  const mod = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/calibration-dialog.js', import.meta.url), 'utf8'), { context });
  await mod.link((specifier) => {
    const exports = mocks[specifier]; assert.ok(exports, specifier);
    return new vm.SyntheticModule(Object.keys(exports), function () { for (const [name, value] of Object.entries(exports)) this.setExport(name, value); }, { context });
  });
  await mod.evaluate(); mod.namespace.showCalibrationDialog();
  const overlay = root.children[0];
  Object.defineProperty(overlay, 'isConnected', { get: () => root.children.includes(overlay) });
  requests.calibration[0].resolve({ generation: 7, source: 'A.raw', references, can_restore: restore }); await tick();
  const el = (selector) => overlay.querySelector(selector);
  return {
    requests, events, cancelled, store, root, overlay, el, observers, documentEvents,
    async preview() { const work = el('[data-cal-preview]').fire('click'); requests.previewCalibration.at(-1).resolve(preview); await work; },
    close: () => overlay.fire('click'),
  };
}

test('manual apply closed before job-id response keeps POST alive, cancels id and reconciles terminal state', async () => {
  const f = await fixture(); await f.preview();
  const applying = f.el('[data-cal-apply]').fire('click');
  assert.equal(f.requests.applyCalibration[0].args[1]?.signal, undefined);
  await f.close();
  assert.equal(f.documentEvents.has('keydown'), false);
  f.requests.applyCalibration[0].resolve({ job_id: 'late' }); await tick();
  assert.deepEqual(f.cancelled, ['late']); assert.equal(f.requests.watchJob.length, 1);
  assert.equal(f.requests.watchJob[0].args[1]?.signal, undefined);
  f.requests.watchJob[0].resolve({ status: 'succeeded', result: { generation: 8 } }); await applying;
  assert.deepEqual(f.events, ['tss:calibrationchange']); assert.equal(f.root.children.length, 0);
});

test('manual apply closed while watching cancels and reconciles a job that already committed', async () => {
  const f = await fixture(); await f.preview();
  const applying = f.el('[data-cal-apply]').fire('click');
  f.requests.applyCalibration[0].resolve({ job_id: 'known' }); await tick();
  await f.close(); await tick();
  assert.deepEqual(f.cancelled, ['known']); assert.equal(f.requests.watchJob.length, 2);
  f.requests.watchJob[1].resolve({ status: 'succeeded', result: { generation: 8 } });
  await applying; await tick();
  assert.deepEqual(f.events, ['tss:calibrationchange']);
});

test('late calibration reconciliation cannot refresh or modify another dataset', async () => {
  const f = await fixture(); await f.preview();
  const applying = f.el('[data-cal-apply]').fire('click');
  f.store.set({ datasetRevision: 2, dataset: { name: 'B' } });
  f.requests.applyCalibration[0].resolve({ job_id: 'old-sample' }); await tick();
  f.requests.watchJob[0].resolve({ status: 'cancelled' }); await applying;
  assert.deepEqual(f.cancelled, ['old-sample']); assert.deepEqual(f.events, []);
  assert.equal(f.store.dataset.name, 'B');
});

test('restore response arriving after close still refreshes the same dataset', async () => {
  const f = await fixture({ restore: true });
  const restoring = f.el('[data-cal-reset]').fire('click');
  assert.equal(f.requests.resetCalibration[0].args[1]?.signal, undefined);
  await f.close(); f.requests.resetCalibration[0].resolve({ generation: 8 }); await restoring;
  assert.deepEqual(f.events, ['tss:calibrationchange']);
});

test('restore response cannot refresh a replacement dataset', async () => {
  const f = await fixture({ restore: true });
  const restoring = f.el('[data-cal-reset]').fire('click');
  f.store.set({ datasetRevision: 2, dataset: { name: 'B' } });
  f.requests.resetCalibration[0].resolve({ generation: 8 }); await restoring;
  assert.deepEqual(f.events, []);
});

test('manual watch failure keeps retry disabled until cancellation and reconciliation finish', async () => {
  const f = await fixture(); await f.preview();
  const applying = f.el('[data-cal-apply]').fire('click');
  f.requests.applyCalibration[0].resolve({ job_id: 'recover' }); await tick();
  f.requests.watchJob[0].reject(new Error('network lost')); await tick();
  assert.deepEqual(f.cancelled, ['recover']);
  assert.equal(f.el('[data-cal-apply]').disabled, true);
  f.requests.watchJob[1].resolve({ status: 'cancelled' }); await applying; await tick();
  assert.deepEqual(f.events, ['tss:calibrationchange']);
  await f.close();
});

test('preview failure preserves entered references and allows a successful retry', async () => {
  const f = await fixture();
  const previewing = f.el('[data-cal-preview]').fire('click');
  f.requests.previewCalibration[0].reject(new Error('bad fit')); await previewing;
  assert.equal(f.el('.cal-status').textContent, 'bad fit');
  assert.equal(f.el('[data-cal-preview]').disabled, false);
  assert.equal(f.el('[data-cal-apply]').disabled, true);
  assert.equal(f.el('.cal-rows').children.length, 2);
  await f.preview();
  assert.equal(f.el('[data-cal-apply]').disabled, false);
  await f.close();
});

test('replacing the calibration modal closes its lifetime and removes the focus trap', async () => {
  const f = await fixture(); await f.preview();
  const applying = f.el('[data-cal-apply]').fire('click');
  f.root.replaceChildren(new Element());
  f.observers[0].callback();
  assert.equal(f.documentEvents.has('keydown'), false);
  assert.ok(f.observers[0].disconnected);
  f.requests.applyCalibration[0].resolve({ job_id: 'replaced-modal' }); await tick();
  assert.deepEqual(f.cancelled, ['replaced-modal']);
  f.requests.watchJob[0].resolve({ status: 'cancelled' }); await applying;
});
