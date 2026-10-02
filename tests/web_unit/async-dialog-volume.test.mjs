import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFile } from 'node:fs/promises';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import * as volumeCamera from '../../tof_sims_studio/web/js/components/volume-camera.js';
import { RenderQueue } from '../../tof_sims_studio/web/js/components/render-queue.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((r) => setImmediate(r));
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
function makeStore() {
  const listeners = new Map();
  return {
    dataset: { name: 'A', is_depth_profile: true, mass_range_amu: [1, 100] }, datasetRevision: 1, selectedPeak: null, peakHistory: [],
    on(topic, cb) { if (!listeners.has(topic)) listeners.set(topic, new Set()); listeners.get(topic).add(cb); return () => listeners.get(topic).delete(cb); },
    set(patch) { Object.assign(this, patch); for (const key of Object.keys(patch)) for (const cb of listeners.get(key) || []) cb(this[key]); },
  };
}
async function loadModule(file, context, mocks) {
  const mod = new vm.SourceTextModule(await readFile(new URL(`../../tof_sims_studio/web/js/${file}`, import.meta.url), 'utf8'), { context });
  await mod.link((path) => {
    const exports = mocks[path]; assert.ok(exports, path);
    return new vm.SyntheticModule(Object.keys(exports), function () { for (const [k, v] of Object.entries(exports)) this.setExport(k, v); }, { context });
  });
  await mod.evaluate(); return mod.namespace;
}

async function dialogFixture() {
  const root = new Element(), store = makeStore(), creates = [], watchers = [], cancelled = [], observers = [];
  const document = {
    getElementById: () => root,
    createElement(tag) {
      const el = new Element(tag);
      Object.defineProperty(el, 'isConnected', { get: () => root.children.includes(el) });
      return el;
    },
  };
  class Observer { constructor(fn) { this.callback = fn; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } }
  const api = {
    llmSuggest: () => { const gate = deferred(); creates.push(gate); return gate.promise; },
    watchJob: (id, options) => { const gate = deferred(); watchers.push({ id, options, ...gate }); return gate.promise; },
    cancelJob: async (id) => cancelled.push(id),
  };
  const context = vm.createContext({ document, MutationObserver: Observer });
  const module = await loadModule('components/llm-dialog.js', context, {
    '../async-state.js': lifecycle, '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key },
  });
  module.showLlmDialog();
  const overlay = root.children[0];
  return { root, store, creates, watchers, cancelled, observers, overlay, el: (s) => overlay.querySelector(s) };
}

test('LLM dialog closed during creation cancels the late id and never renders it', async () => {
  const f = await dialogFixture();
  f.el('.llm-desc').value = 'sample';
  const generating = f.el('.llm-go').fire('click');
  await f.overlay.fire('click');
  f.creates[0].resolve({ job_id: 'late' }); await generating;
  assert.deepEqual(f.cancelled, ['late']); assert.equal(f.watchers.length, 0);
  assert.equal(f.root.children.length, 0); assert.ok(f.observers[0].disconnected);
});

test('LLM stale result buttons cannot issue commands to another dataset', async () => {
  const f = await dialogFixture();
  f.el('.llm-desc').value = 'sample';
  const generating = f.el('.llm-go').fire('click');
  f.creates[0].resolve({ job_id: 'llm' }); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: { species: [{ ion: 'C+', verified_mz: 12, llm_mz: 12 }] } });
  await generating;
  const oldLocate = f.el('.llm-locate'), oldDepth = f.el('.llm-apply-depth');
  f.store.set({ datasetRevision: 2, dataset: { name: 'B', is_depth_profile: true } });
  await oldLocate.fire('click'); await oldDepth.fire('click');
  assert.equal(f.store.gotoMass, undefined); assert.equal(f.store.llmWindows, undefined);
  assert.equal(f.root.children.length, 0);
});

test('LLM cancelled task restores controls without attempting to render an empty result', async () => {
  const f = await dialogFixture();
  const generating = f.el('.llm-go').fire('click');
  f.creates[0].resolve({ job_id: 'llm' }); await tick();
  f.watchers[0].resolve({ status: 'cancelled', result: null }); await generating;
  assert.equal(f.el('.llm-status').textContent, 'job.cancelled');
  assert.equal(f.el('.llm-go').disabled, false); assert.equal(f.el('.llm-spin').hidden, true);
  await f.overlay.fire('click');
});

async function volumeFixture({ webgl = true, shaderCompile = true, selectedPeak = null, raf = false, translate = (key) => key } = {}) {
  const store = makeStore(), creates = [], watchers = [], payloads = [], cancelled = [], uploads = [], observers = [], resources = [], uniforms = {}, shaders = [];
  const frames = new Map(), syncs = [];
  let time = 0, frameId = 0;
  const requestFrame = (callback) => { frames.set(++frameId, callback); return frameId; };
  const cancelFrame = (id) => frames.delete(id);
  const html = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
  const decorate = (el) => {
    if (!raf || el.frameBoundary) return el;
    el.frameBoundary = true;
    el.setAttribute = (name, value) => { el.attrs[name] = String(value); };
    el.getAttribute = (name) => el.attrs[name] ?? null;
    el.removeAttribute = (name) => { delete el.attrs[name]; };
    el.classList = { toggle(name, force) {
      const classes = new Set(el.className.split(/\s+/).filter(Boolean));
      if (force ?? !classes.has(name)) classes.add(name); else classes.delete(name);
      el.className = [...classes].join(' ');
    } };
    Object.defineProperty(el, 'innerHTML', { get() { return html.get.call(this); }, set(value) {
      html.set.call(this, value); this.children.forEach(decorate);
    } });
    el.children.forEach(decorate); return el;
  };
  store.selectedPeak = selectedPeak;
  const gl = new Proxy({
    texImage3D: (...args) => uploads.push(args),
    getShaderParameter: () => shaderCompile, getProgramParameter: () => true,
    getShaderInfoLog: () => 'probe compile error',
    getAttribLocation: () => 0, getUniformLocation: (_, name) => name,
    shaderSource: (_, source) => shaders.push(source),
    uniform1f: (name, value) => { uniforms[name] = value; },
    uniform2fv: (name, value) => { uniforms[name] = Array.from(value); },
    uniform3fv: (name, value) => { uniforms[name] = Array.from(value); },
    uniformMatrix4fv: (name, _, value) => { uniforms[name] = Array.from(value); },
    createShader: () => { const resource = { kind: 'shader' }; resources.push(resource); return resource; },
    deleteShader: (resource) => { resource.deleted = true; },
    createProgram: () => { const resource = { kind: 'program' }; resources.push(resource); return resource; },
    deleteProgram: (resource) => { resource.deleted = true; },
    createBuffer: () => { const resource = { kind: 'buffer' }; resources.push(resource); return resource; },
    deleteBuffer: (resource) => { resource.deleted = true; },
    createTexture: () => { const resource = {}; resources.push(resource); return resource; },
    deleteTexture: (resource) => { resource.deleted = true; },
    ALREADY_SIGNALED: 37146, TIMEOUT_EXPIRED: 37147, CONDITION_SATISFIED: 37148, WAIT_FAILED: 37149,
    isContextLost: () => false,
    fenceSync: () => { const sync = { done: false, failed: false, disposed: false }; syncs.push(sync); return sync; },
    clientWaitSync: (sync) => sync.failed ? 37149 : sync.done ? 37146 : 37147,
    deleteSync: (sync) => { sync.disposed = true; },
  }, { get(target, key) { return target[key] || (() => ({})); } });
  const document = { activeElement: null, createElement(tag) {
    const el = decorate(new Element(tag));
    el.getContext = () => webgl ? gl : null;
    el.focus = () => { document.activeElement = el; };
    return el;
  } };
  const api = {
    volume: (mass, lo, hi) => { const gate = deferred(); creates.push({ mass, lo, hi, ...gate }); return gate.promise; },
    watchJob: (id, options) => { const gate = deferred(); watchers.push({ id, options, ...gate }); return gate.promise; },
    volumePayload: () => { const gate = deferred(); payloads.push(gate); return gate.promise; },
    cancelJob: async (id) => cancelled.push(id),
  };
  class Observer { constructor(callback) { this.callback = callback; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } }
  class ControlledRenderQueue extends RenderQueue {
    constructor(options) { super({ ...options, requestFrame, cancelFrame, now: () => time }); }
  }
  const context = vm.createContext({ document, window: { devicePixelRatio: 1 }, ResizeObserver: Observer, atob,
    ...(raf ? { requestAnimationFrame: requestFrame, cancelAnimationFrame: cancelFrame } : {}) });
  const view = await loadModule('views/volume.js', context, {
    '../async-state.js': lifecycle, '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: translate },
    '../components/ion-image.js': { COLORMAPS: { inferno: [[0, 0, 0], [255, 255, 255]], gray: [[0, 0, 0], [255, 255, 255]] } },
    '../components/volume-camera.js': volumeCamera,
    '../components/render-queue.js': { RenderQueue: raf ? ControlledRenderQueue : RenderQueue },
    './peaks.js': { integrationWindow: (p) => [p.lo, p.hi] },
  });
  const container = new Element(); view.mount(container);
  // The DOM boundary handles descendant selectors needed by the production renderer.
  const element = container.children[0]; const query = element.querySelector.bind(element);
  element.querySelector = (selector) => selector === '.vol-box canvas' ? query('.vol-box').querySelector('canvas') : query(selector);
  const feedback = raf ? await loadModule('components/job-feedback.js', context, {
    '../async-state.js': lifecycle, '../i18n.js': { t: translate },
  }) : null;
  return { store, creates, watchers, payloads, cancelled, uploads, observers, resources, uniforms, shaders, view, container, document, gl, frames, syncs,
    frame(milliseconds = 16) { time += milliseconds; const callbacks = [...frames.values()]; frames.clear(); callbacks.forEach((callback) => callback()); },
    mountFeedback() { const host = document.createElement('div'); const controller = feedback.mountJobFeedback(host,
      { translate, schedule: () => 1, unschedule() {} }); return { host, ...controller }; },
    el: (selector) => selector === '.vol-box canvas' ? container.children[0].querySelector('.vol-box').querySelector('canvas') : container.children[0].querySelector(selector) };
}
const payload = (mass) => ({ mass, shape: [1, 1, 1], data_b64: 'AQAAAA==' });

