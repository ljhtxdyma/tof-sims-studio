import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const dialogs = [
  ['calibration', 'showCalibrationDialog', '[data-cal-close]'],
  ['multivariate', 'showMultivariateDialog', '.mv-close'],
  ['spectral-tools', 'showSpectralToolsDialog', '.st-close'],
  ['subspectra', 'showSubspectraDialog', '.subs-close'],
  ['candidate-review', 'showCandidateReviewDialog', '.candidate-review-close'],
];

async function fixture(name, exportName) {
  const document = { body: new Element('body'), activeElement: null };
  Element.prototype.matches = function (selectors) {
    return selectors.split(',').some((selector) => {
      const tag = selector.match(/^[\w-]+/)?.[0];
      if (tag && tag !== this.tag) return false;
      const base = selector.replace(/\[[^\]]*\]/g, '');
      if ([...base.matchAll(/\.([\w-]+)/g)].some(([, cls]) => !this.className.split(/\s+/).includes(cls))) return false;
      return [...selector.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)]
        .every(([, key, value]) => value === undefined ? key in this.attrs : this.attrs[key] === value);
    });
  };
  Element.prototype.setAttribute = function (key, value) { this.attrs[key] = String(value); };
  Element.prototype.contains = function (target) { return this === target || this.children.some((child) => child.contains(target)); };
  Element.prototype.closest = function (selector) { return this.matches(selector) ? this : this.parent?.closest(selector) || null; };
  Element.prototype.replaceChildren = function (...children) {
    this.children.forEach((child) => { child.parent = null; });
    this.children = []; children.forEach((child) => this.appendChild(child));
  };
  Element.prototype.focus = function () { document.activeElement = this; };
  Object.defineProperties(Element.prototype, {
    isConnected: { configurable: true, get() { return document.body.contains(this); } },
    classList: { configurable: true, get() { return { toggle() {}, add() {}, remove() {} }; } },
  });
  document.createElement = (tag) => new Element(tag);
  document.getElementById = (id) => document.body.querySelector(`[id="${id}"]`);
  const documentEvents = new Map();
  document.addEventListener = (event, callback) => documentEvents.set(event, callback);
  document.removeEventListener = (event, callback) => {
    if (documentEvents.get(event) === callback) documentEvents.delete(event);
  };
  const launcher = document.body.appendChild(new Element('button'));
  const root = document.body.appendChild(new Element('div', { id: 'modal-root' }));
  launcher.focus();
  const listeners = new Map(), requests = [], observers = [];
  const store = {
    dataset: { name: 'sample.raw', generation: 7, analysis_supported: true },
    datasetRevision: 1, loadingDataset: false, view: 'spectrum',
    annotation: { peaks: [] }, selectedPeak: null, selectedPeaks: [], spectrum: null,
    on(topic, callback) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic).add(callback); return () => listeners.get(topic).delete(callback);
    },
  };
  const api = {};
  for (const method of ['calibration', 'multivariateContext', 'spectralToolsContext', 'subspectraContext', 'llmStatus']) {
    api[method] = (options = {}) => new Promise((resolve, reject) => {
      requests.push({ method, options, resolve });
      options.signal?.addEventListener('abort', () => reject(lifecycle.abortError()), { once: true });
    });
  }
  class Observer {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe() {} disconnect() { this.disconnected = true; }
  }
  const context = vm.createContext({ document, MutationObserver: Observer, Event, URL, Blob, setTimeout,
    window: { dispatchEvent() {} } });
  const module = new vm.SourceTextModule(await readFile(new URL(`../../tof_sims_studio/web/js/components/${name}-dialog.js`, import.meta.url), 'utf8'), { context });
  const mocks = { '../async-state.js': lifecycle, '../api.js': { api }, '../store.js': { store },
    '../i18n.js': { t: (key) => key }, './spectrum-chart.js': { SpectrumChart: class {} } };
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () {
      for (const [key, value] of Object.entries(values)) this.setExport(key, value);
    }, { context });
  });
  await module.evaluate();
  module.namespace[exportName]();
  return { document, documentEvents, root, launcher, listeners, requests, observers, overlay: root.children[0] };
}

async function click(target) {
  const event = { target };
  for (let element = target; element; element = element.parent) {
    for (const callback of element.listeners.get('click') || []) await callback(event);
  }
  await tick();
}

for (const [name, exportName, closeSelector] of dialogs) {
  test(`${name} normal close returns focus and releases owned requests/listeners`, async () => {
    const f = await fixture(name, exportName);
    await click(f.overlay.querySelector(closeSelector));
    assert.equal(f.root.children.length, 0);
    assert.equal(f.document.activeElement, f.launcher);
    assert.ok(f.observers[0].disconnected);
    assert.ok(f.requests[0].options.signal.aborted);
    assert.equal(f.documentEvents.size, 0);
    assert.ok([...f.listeners.values()].every((callbacks) => callbacks.size === 0));
  });

  test(`${name} replaced modal observer releases work without stealing replacement input focus`, async () => {
    const f = await fixture(name, exportName);
    const replacement = f.document.createElement('div');
    const input = replacement.appendChild(f.document.createElement('input'));
    f.root.replaceChildren(replacement); input.focus();
    // Native MutationObserver delivers removal after the replacement focuses.
    f.observers[0].callback(); await tick();
    assert.equal(f.document.activeElement, input);
    assert.equal(f.root.children[0], replacement);
    assert.ok(f.observers[0].disconnected);
    assert.ok(f.requests[0].options.signal.aborted);
    assert.equal(f.documentEvents.size, 0);
    assert.ok([...f.listeners.values()].every((callbacks) => callbacks.size === 0));
  });
}
