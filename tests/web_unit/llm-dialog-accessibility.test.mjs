import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => {
  let resolve;
  const promise = new Promise((yes) => { resolve = yes; });
  return { promise, resolve };
};

function makeDocument() {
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
  Element.prototype.contains = function (target) { return this === target || this.children.some((child) => child.contains(target)); };
  Element.prototype.closest = function (selector) { return this.matches(selector) ? this : this.parent?.closest(selector) || null; };
  Element.prototype.focus = function () { document.activeElement = this; };
  Object.defineProperties(Element.prototype, {
    isConnected: { configurable: true, get() { return document.body.contains(this); } },
    disabled: { configurable: true, get() { return 'disabled' in this.attrs; }, set(value) { if (value) this.attrs.disabled = ''; else delete this.attrs.disabled; } },
    offsetParent: { configurable: true, get() { return this.hidden || this.parent?.offsetParent === null ? null : this.parent || document.body; } },
  });
  document.createElement = (tag) => new Element(tag);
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

async function fixture() {
  const document = makeDocument();
  const launcher = document.body.appendChild(new Element('button'));
  const root = document.body.appendChild(new Element('div', { id: 'modal-root' }));
  launcher.focus();
  const listeners = new Map(), observers = [], creates = [], watchers = [], cancelled = [];
  const store = {
    dataset: { name: 'sample.raw', instrument: 'PHI', polarity: 'positive', n_cycles: 3,
      is_depth_profile: true, mass_range_amu: [0, 100] }, datasetRevision: 1,
    on(topic, callback) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic).add(callback); return () => listeners.get(topic).delete(callback);
    },
  };
  const api = {
    llmSuggest: () => { const request = deferred(); creates.push(request); return request.promise; },
    watchJob: (id, options) => { const request = { id, options, ...deferred() }; watchers.push(request); return request.promise; },
    cancelJob: async (id) => cancelled.push(id),
  };
  class Observer {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe() {} disconnect() { this.disconnected = true; }
  }
  const context = vm.createContext({ document, MutationObserver: Observer });
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/llm-dialog.js', import.meta.url), 'utf8'), { context });
  const mocks = { '../async-state.js': lifecycle, '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key } };
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () {
      for (const [key, value] of Object.entries(values)) this.setExport(key, value);
    }, { context });
  });
  await module.evaluate();
  const close = module.namespace.showLlmDialog();
  const overlay = root.children[0];
  return { document, launcher, root, overlay, close, creates, watchers, cancelled, observers, listeners,
    el: (selector) => overlay.querySelector(selector) };
}

test('AI suggestion modal has a name, associated description label and live progress', async () => {
  const f = await fixture();
  const dialog = f.el('.modal');
  assert.equal(dialog.attrs.role, 'dialog');
  assert.equal(dialog.attrs['aria-modal'], 'true');
  assert.equal(f.el(`[id="${dialog.attrs['aria-labelledby']}"]`).textContent, 'llm.title');
  assert.equal(f.el('label').attrs.for, f.el('.llm-desc').attrs.id);
  assert.equal(f.el('.llm-status').attrs.role, 'status');
  assert.equal(f.el('.llm-status').attrs['aria-live'], 'polite');
  assert.equal(f.document.activeElement, f.el('.llm-desc'));
  f.close();
});

test('AI suggestion Tab wraps enabled visible controls including dynamically returned actions', async () => {
  const f = await fixture();
  const close = f.el('[data-close]'), generate = f.el('.llm-go');
  generate.focus();
  assert.equal((await dispatch(generate, 'keydown', { key: 'Tab' })).defaultPrevented, true);
  assert.equal(f.document.activeElement, close);
  await dispatch(close, 'keydown', { key: 'Tab', shiftKey: true });
  assert.equal(f.document.activeElement, generate);
  const result = f.el('.llm-result');
  const visible = result.appendChild(new Element('button'));
  const disabled = result.appendChild(new Element('button', { disabled: '' }));
  const hiddenParent = result.appendChild(new Element('div', { hidden: '' }));
  hiddenParent.appendChild(new Element('button'));
  close.focus(); await dispatch(close, 'keydown', { key: 'Tab', shiftKey: true });
  assert.equal(f.document.activeElement, visible);
  assert.notEqual(f.document.activeElement, disabled);
  await dispatch(visible, 'keydown', { key: 'Tab' });
  assert.equal(f.document.activeElement, close);
  f.close();
});

test('Escape closes once, restores its launcher and never reaches background shortcuts', async () => {
  const f = await fixture();
  let backgroundKeys = 0;
  f.document.body.addEventListener('keydown', () => backgroundKeys++);
  const event = await dispatch(f.el('.llm-desc'), 'keydown', { key: 'Escape' });
  assert.equal(event.defaultPrevented, true);
  assert.equal(event.stopped, true);
  assert.equal(backgroundKeys, 0);
  assert.equal(f.root.children.length, 0);
  assert.equal(f.document.activeElement, f.launcher);
  assert.ok(f.observers[0].disconnected);
  assert.equal(f.listeners.get('datasetRevision').size, 0);
  const next = f.root.appendChild(new Element('button')); next.focus();
  f.close(); f.observers[0].callback();
  assert.equal(f.document.activeElement, next);
});

test('a replaced AI modal cannot steal focus from the replacement', async () => {
  const f = await fixture();
  f.root.innerHTML = '';
  const next = f.root.appendChild(new Element('div'));
  const input = next.appendChild(new Element('textarea')); input.focus();
  f.observers[0].callback();
  assert.equal(f.document.activeElement, input);
  assert.ok(f.observers[0].disconnected);
  assert.equal(f.listeners.get('datasetRevision').size, 0);
});

for (const afterSubmission of [false, true]) {
  test(`Escape ${afterSubmission ? 'during inference' : 'during submission'} cancels its job and discards late output`, async () => {
    const f = await fixture();
    const pending = dispatch(f.el('.llm-go'), 'click');
    if (afterSubmission) { f.creates[0].resolve({ job_id: 'owned' }); await tick(); }
    await dispatch(f.el('.llm-desc'), 'keydown', { key: 'Escape' });
    if (afterSubmission) {
      assert.equal(f.watchers[0].options.signal.aborted, true);
      f.watchers[0].resolve({ status: 'succeeded', result: { species: [{ ion: 'C+', verified_mz: 12 }] } });
    } else f.creates[0].resolve({ job_id: 'owned' });
    await pending; await tick();
    assert.deepEqual(f.cancelled, ['owned']);
    assert.equal(f.watchers.length, afterSubmission ? 1 : 0);
    assert.equal(f.root.children.length, 0);
    assert.equal(f.el('.llm-locate'), null);
    assert.equal(f.document.activeElement, f.launcher);
  });
}