for (const terminal of [{ status: 'cancelled', result: null }, { status: 'succeeded', result: { stale: true } }]) {
  test(`3D ${terminal.status} without usable data offers explicit retry, preserves focus and does not duplicate the build`, async () => {
    const f = await volumeFixture({ selectedPeak: { mass: 20, lo: 19, hi: 21 } });
    try {
      f.creates[0].resolve({ job_id: 'cancelled-volume' }); await tick();
      f.watchers[0].resolve(terminal); await tick();
      assert.equal(f.el('.vol-box').dataset.phase, 'cancelled');
      assert.equal(f.el('.vol-retry').hidden, false);
      assert.equal(f.payloads.length, 0);
      f.document.activeElement = f.el('.vol-retry');
      await f.el('.vol-retry').fire('click'); await f.el('.vol-retry').fire('click');
      assert.equal(f.document.activeElement, f.el('.vol-box canvas'));
      assert.equal(f.creates.length, 2);
      assert.equal(f.creates[1].lo, 19); assert.equal(f.creates[1].hi, 21);
      assert.equal(f.el('.vol-retry').hidden, true);
      f.creates[1].resolve({ job_id: 'retried-volume' }); await tick();
      f.watchers[1].resolve({ status: 'succeeded', result: {} }); await tick();
      f.payloads[0].resolve(volumePayload([2, 1, 1], [5, 7])); await tick();
      assert.equal(f.el('.vol-box').dataset.phase, 'done');
      assert.equal(f.el('.vol-box').dataset.totalCounts, '12');
      assert.equal(f.uploads.length, 1);
    } finally { f.view.unmount(); }
  });
}

test('3D detached retry cannot change a newly mounted failed view or steal its focus', async () => {
  const f = await volumeFixture();
  try {
    f.creates[0].resolve({ job_id: 'old' }); await tick();
    f.watchers[0].resolve({ status: 'cancelled' }); await tick();
    const oldRetry = f.el('.vol-retry');
    f.view.unmount(); f.view.mount(f.container);
    f.creates[1].resolve({ job_id: 'new' }); await tick();
    f.watchers[1].resolve({ status: 'failed', error: 'new failure' }); await tick();
    f.document.activeElement = f.el('.vol-resolution');
    await oldRetry.fire('click');
    assert.equal(f.creates.length, 2);
    assert.equal(f.document.activeElement, f.el('.vol-resolution'));
    await f.el('.vol-retry').fire('click');
    assert.equal(f.creates.length, 3);
  } finally { f.view.unmount(); }
});

test('3D latest selected integration window wins over an already-running build', async () => {
  const f = await volumeFixture();
  f.creates[0].resolve({ job_id: 'old' }); await tick();
  f.store.set({ selectedPeak: { mass: 20, lo: 19.9, hi: 20.1 } });
  f.creates[1].resolve({ job_id: 'new' }); await tick();
  f.watchers[1].resolve({ status: 'succeeded', result: {} }); await tick();
  f.payloads[0].resolve(payload(20)); await tick();
  f.watchers[0].options.onProgress({ message: 'stale', progress: 0.5 });
  f.watchers[0].resolve({ status: 'succeeded', result: {} }); await tick();
  assert.equal(f.payloads.length, 1); assert.equal(f.uploads.length, 1);
  assert.match(f.el('.vol-status').textContent, /20.000/);
  assert.ok(f.cancelled.includes('old'));
  // Same center with a different integration width must build anew.
  f.store.set({ selectedPeak: { mass: 20, lo: 19.8, hi: 20.2 } });
  assert.equal(f.creates.length, 3);
  f.view.unmount(); f.creates[2].resolve({ job_id: 'after-unmount' }); await tick();
  assert.ok(f.cancelled.includes('after-unmount'));
});

test('3D payload arriving after dataset replacement or unmount cannot upload GPU data', async () => {
  const f = await volumeFixture();
  f.creates[0].resolve({ job_id: 'first' }); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: {} }); await tick();
  f.store.set({ datasetRevision: 2, dataset: { name: 'B', is_depth_profile: true, mass_range_amu: [1, 50] } });
  f.payloads[0].resolve(payload(10)); await tick();
  assert.equal(f.uploads.length, 0);
  f.creates[1].resolve({ job_id: 'second' }); await tick();
  f.watchers[1].resolve({ status: 'succeeded', result: {} }); await tick();
  f.view.unmount(); f.payloads[1].resolve(payload(30)); await tick();
  assert.equal(f.uploads.length, 0); assert.ok(f.observers[0].disconnected);
  assert.ok(f.resources.every((r) => r.deleted));
});

async function completeVolume(f, data = payload(20)) {
  f.creates[0].resolve({ job_id: 'volume' }); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: {} }); await tick();
  f.payloads[0].resolve(data); await tick();
}

function volumePayload(shape, counts, cycles = undefined) {
  const bytes = Buffer.alloc(counts.length * 4);
  counts.forEach((v, i) => bytes.writeUInt32LE(v, i * 4));
  return { mass: 20, shape, data_b64: bytes.toString('base64'), cycle_indices: cycles };
}

test('3D uploads raw counts, labels sampled cycles and does not erase a one-count voxel', async () => {
  const f = await volumeFixture();
  const data = volumePayload([2, 1, 2], [1, 2000, 0, 4], [1, 409]);
  const before = JSON.stringify(data);
  await completeVolume(f, data);
  assert.deepEqual(Array.from(f.uploads[0].at(-1)), [1, 2000, 0, 4]);
  assert.equal(f.el('.vol-box').dataset.totalCounts, '2005');
  assert.equal(f.el('.vol-box').dataset.maxVoxel, '2000');
  assert.equal(f.el('.vol-box').dataset.axisUnits, 'pixel,pixel,sampled cycle');
  assert.match(f.el('.vol-dimensions').textContent, /2 3d.sampled.cycles/);
  assert.match(f.el('.vol-counts').textContent, /1–409/);
  assert.equal(JSON.stringify(data), before);
  f.view.unmount();
});

test('3D controls only affect GPU transfer parameters and retain the immutable payload', async () => {
  const f = await volumeFixture(); await completeVolume(f, volumePayload([2, 1, 1], [1, 2000]));
  f.el('.vol-contrast-min').value = '2'; f.el('.vol-contrast-max').value = '1500';
  await f.el('.vol-contrast-max').fire('change');
  assert.deepEqual(f.uniforms.uContrast, [2, 1500]);
  f.el('.vol-contrast-min').value = '2000'; await f.el('.vol-contrast-min').fire('change');
  assert.deepEqual(f.uniforms.uContrast, [2, 1500]);
  assert.equal(f.el('.vol-control-error').textContent, '3d.contrast.invalid');
  f.el('.vol-contrast-max').value = '1e300'; await f.el('.vol-contrast-max').fire('change');
  assert.deepEqual(f.uniforms.uContrast, [2, 1500]);
  await f.el('.vol-contrast-reset').fire('click'); assert.deepEqual(f.uniforms.uContrast, [0, 2000]);
  f.el('.vol-gamma').value = '1.2'; await f.el('.vol-gamma').fire('input'); assert.equal(f.uniforms.uGamma, 1.2);
  f.el('.vol-opacity').value = '55'; await f.el('.vol-opacity').fire('input'); assert.equal(f.uniforms.uOpacity, 0.55);
  assert.equal(f.uploads.length, 1); assert.equal(f.creates.length, 1);
  assert.equal(f.el('.ctl-thr').disabled, true);
  const iso = f.el('input[name="vol-mode"][value="1"]'); await iso.fire('change');
  assert.equal(f.el('.ctl-thr').disabled, false); assert.equal(f.uniforms.uThreshold, 500);
  f.view.unmount();
});

test('binary ion volume opens with gamma headroom and explains full-range saturation', async () => {
  const f = await volumeFixture();
  const data = volumePayload([2, 1, 2], [0, 1, 1, 0]);
  const before = JSON.stringify(data);
  await completeVolume(f, data);
  assert.deepEqual(f.uniforms.uContrast, [0, 2]);
  assert.equal(f.el('.vol-transfer-note').hidden, false);
  assert.equal(f.el('.vol-transfer-note').textContent, '3d.binary.display');
  assert.equal(f.el('.vol-contrast-headroom').hidden, true);
  f.el('.vol-gamma').value = '3'; await f.el('.vol-gamma').fire('input');
  assert.equal(f.uniforms.uGamma, 3);
  await f.el('.vol-contrast-reset').fire('click');
  assert.deepEqual(f.uniforms.uContrast, [0, 1]);
  assert.equal(f.el('.vol-transfer-note').textContent, '3d.binary.clipped');
  assert.equal(f.el('.vol-contrast-headroom').hidden, false);
  await f.el('.vol-contrast-headroom').fire('click');
  assert.deepEqual(f.uniforms.uContrast, [0, 2]);
  assert.equal(f.el('.vol-transfer-note').textContent, '3d.binary.display');
  assert.equal(f.el('.vol-box').dataset.totalCounts, '2');
  assert.equal(f.uploads.length, 1); assert.equal(f.creates.length, 1);
  assert.equal(JSON.stringify(data), before);
  f.view.unmount();
});

test('binary gamma notice handles clipped signal and disappears for nonbinary data', async () => {
  const f = await volumeFixture(); await completeVolume(f, volumePayload([1, 1, 2], [0, 1]));
  f.el('.vol-contrast-min').value = '1'; f.el('.vol-contrast-max').value = '2';
  await f.el('.vol-contrast-min').fire('input');
  assert.equal(f.el('.vol-transfer-note').textContent, '3d.binary.clipped');
  f.store.set({ selectedPeak: { mass: 20, lo: 19, hi: 21 } });
  assert.equal(f.el('.vol-transfer-note').hidden, true);
  f.creates[1].resolve({ job_id: 'nonbinary' }); await tick();
  f.watchers[1].resolve({ status: 'succeeded', result: {} }); await tick();
  f.payloads[1].resolve(volumePayload([1, 1, 2], [1, 8])); await tick();
  assert.deepEqual(f.uniforms.uContrast, [0, 8]);
  assert.equal(f.el('.vol-transfer-note').hidden, true);
  assert.equal(f.el('.vol-contrast-headroom').hidden, true);
  f.view.unmount();
});

test('3D zoom and view changes can always be reset without another volume build', async () => {
  const f = await volumeFixture(); await completeVolume(f);
  const before = { ...f.el('.vol-box').dataset };
  await f.el('[data-vol-view="xz"]').fire('click');
  assert.equal(f.el('.vol-box').dataset.view, 'xz');
  await f.el('.vol-zoom-in').fire('click'); assert.equal(f.el('.vol-box').dataset.cameraZoom, '1.2');
  f.el('.vol-depth-scale').value = '2.5'; await f.el('.vol-depth-scale').fire('input');
  await f.el('.vol-reset').fire('click');
  for (const key of ['cameraZoom', 'cameraYaw', 'cameraPitch', 'cameraPanX', 'cameraPanY', 'depthScale', 'view']) {
    assert.equal(f.el('.vol-box').dataset[key], before[key]);
  }
  assert.equal(f.uploads.length, 1); assert.equal(f.creates.length, 1); f.view.unmount();
});

test('3D live controls crop sampled layers, roll freely, and retain raw counts across remount', async () => {
  const f = await volumeFixture();
  const data = volumePayload([3, 1, 1], [1, 5, 2000], [0, 17, 409]);
  await completeVolume(f, data);
  f.el('.vol-contrast-max').value = '1000'; await f.el('.vol-contrast-max').fire('input');
  assert.deepEqual(f.uniforms.uContrast, [0, 1000], 'input applies before blur/change');
  f.el('.vol-clip-start').value = '2'; await f.el('.vol-clip-start').fire('input');
  f.el('.vol-clip-end').value = '2'; await f.el('.vol-clip-end').fire('input');
  assert.deepEqual(f.uniforms.uCycleClip, [1 / 3, 2 / 3]);
  assert.match(f.el('.vol-clip-start-label').textContent, /cycle 17/);
  f.el('.vol-clip-start').value = '3'; await f.el('.vol-clip-start').fire('input');
  assert.equal(f.el('.vol-box').dataset.cycleClip, '3,3', 'crossing endpoints keeps one layer visible');
  f.el('.vol-roll').value = '90'; await f.el('.vol-roll').fire('input');
  assert.equal(f.el('.vol-box').dataset.cameraRoll, String(Math.PI / 2));
  f.el('.vol-pitch').value = '170'; await f.el('.vol-pitch').fire('input');
  assert.ok(Number(f.el('.vol-box').dataset.cameraPitch) > Math.PI / 2);
  f.el('.vol-bounds').checked = false; await f.el('.vol-bounds').fire('change');
  f.el('.vol-axes').checked = false; await f.el('.vol-axes').fire('change');
  f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
  const state = { ...f.el('.vol-box').dataset };
  f.view.unmount(); f.view.mount(f.container);
  for (const key of ['cameraRoll', 'cameraPitch', 'cycleClip', 'showBounds', 'showAxes', 'resolution', 'totalCounts']) {
    assert.equal(f.el('.vol-box').dataset[key], state[key], key);
  }
  assert.equal(state.totalCounts, '2006'); assert.equal(f.creates.length, 1);
  assert.equal(f.el('.vol-bounds').checked, false); assert.equal(f.el('.vol-axes').checked, false);
  assert.equal(f.el('.vol-resolution').value, '0.5');
  await f.el('.vol-clip-reset').fire('click');
  assert.deepEqual(f.uniforms.uCycleClip, [0, 1]);
  assert.equal(JSON.stringify(data), JSON.stringify(volumePayload([3, 1, 1], [1, 5, 2000], [0, 17, 409])));
  f.view.unmount();
});

test('3D rejects invalid zoom visibly and restores the actual committed zoom on blur', async () => {
  const f = await volumeFixture(); await completeVolume(f);
  f.el('.vol-zoom').value = '200'; await f.el('.vol-zoom').fire('input');
  assert.equal(f.el('.vol-box').dataset.cameraZoom, '2');
  for (const input of ['', '0', '1201']) {
    f.el('.vol-zoom').value = input; await f.el('.vol-zoom').fire('input');
    assert.equal(f.el('.vol-camera-error').textContent, '3d.zoom.invalid');
    assert.equal(f.el('.vol-box').dataset.cameraZoom, '2');
    await f.el('.vol-zoom').fire('blur');
    assert.equal(f.el('.vol-zoom').value, '200');
    assert.equal(f.el('.vol-camera-error').textContent, '');
  }
  f.view.unmount();
});

test('3D Retry reconstructs GPU resources using the chosen resolution and same payload', async () => {
  const f = await volumeFixture(); await completeVolume(f, volumePayload([2, 1, 1], [1, 2000]));
  f.gl.getShaderParameter = () => false;
  await f.el('.vol-box canvas').fire('webglcontextrestored');
  assert.equal(f.el('.vol-box').dataset.phase, 'error'); assert.equal(f.el('.vol-retry').hidden, false);
  f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
  f.gl.getShaderParameter = () => true;
  await f.el('.vol-retry').fire('click');
  assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-retry').hidden, true);
  assert.equal(f.el('.vol-box').dataset.resolution, '0.5');
  assert.equal(f.el('.vol-box').dataset.totalCounts, '2001');
  assert.equal(f.uploads.length, 2); assert.equal(f.creates.length, 1);
  f.view.unmount();
});

test('3D Retry after clearing an ion while GPU is failed rebuilds the new TIC window', async () => {
  const f = await volumeFixture({ selectedPeak: { mass: 20, lo: 19, hi: 21 } }); await completeVolume(f);
  f.gl.getShaderParameter = () => false; await f.el('.vol-box canvas').fire('webglcontextrestored');
  f.store.set({ selectedPeak: null });
  assert.equal(f.creates.length, 1, 'no work starts through the failed GPU');
  f.gl.getShaderParameter = () => true; await f.el('.vol-retry').fire('click');
  assert.equal(f.creates.length, 2);
  assert.equal(f.creates[1].lo, 1); assert.equal(f.creates[1].hi, 100);
  assert.equal(f.uploads.length, 1, 'old ion texture must not be reuploaded as TIC');
  f.creates[1].resolve({ job_id: 'tic' }); await tick();
  f.watchers[1].resolve({ status: 'succeeded', result: {} }); await tick();
  f.payloads[1].resolve(volumePayload([2, 1, 1], [5, 7])); await tick();
  assert.equal(f.el('.vol-box').dataset.phase, 'done');
  assert.equal(f.el('.vol-box').dataset.totalCounts, '12');
  assert.equal(f.el('.vol-layer-name').textContent, 'TIC');
  f.view.unmount();
});

test('3D zero volume is finite and explicitly empty; deep dimensions control sampling', async () => {
  const f = await volumeFixture(); await completeVolume(f, volumePayload([400, 1, 1], Array(400).fill(0)));
  assert.equal(f.el('.vol-box').dataset.maxVoxel, '0');
  assert.equal(f.el('.vol-empty').hidden, false); assert.equal(f.el('.vol-empty').textContent, '3d.zero');
  assert.equal(f.uniforms.uStep, 0.65 / 400); assert.deepEqual(f.uniforms.uShape, [1, 1, 400]);
  assert.ok(f.uniforms.uInvMvp.every(Number.isFinite));
  f.store.set({ langchange: 'en' });
  assert.equal(f.creates.length, 1); assert.equal(f.el('.thr-label').textContent, '25% · 0 3d.counts');
  f.view.unmount();
});

test('3D context loss cancels work; restoration reuploads the last payload without a server job', async () => {
  const f = await volumeFixture(); await completeVolume(f);
  const canvas = f.el('.vol-box canvas'); let prevented = false;
  await canvas.listeners.get('webglcontextlost')[0]({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true); assert.equal(f.el('.vol-box').dataset.context, 'lost');
  assert.equal(f.el('.vol-status').textContent, '3d.context.lost');
  await canvas.fire('webglcontextrestored');
  assert.equal(f.el('.vol-box').dataset.context, 'ready'); assert.equal(f.el('.vol-box').dataset.phase, 'done');
  assert.equal(f.uploads.length, 2); assert.equal(f.creates.length, 1);
  f.view.unmount();
});

test('3D rejects malformed payloads before allocating a volume texture', async () => {
  const f = await volumeFixture(); await completeVolume(f, { mass: 20, shape: [2, 2, 2], data_b64: 'AQAAAA==' });
  assert.equal(f.uploads.length, 0); assert.equal(f.el('.vol-box').dataset.phase, 'error');
  assert.equal(f.el('.vol-empty').textContent, '3d.invalid.volume'); f.view.unmount();
});

test('3D GPU resources are released after successful rendering and a return visit restores the fitted state', async () => {
  const f = await volumeFixture(); await completeVolume(f);
  await f.el('.vol-zoom-in').fire('click'); f.view.unmount();
  assert.ok(f.resources.length >= 8); assert.ok(f.resources.every((r) => r.deleted));
  f.view.mount(f.container);
  const state = f.container.children[0].querySelector('.vol-box').dataset;
  assert.equal(state.cameraZoom, '1.2'); assert.equal(state.cameraPanX, '0');
  assert.equal(state.depthScale, '1'); f.view.unmount();
});

test('3D WebGL unavailable shows an actionable state without launching a volume job', async () => {
  const f = await volumeFixture({ webgl: false });
  assert.equal(f.el('.vol-box').dataset.context, 'unavailable');
  assert.equal(f.el('.vol-empty').textContent, '3d.webgl.required');
  assert.equal(f.creates.length, 0); assert.equal(f.resources.length, 0);
  f.store.set({ langchange: 'en' });
  assert.equal(f.el('.vol-status').textContent, '3d.webgl.unavailable'); f.view.unmount();
});

test('3D context loss while creation is pending cancels its eventual job and does not fetch its payload', async () => {
  const f = await volumeFixture();
  const canvas = f.el('.vol-box canvas');
  await canvas.listeners.get('webglcontextlost')[0]({ preventDefault() {} });
  f.creates[0].resolve({ job_id: 'late-lost' }); await tick();
  assert.deepEqual(f.cancelled, ['late-lost']); assert.equal(f.watchers.length, 0);
  await canvas.fire('webglcontextrestored');
  assert.equal(f.creates.length, 2); f.view.unmount();
  f.creates[1].resolve({ job_id: 'restored-late' }); await tick();
  assert.ok(f.cancelled.includes('restored-late')); assert.equal(f.uploads.length, 0);
});

test('3D language/view remount preserves every committed display control and reuploads without a POST', async () => {
  const f = await volumeFixture(); await completeVolume(f, volumePayload([2, 1, 1], [1, 2000]));
  await f.el('input[name="vol-mode"][value="1"]').fire('change');
  for (const [selector, value, event] of [
    ['.ctl-thr', '42', 'input'], ['.vol-colormap', 'gray', 'change'],
    ['.vol-contrast-min', '2', 'change'], ['.vol-contrast-max', '1500', 'change'],
    ['.vol-gamma', '0.75', 'input'], ['.vol-opacity', '45', 'input'], ['.vol-depth-scale', '1.7', 'input'],
  ]) { f.el(selector).value = value; await f.el(selector).fire(event); }
  await f.el('[data-vol-view="xz"]').fire('click'); await f.el('.vol-zoom-in').fire('click');
  const canvas = f.el('.vol-box canvas');
  canvas.listeners.get('pointerdown')[0]({ button: 0, shiftKey: true, clientX: 100, clientY: 100 });
  canvas.listeners.get('pointermove')[0]({ shiftKey: true, clientX: 140, clientY: 120 });
  await canvas.fire('pointerup');
  f.el('.vol-visible').checked = false; await f.el('.vol-visible').fire('change');
  const state = { ...f.el('.vol-box').dataset };
  assert.notEqual(state.cameraPanX, '0');
  const oldResources = [...f.resources]; f.view.unmount();
  assert.ok(oldResources.every((r) => r.deleted));
  f.view.mount(f.container);
  assert.deepEqual(f.el('.vol-box').dataset, state);
  assert.equal(f.el('.vol-visible').checked, false);
  assert.equal(f.el('input[name="vol-mode"][value="1"]').checked, true);
  assert.equal(f.el('.ctl-thr').value, '42'); assert.equal(f.el('.vol-colormap').value, 'gray');
  assert.equal(f.el('.vol-contrast-min').value, '2'); assert.equal(f.el('.vol-contrast-max').value, '1500');
  assert.equal(f.el('.vol-gamma').value, '0.75'); assert.equal(f.el('.vol-opacity').value, '45');
  assert.equal(f.el('.vol-depth-scale').value, '1.7');
  assert.equal(f.creates.length, 1); assert.equal(f.uploads.length, 2); f.view.unmount();
});

for (const invalidation of ['revision', 'window', 'loading']) {
  test(`3D completed remount cache is invalidated by ${invalidation}`, async () => {
    const f = await volumeFixture(); await completeVolume(f);
    await f.el('.vol-zoom-in').fire('click'); f.view.unmount();
    if (invalidation === 'revision') f.store.set({ datasetRevision: 2 });
    if (invalidation === 'window') f.store.set({ selectedPeak: { mass: 20, lo: 19.7, hi: 20.3 } });
    if (invalidation === 'loading') { f.store.set({ loadingDataset: true }); f.store.set({ loadingDataset: false }); }
    f.view.mount(f.container);
    assert.equal(f.creates.length, 2); assert.equal(f.uploads.length, 1);
    assert.equal(f.el('.vol-box').dataset.phase, 'working');
    assert.equal(f.el('.vol-box').dataset.cameraZoom, '1');
    f.view.unmount(); f.creates[1].resolve({ job_id: `new-${invalidation}` }); await tick();
  });
}

test('3D same integration window retains cache when only the peak label changes', async () => {
  const f = await volumeFixture(); await completeVolume(f); f.view.unmount();
  f.store.set({ selectedPeak: { mass: 50.5, lo: 1, hi: 100, formula: 'label-only' } });
  f.view.mount(f.container);
  assert.equal(f.creates.length, 1); assert.equal(f.uploads.length, 2);
  assert.equal(f.el('.vol-layer-name').textContent, 'label-only'); f.view.unmount();
});

test('3D unfinished/error results never become a reusable completed cache', async () => {
  const f = await volumeFixture();
  f.view.unmount(); f.creates[0].resolve({ job_id: 'old' }); await tick();
  f.view.mount(f.container); assert.equal(f.creates.length, 2);
  f.creates[1].resolve({ job_id: 'failed' }); await tick();
  f.watchers[0].resolve({ status: 'failed', error: 'probe-failed' }); await tick();
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  f.view.unmount(); f.view.mount(f.container);
  assert.equal(f.creates.length, 3); assert.equal(f.uploads.length, 0);
  f.view.unmount(); f.creates[2].resolve({ job_id: 'new' }); await tick();
});

test('3D dataset replacement retains the actual graphics-unavailable reason', async () => {
  const f = await volumeFixture({ webgl: false });
  f.store.set({ datasetRevision: 2, dataset: { name: 'new', is_depth_profile: true, mass_range_amu: [1, 50] } });
  assert.equal(f.el('.vol-box').dataset.phase, 'unavailable');
  assert.equal(f.el('.vol-status').textContent, '3d.webgl.unavailable');
  assert.equal(f.el('.vol-empty').textContent, '3d.webgl.required');
  assert.equal(f.creates.length, 0); f.view.unmount();
});

test('3D a shader failure remains explicit after a dataset replacement', async () => {
  const f = await volumeFixture({ shaderCompile: false });
  const status = f.el('.vol-status').textContent;
  assert.match(status, /probe compile error/);
  f.store.set({ datasetRevision: 2, dataset: { name: 'new', is_depth_profile: true, mass_range_amu: [1, 50] } });
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  assert.equal(f.el('.vol-status').textContent, status);
  assert.equal(f.creates.length, 0); f.view.unmount();
});

test('3D dataset replacement while graphics are lost waits for restoration before rebuilding', async () => {
  const f = await volumeFixture(); await completeVolume(f);
  const canvas = f.el('.vol-box canvas');
  canvas.listeners.get('webglcontextlost')[0]({ preventDefault() {} });
  f.store.set({ datasetRevision: 2, dataset: { name: 'new', is_depth_profile: true, mass_range_amu: [1, 50] } });
  assert.equal(f.el('.vol-box').dataset.phase, 'lost'); assert.equal(f.creates.length, 1);
  await canvas.fire('webglcontextrestored');
  assert.equal(f.creates.length, 2); assert.equal(f.uploads.length, 1);
  assert.equal(f.creates[1].hi, 50); f.view.unmount();
  f.creates[1].resolve({ job_id: 'restored-new-data' }); await tick();
});

test('3D dataset then cleared-selection notifications share one pending TIC request', async () => {
  const f = await volumeFixture(); await completeVolume(f);
  f.store.set({ datasetRevision: 2, dataset: { name: 'new', is_depth_profile: true, mass_range_amu: [1, 50] }, selectedPeak: null });
  assert.equal(f.creates.length, 2, 'one initial build plus one new-dataset build');
  f.store.set({ selectedPeak: { mass: 25.5, lo: 1, hi: 50 } });
  assert.equal(f.creates.length, 2, 'same in-flight integration window is reused');
  f.store.set({ selectedPeak: { mass: 20, lo: 19.5, hi: 20.5 } });
  assert.equal(f.creates.length, 3, 'a different integration window replaces pending work');
  f.view.unmount();
  f.creates[1].resolve({ job_id: 'old-tic' }); f.creates[2].resolve({ job_id: 'new-peak' }); await tick();
  assert.ok(f.cancelled.includes('old-tic')); assert.ok(f.cancelled.includes('new-peak'));
});

test('3D first frame stays explicitly pending while shared feedback only claims data preparation', async (context) => {
  const f = await volumeFixture({ raf: true }), feedback = f.mountFeedback();
  context.after(() => { feedback.dispose(); f.view.unmount(); });
  const data = volumePayload([2, 1, 1], [1, 2000]), original = JSON.stringify(data);
  await completeVolume(f, data);
  assert.match(f.el('.vol-status').textContent, /3d.data.ready.*3d.render.updating/);
  assert.equal(f.el('.vol-zoom-label').textContent, '3d.zoom.display 100%');
  assert.equal(f.el('.vol-box').dataset.renderedFrames, '0');
  assert.equal(f.el('.vol-box').dataset.renderPending, 'true');
  assert.equal(f.el('.vol-box').attrs['aria-busy'], 'true');
  assert.equal(f.el('.vol-render-status').hidden, false);
  assert.equal(feedback.host.querySelector('.activity-title').textContent, 'activity.kind.volume · activity.succeeded');
  assert.equal(feedback.host.querySelector('.activity-detail').textContent, 'activity.volume.ready.note');
  f.frame(); assert.equal(f.syncs.length, 1);
  assert.equal(f.el('.vol-box').dataset.renderedFrames, '0', 'submission is not GPU completion');
  f.syncs[0].done = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').dataset.renderedFrames, '1');
  assert.equal(f.el('.vol-render-status').hidden, true);
  assert.equal(f.el('.vol-status').textContent, '3d.data.ready · TIC');
  assert.equal(f.el('.vol-box').attrs['aria-busy'], 'false');
  assert.equal(f.creates.length, 1); assert.equal(JSON.stringify(data), original);
});

test('3D first-frame failure is explicit beside prepared-data history and retry waits for a real GPU completion', async (context) => {
  const f = await volumeFixture({ raf: true }), feedback = f.mountFeedback();
  context.after(() => { feedback.dispose(); f.view.unmount(); });
  const data = volumePayload([2, 1, 1], [1, 2000]);
  await completeVolume(f, data); f.frame();
  f.syncs[0].failed = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  assert.match(f.el('.vol-status').textContent, /3d.render.error.*3d.render.failed/);
  assert.equal(f.el('.vol-retry').hidden, false);
  assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').dataset.renderedFrames, '0');
  assert.equal(f.frames.size, 0); assert.equal(f.syncs[0].disposed, true);
  assert.equal(feedback.host.querySelector('.activity-detail').textContent, 'activity.volume.ready.note');
  f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
  await f.el('.vol-retry').fire('click');
  assert.match(f.el('.vol-status').textContent, /3d.data.ready.*3d.render.updating/);
  f.frame(); assert.equal(f.syncs.length, 2);
  f.syncs[1].done = true; f.frame();
  assert.equal(f.el('.vol-status').textContent, '3d.data.ready · TIC');
  assert.equal(f.el('.vol-retry').hidden, true); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').dataset.resolution, '0.5'); assert.equal(f.el('.vol-box').dataset.totalCounts, '2001');
  assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1); assert.equal(f.uploads.length, 2);
});

test('3D a timed-out first frame stops waiting without automatic retries and explicitly retries the immutable payload', async (context) => {
  const f = await volumeFixture({ raf: true }), feedback = f.mountFeedback();
  context.after(() => { feedback.dispose(); f.view.unmount(); });
  const data = volumePayload([2, 1, 1], [1, 2000]), original = JSON.stringify(data);
  await completeVolume(f, data); f.frame();
  f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
  f.frame(15001);
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  assert.match(f.el('.vol-status').textContent, /3d.render.error.*3d.render.timeout/);
  assert.equal(f.el('.vol-empty').textContent, '3d.render.timeout');
  assert.equal(f.el('.vol-retry').hidden, false); assert.equal(f.el('.vol-render-status').hidden, true);
  assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').attrs['aria-busy'], 'false');
  assert.equal(f.el('.vol-box').dataset.renderedFrames, '0');
  assert.equal(f.frames.size, 0); assert.equal(f.syncs[0].disposed, true);
  assert.equal(feedback.host.querySelector('.activity-detail').textContent, 'activity.volume.ready.note');
  f.frame(60000); assert.equal(f.syncs.length, 1); assert.equal(f.uploads.length, 1);
  await f.el('.vol-retry').fire('click'); f.frame();
  assert.equal(f.syncs.length, 2); assert.equal(f.el('.vol-box').dataset.renderPending, 'true');
  f.syncs[1].done = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-box').dataset.totalCounts, '2001');
  assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1); assert.equal(JSON.stringify(data), original);
});

test('3D leaving a pending first frame releases its fence and cached data returns without an old timeout', async (context) => {
  const f = await volumeFixture({ raf: true }); context.after(() => f.view.unmount());
  await completeVolume(f); f.frame();
  assert.equal(f.el('.vol-box').dataset.renderPending, 'true');
  f.view.unmount();
  assert.equal(f.frames.size, 0); assert.equal(f.syncs[0].disposed, true);
  assert.equal(f.observers[0].disconnected, true); assert.equal(f.container.children.length, 0);
  f.frame(60000); f.view.mount(f.container);
  assert.equal(f.creates.length, 1); assert.equal(f.uploads.length, 2);
  assert.match(f.el('.vol-status').textContent, /3d.data.ready.*3d.render.updating/);
  f.frame(); f.syncs[1].done = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.phase, 'done');
  assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-retry').hidden, true);
});

test('3D timeout and zoom labels refresh with the language while retaining data and the error state', async (context) => {
  let language = 'zh';
  const labels = { zh: { '3d.render.timeout': '等待显卡超时', '3d.zoom.display': '缩放', '3d.render.error': '画面渲染失败' },
    en: { '3d.render.timeout': 'GPU wait timed out', '3d.zoom.display': 'Zoom', '3d.render.error': '3D rendering failed' } };
  const f = await volumeFixture({ raf: true, translate: (key) => labels[language][key] ?? key });
  context.after(() => f.view.unmount());
  await completeVolume(f); f.frame(); f.frame(15001);
  assert.equal(f.el('.vol-empty').textContent, '等待显卡超时');
  assert.equal(f.el('.vol-zoom-label').textContent, '缩放 100%');
  language = 'en'; f.store.set({ langchange: 'en' }); f.frame();
  assert.equal(f.el('.vol-empty').textContent, 'GPU wait timed out');
  assert.equal(f.el('.vol-zoom-label').textContent, 'Zoom 100%');
  assert.match(f.el('.vol-status').textContent, /3D rendering failed.*GPU wait timed out/);
  assert.equal(f.el('.vol-box').dataset.phase, 'error'); assert.equal(f.el('.vol-retry').hidden, false);
  assert.equal(f.creates.length, 1); assert.equal(f.uploads.length, 1);
});

for (const failure of ['fence creation', 'GPU wait']) {
  test(`3D ${failure} failure details refresh with the language without rebuilding data`, async (context) => {
    let language = 'zh';
    const labels = { zh: { '3d.render.failed': '显卡未能完成渲染', '3d.render.error': '画面渲染失败' },
      en: { '3d.render.failed': 'The GPU could not complete this frame', '3d.render.error': '3D rendering failed' } };
    const f = await volumeFixture({ raf: true, translate: (key) => labels[language][key] ?? key });
    context.after(() => f.view.unmount());
    await completeVolume(f);
    if (failure === 'fence creation') { f.gl.fenceSync = () => null; f.frame(); }
    else { f.frame(); f.syncs[0].failed = true; f.frame(); }
    assert.equal(f.el('.vol-empty').textContent, '显卡未能完成渲染');
    assert.equal(f.el('.vol-box').dataset.phase, 'error');
    language = 'en'; f.store.set({ langchange: 'en' }); f.frame();
    assert.equal(f.el('.vol-empty').textContent, 'The GPU could not complete this frame');
    assert.match(f.el('.vol-status').textContent, /3D rendering failed.*The GPU could not complete this frame/);
    assert.equal(f.el('.vol-box').dataset.phase, 'error'); assert.equal(f.el('.vol-retry').hidden, false);
    assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1); assert.equal(f.uploads.length, 1);
  });
}

test('3D language refresh retains the original shader diagnostic instead of replacing it with a generic GPU failure', async (context) => {
  let language = 'zh';
  const f = await volumeFixture({ raf: true, shaderCompile: false,
    translate: (key) => key === '3d.render.error' ? language === 'zh' ? '画面渲染失败' : '3D rendering failed'
      : key === '3d.render.failed' ? 'Generic GPU failure must not replace a shader log' : key });
  context.after(() => f.view.unmount());
  assert.equal(f.el('.vol-empty').textContent, 'Shader: probe compile error');
  language = 'en'; f.store.set({ langchange: 'en' }); f.frame();
  assert.equal(f.el('.vol-empty').textContent, 'Shader: probe compile error');
  assert.equal(f.el('.vol-status').textContent, '3D rendering failed · Shader: probe compile error');
  assert.equal(f.el('.vol-retry').hidden, false); assert.equal(f.creates.length, 0);
});

test('3D a timeout remains idle through resize and parameter changes until explicit Retry renders the chosen settings', async (context) => {
  const f = await volumeFixture({ raf: true }); context.after(() => f.view.unmount());
  const data = volumePayload([2, 1, 1], [1, 2000]), original = JSON.stringify(data);
  await completeVolume(f, data); f.frame(); f.frame(15001);
  const completed = f.el('.vol-box').dataset.renderedFrames;
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  for (let i = 0; i < 3; i++) f.observers[0].callback();
  for (const [selector, value] of [['.vol-gamma', '1.7'], ['.vol-opacity', '40'], ['.vol-zoom', '200'], ['.vol-contrast-max', '1000']]) {
    f.el(selector).value = value; await f.el(selector).fire('input');
  }
  f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
  f.store.set({ langchange: 'en' }); f.observers[0].callback();
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').attrs['aria-busy'], 'false');
  assert.equal(f.el('.vol-box').dataset.renderedFrames, completed);
  assert.equal(f.frames.size, 0); assert.equal(f.syncs.length, 1);
  assert.equal(f.el('.vol-render-status').hidden, true); assert.equal(f.el('.vol-retry').hidden, false);
  assert.equal(f.el('.vol-box').dataset.gamma, '1.7'); assert.equal(f.el('.vol-box').dataset.opacity, '0.4');
  assert.equal(f.el('.vol-box').dataset.cameraZoom, '2'); assert.equal(f.el('.vol-box').dataset.resolution, '0.5');
  assert.equal(f.el('.vol-box').dataset.contrastMax, '1000');
  f.frame(60000);
  assert.equal(f.el('.vol-box').dataset.renderedFrames, completed); assert.equal(f.uploads.length, 1);
  await f.el('.vol-retry').fire('click'); f.frame();
  assert.equal(f.el('.vol-box').dataset.renderPending, 'true'); assert.equal(f.syncs.length, 2);
  assert.equal(f.uniforms.uGamma, 1.7); assert.equal(f.uniforms.uOpacity, 0.4);
  assert.deepEqual(f.uniforms.uContrast, [0, 1000]);
  f.syncs[1].done = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').attrs['aria-busy'], 'false'); assert.equal(f.el('.vol-retry').hidden, true);
  assert.equal(f.el('.vol-box').dataset.totalCounts, '2001');
  assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1); assert.equal(f.uploads.length, 2);
  assert.equal(JSON.stringify(data), original);
});

for (const failure of ['timeout', 'GPU wait']) {
  test(`3D shell language remount retains ${failure} data, controls and explicit retry without a new RAW job`, async (context) => {
    let language = 'zh';
    const labels = { zh: { '3d.render.timeout': '等待显卡超时', '3d.render.failed': '显卡未能完成渲染' },
      en: { '3d.render.timeout': 'GPU wait timed out', '3d.render.failed': 'GPU frame failed' } };
    const f = await volumeFixture({ raf: true, translate: (key) => labels[language][key] ?? key });
    context.after(() => f.view.unmount());
    const data = volumePayload([2, 1, 1], [1, 2000]), original = JSON.stringify(data);
    await completeVolume(f, data); f.frame(); f.syncs[0].done = true; f.frame();
    f.el('.vol-gamma').value = '1.7'; await f.el('.vol-gamma').fire('input');
    f.el('.vol-opacity').value = '40'; await f.el('.vol-opacity').fire('input');
    f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
    f.frame();
    if (failure === 'timeout') f.frame(15001);
    else { f.syncs.at(-1).failed = true; f.frame(); }
    assert.equal(f.el('.vol-box').dataset.phase, 'error');
    const state = { ...f.el('.vol-box').dataset }, uploads = f.uploads.length;
    f.view.unmount(); assert.ok(f.resources.every((resource) => resource.deleted));
    language = 'en'; f.view.mount(f.container);
    for (const key of ['phase', 'gamma', 'opacity', 'resolution', 'totalCounts', 'shape', 'maxVoxel']) {
      assert.equal(f.el('.vol-box').dataset[key], state[key], key);
    }
    assert.equal(f.el('.vol-empty').textContent, failure === 'timeout' ? 'GPU wait timed out' : 'GPU frame failed');
    assert.equal(f.el('.vol-gamma').value, '1.7'); assert.equal(f.el('.vol-resolution').value, '0.5');
    assert.equal(f.el('.vol-retry').hidden, false); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
    assert.equal(f.el('.vol-box').attrs['aria-busy'], 'false');
    assert.equal(f.el('.vol-render-status').hidden, true);
    f.observers.at(-1).callback(); f.frame(60000);
    assert.equal(f.frames.size, 0); assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1);
    assert.equal(f.uploads.length, uploads);
    await f.el('.vol-retry').fire('click'); f.frame();
    assert.equal(f.uniforms.uGamma, 1.7); assert.equal(f.uniforms.uOpacity, 0.4);
    assert.equal(f.el('.vol-box').dataset.renderPending, 'true');
    f.syncs.at(-1).done = true; f.frame();
    assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
    assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1); assert.equal(f.uploads.length, uploads + 1);
    assert.equal(JSON.stringify(data), original);
  });
}

for (const change of ['revision', 'window']) {
  test(`3D failed view cache is invalidated by a ${change} change while unmounted`, async (context) => {
    const f = await volumeFixture({ raf: true }); context.after(() => f.view.unmount());
    await completeVolume(f); f.frame(); f.syncs[0].failed = true; f.frame();
    f.el('.vol-gamma').value = '1.7'; await f.el('.vol-gamma').fire('input');
    f.view.unmount();
    f.store.set(change === 'revision' ? { datasetRevision: 2 }
      : { selectedPeak: { mass: 20, lo: 19.9, hi: 20.1 } });
    f.view.mount(f.container);
    assert.equal(f.creates.length, 2); assert.equal(f.payloads.length, 1);
    assert.equal(f.el('.vol-box').dataset.phase, 'working');
    assert.equal(f.el('.vol-gamma').value, '0.45'); assert.equal(f.el('.vol-box').dataset.totalCounts, '0');
  });
}

test('3D lost context remount retains valid CPU data and offers retry on the new canvas', async (context) => {
  const f = await volumeFixture({ raf: true }); context.after(() => f.view.unmount());
  await completeVolume(f); f.frame(); f.syncs[0].done = true; f.frame();
  f.el('.vol-gamma').value = '1.3'; await f.el('.vol-gamma').fire('input');
  await f.el('.vol-box canvas').listeners.get('webglcontextlost')[0]({ preventDefault() {} });
  f.view.unmount(); f.view.mount(f.container);
  assert.equal(f.el('.vol-empty').textContent, '3d.context.lost');
  assert.equal(f.el('.vol-box').dataset.phase, 'error'); assert.equal(f.el('.vol-gamma').value, '1.3');
  assert.equal(f.el('.vol-retry').hidden, false); assert.equal(f.creates.length, 1);
  await f.el('.vol-retry').fire('click'); f.frame(); f.syncs.at(-1).done = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.uniforms.uGamma, 1.3);
  assert.equal(f.creates.length, 1);
});

for (const graphicsState of ['unavailable', 'lost']) {
  test(`3D ${graphicsState} graphics stay idle when resized or controls change`, async (context) => {
    const f = await volumeFixture({ raf: true, webgl: graphicsState !== 'unavailable' });
    context.after(() => f.view.unmount());
    if (graphicsState === 'lost') {
      await completeVolume(f); f.frame(); f.syncs[0].done = true; f.frame();
      await f.el('.vol-box canvas').listeners.get('webglcontextlost')[0]({ preventDefault() {} });
    }
    const completed = f.el('.vol-box').dataset.renderedFrames, creates = f.creates.length;
    f.observers[0].callback();
    f.el('.vol-gamma').value = '1.3'; await f.el('.vol-gamma').fire('input');
    f.el('.vol-resolution').value = '0.5'; await f.el('.vol-resolution').fire('change');
    f.observers[0].callback(); f.frame(60000);
    assert.equal(f.el('.vol-box').dataset.phase, graphicsState);
    assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
    assert.equal(f.el('.vol-box').dataset.renderedFrames, completed);
    assert.notEqual(f.el('.vol-box').attrs['aria-busy'], 'true');
    assert.equal(f.frames.size, 0); assert.equal(f.creates.length, creates);
    assert.equal(f.el('.vol-box').dataset.gamma, '1.3'); assert.equal(f.el('.vol-box').dataset.resolution, '0.5');
    if (graphicsState === 'lost') {
      await f.el('.vol-box canvas').fire('webglcontextrestored');
      f.frame(); assert.equal(f.el('.vol-box').dataset.renderPending, 'true');
      f.syncs[1].done = true; f.frame();
      assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
      assert.equal(f.uniforms.uGamma, 1.3); assert.equal(f.el('.vol-box').dataset.resolution, '0.5');
      assert.equal(f.creates.length, creates);
    }
  });
}

test('3D detached canvas events cannot recover or lose a remounted failed view before explicit Retry', async (context) => {
  const f = await volumeFixture({ raf: true }); context.after(() => f.view.unmount());
  const data = volumePayload([2, 1, 1], [1, 2000]), original = JSON.stringify(data);
  await completeVolume(f, data); f.frame(); f.syncs[0].done = true; f.frame();
  const oldCanvas = f.el('.vol-box canvas');
  f.el('.vol-gamma').value = '1.7'; await f.el('.vol-gamma').fire('input'); f.frame(); f.frame(15001);
  assert.equal(f.el('.vol-box').dataset.phase, 'error');
  const oldResources = [...f.resources], uploads = f.uploads.length;
  f.view.unmount(); assert.ok(oldResources.every((resource) => resource.deleted));
  f.view.mount(f.container);
  const currentCanvas = f.el('.vol-box canvas'); assert.notEqual(currentCanvas, oldCanvas);
  for (const event of ['webglcontextrestored', 'webglcontextlost']) {
    await oldCanvas.listeners.get(event)[0]({ preventDefault() {} });
    assert.equal(f.el('.vol-box').dataset.phase, 'error', event);
    assert.equal(f.el('.vol-empty').textContent, '3d.render.timeout');
    assert.equal(f.el('.vol-retry').hidden, false); assert.equal(f.el('.vol-box').dataset.context, 'ready');
    assert.equal(f.el('.vol-box').dataset.renderPending, 'false'); assert.equal(f.frames.size, 0);
    assert.equal(f.uploads.length, uploads); assert.equal(f.resources.length, oldResources.length);
    assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1);
  }
  await f.el('.vol-retry').fire('click'); f.frame();
  assert.equal(f.el('.vol-box').dataset.renderPending, 'true'); assert.equal(f.uniforms.uGamma, 1.7);
  f.syncs.at(-1).done = true; f.frame();
  assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.uploads.length, uploads + 1); assert.equal(f.creates.length, 1); assert.equal(f.payloads.length, 1);
  assert.equal(JSON.stringify(data), original);
});

test('3D detached canvas events cannot interrupt a newly mounted RAW job or revive its pending predecessor', async (context) => {
  const f = await volumeFixture({ raf: true }); context.after(() => f.view.unmount());
  const oldCanvas = f.el('.vol-box canvas'); const oldResources = [...f.resources];
  f.view.unmount(); assert.ok(oldResources.every((resource) => resource.deleted));
  f.view.mount(f.container); assert.equal(f.creates.length, 2);
  f.creates[0].resolve({ job_id: 'old-late' }); await tick(); assert.ok(f.cancelled.includes('old-late'));
  f.creates[1].resolve({ job_id: 'current' }); await tick();
  const watch = f.watchers.find((item) => item.id === 'current');
  for (const event of ['webglcontextlost', 'webglcontextrestored']) {
    await oldCanvas.listeners.get(event)[0]({ preventDefault() {} });
    assert.equal(watch.options.signal.aborted, false, event);
    assert.equal(f.el('.vol-box').dataset.phase, 'working');
    assert.equal(f.el('.vol-box').dataset.context, 'ready'); assert.equal(f.uploads.length, 0);
    assert.equal(f.creates.length, 2); assert.equal(f.payloads.length, 0);
  }
  watch.resolve({ status: 'succeeded', result: {} }); await tick();
  f.payloads[0].resolve(volumePayload([1, 1, 2], [1, 2000])); await tick(); f.frame();
  assert.equal(f.el('.vol-box').dataset.phase, 'done'); assert.equal(f.el('.vol-box').dataset.renderPending, 'true');
  f.syncs.at(-1).done = true; f.frame(); assert.equal(f.el('.vol-box').dataset.renderPending, 'false');
  assert.equal(f.el('.vol-box').dataset.totalCounts, '2001'); assert.equal(f.uploads.length, 1);
});
