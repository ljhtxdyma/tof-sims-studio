import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';
import { t as translate, setLang, lang } from '../../tof_sims_studio/web/js/i18n.js';

const flush = () => new Promise((resolve) => setImmediate(resolve));
const windowOf = (label, lo, hi) => ({ label, lo, hi });
const exact = (label, values = [2, 3, 4]) => ({
  cycles: [0, 1, 2], sputter_interval_s: 2, curves: { [label]: values },
});
const summary = (interval = 2) => ({
  status: 'succeeded', result: { cycles: 3, sputter_interval_s: interval, segmentation: {} },
});
const emptyMessages = [...(await readFile(new URL('../../tof_sims_studio/web/js/i18n.js', import.meta.url), 'utf8'))
  .matchAll(/'profiles\.empty': '([^']+)'/g)].map((match) => match[1]);

class ProfileElement extends Element {
  set innerHTML(html) {
    super.innerHTML = html;
    for (const input of this.querySelectorAll('input')) {
      input.setAttribute = (key, value) => { input.attrs[key] = String(value); };
      input.checkValidity = () => {
        const text = String(input.value).trim();
        if (!text) return !Object.hasOwn(input.attrs, 'required');
        if (input.attrs.type !== 'number') return true;
        if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(text)) return false;
        const value = Number(text);
        return Number.isFinite(value)
          && (!Object.hasOwn(input.attrs, 'min') || value >= Number(input.attrs.min))
          && (!Object.hasOwn(input.attrs, 'max') || value <= Number(input.attrs.max));
      };
    }
  }
  get innerHTML() { return super.innerHTML; }
}

async function fixture(patch = {}, translate = (key) => key) {
  const listeners = new Map();
  const queues = { summaryPosts: [], curvePosts: [], watchers: [], curveGets: [], cancelled: [] };
  const observers = [];
  const frames = new Map();
  const canvases = [];
  let frameId = 0;
  const defer = (queue, details = {}) => new Promise((resolve, reject) => {
    queues[queue].push({ ...details, resolve, reject });
  });
  const api = {
    depth: () => defer('summaryPosts'),
    depthCurves: (windows) => defer('curvePosts', { windows }),
    // Deliberately ignore AbortSignal here: the view must also reject results
    // from work which completed too late to be aborted at the transport layer.
    watchJob: (id, options) => defer('watchers', { id, options }),
    depthWindowCurves: (options) => defer('curveGets', { options }),
    cancelJob: async (id) => { queues.cancelled.push(id); },
  };
  const store = {
    dataset: { name: 'A', is_depth_profile: true }, datasetRevision: 1,
    loadingDataset: false, selectedPeak: null, selectedPeaks: [], annotation: null,
    llmWindows: [], depthSummary: null, ...patch,
    on(topic, callback) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic).add(callback);
      return () => listeners.get(topic).delete(callback);
    },
    set(changes) {
      if (Object.hasOwn(changes, 'dataset')) changes = { depthSummary: null, ...changes };
      Object.assign(this, changes);
      for (const key of Object.keys(changes)) for (const callback of listeners.get(key) || []) callback(this[key]);
    },
  };
  const document = {
    activeElement: null,
    createElement(tag) {
      const element = new ProfileElement(tag);
      if (tag === 'canvas') {
        const context = {
          texts: [], textPlacements: [], points: [], commands: [], clips: [],
          clearRect() { this.texts = []; this.textPlacements = []; this.points = []; this.commands = []; this.clips = []; },
          fillText(text, x, y) { this.texts.push(text); this.textPlacements.push({ text, x, y, font: this.font }); },
          moveTo(x, y) { this.points.push([x, y]); this.commands.push(['move', x, y]); },
          lineTo(x, y) { this.points.push([x, y]); this.commands.push(['line', x, y]); },
          rect(...values) { this.clips.push(values); },
          measureText(text) { return { width: text.length * 6.6 }; },
        };
        for (const method of ['setTransform', 'fillRect', 'beginPath',
          'stroke', 'strokeRect', 'save', 'translate', 'rotate', 'restore', 'setLineDash', 'clip']) context[method] = () => {};
        element.getContext = () => context;
        element.setPointerCapture = () => {};
        element.setAttribute = (key, value) => { element.attrs[key] = value; };
        element.removeEventListener = (event, listener) => {
          element.listeners.set(event, (element.listeners.get(event) || []).filter((entry) => entry !== listener));
        };
        element.renderContext = context;
        canvases.push(element);
      }
      return element;
    },
  };
  const context = vm.createContext({
    document, AbortController, DOMException, queueMicrotask, window: { devicePixelRatio: 1 },
    ResizeObserver: class {
      constructor(callback) { this.callback = callback; observers.push(this); }
      observe(element) { this.element = element; }
      disconnect() { this.disconnected = true; }
    },
    requestAnimationFrame(callback) { frames.set(++frameId, callback); return frameId; },
    cancelAnimationFrame(id) { frames.delete(id); },
  });
  const mocks = {
    '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: translate },
    '../components/spectrum-chart.js': { axisTickLayout: () => [], formatAxisValue: String },
    '../theme.js': { THEME: { depthColors: ['red', 'green', 'blue'] } },
    './peaks.js': { integrationWindow: (peak) => [peak.mass_low, peak.mass_high] },
  };
  const module = new vm.SourceTextModule(
    await readFile(new URL('../../tof_sims_studio/web/js/views/profiles.js', import.meta.url), 'utf8'), { context },
  );
  const lifetime = new vm.SourceTextModule(
    await readFile(new URL('../../tof_sims_studio/web/js/async-state.js', import.meta.url), 'utf8'), { context },
  );
  const axes = new vm.SourceTextModule(
    await readFile(new URL('../../tof_sims_studio/web/js/components/profile-axes.js', import.meta.url), 'utf8'), { context },
  );
  await module.link((specifier) => {
    if (specifier === '../async-state.js') return lifetime;
    if (specifier === '../components/profile-axes.js') return axes;
    const exports = mocks[specifier];
    assert.ok(exports, `Unexpected dependency: ${specifier}`);
    return new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
    }, { context });
  });
  await module.evaluate();
  const container = new Element();
  module.namespace.mount(container);
  const summaryStatus = container.querySelector('.depth-status');
  summaryStatus.focus = () => { document.activeElement = summaryStatus; };
  return {
    api, store, queues, observers, frames, canvases, container, document, view: module.namespace,
    subscribeActivity: lifetime.namespace.subscribeJobActivity,
    el: (selector) => container.querySelector(selector),
    get table() { return container.querySelector('.curve-table-wrap').textContent; },
    get status() { return container.querySelector('.depth-status').textContent; },
    get canvasText() { return canvases.at(-1).renderContext.texts; },
    async resolve(queue, index, result) { queues[queue][index].resolve(result); await flush(); },
    async reject(queue, index, error) { queues[queue][index].reject(new Error(error)); await flush(); },
    async summaryCreated(index, id) { queues.summaryPosts[index].resolve({ job_id: id }); await flush(); },
    changeDataset(name) {
      // The real store emits dataset before its derived selection reset.
      store.set({ dataset: { name, is_depth_profile: true },
        datasetRevision: store.datasetRevision + 1, selectedPeaks: [], selectedPeak: null });
    },
  };
}

for (const failure of ['network', 'failed', 'cancelled']) {
  test(`initial depth summary ${failure} offers one explicit retry and restores the current selected curves`, async () => {
    const peak = { mass: 10, mass_low: 9.9, mass_high: 10.1, ion_label: 'current-ion' };
    const f = await fixture({ selectedPeak: peak, selectedPeaks: [peak] });
    try {
      if (failure === 'network') await f.reject('summaryPosts', 0, 'summary offline');
      else {
        await f.summaryCreated(0, 'first-summary');
        await f.resolve('watchers', 0, { status: failure, error: failure === 'failed' ? 'summary failed' : null });
      }
      const retry = f.el('.btn-summary-retry');
      assert.ok(retry);
      assert.equal(f.el('.summary-error').hidden, false);
      assert.match(f.el('.summary-error-message').textContent, failure === 'cancelled' ? /job.cancelled/ : /summary/);
      f.document.activeElement = retry;
      retry.fire('click'); retry.fire('click'); await flush();
      assert.equal(f.queues.summaryPosts.length, 2);
      assert.equal(f.document.activeElement, f.el('.depth-status'));
      assert.equal(retry.disabled, true);
      await f.summaryCreated(1, 'retry-summary');
      await f.resolve('watchers', failure === 'network' ? 0 : 1, summary());
      assert.equal(f.el('.summary-error').hidden, true);
      assert.equal(f.queues.curvePosts.length, 1);
      assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('current-ion', 9.9, 10.1)]);
      await f.resolve('curvePosts', 0, exact('current-ion'));
      assert.match(f.table, /current-ion/);
    } finally { f.view.unmount(); }
  });
}

test('summary failure clears on dataset change and obsolete retry cannot submit into the new view', async () => {
  const f = await fixture();
  try {
    await f.reject('summaryPosts', 0, 'old summary failed');
    const retry = f.el('.btn-summary-retry');
    f.changeDataset('B');
    assert.equal(f.el('.summary-error').hidden, true);
    f.view.unmount(); f.view.mount(f.container);
    const unrelated = f.el('.quick-mass');
    f.document.activeElement = unrelated;
    retry.fire('click'); await flush();
    assert.equal(f.queues.summaryPosts.length, 3);
    assert.equal(f.document.activeElement, unrelated);
    await f.reject('summaryPosts', 1, 'obsolete late failure');
    assert.equal(f.el('.summary-error').hidden, true);
  } finally { f.view.unmount(); }
});

test('a successful quick-added exact curve clears summary recovery and its late failure cannot revive it', async () => {
  const f = await fixture();
  try {
    await f.reject('summaryPosts', 0, 'summary offline');
    f.el('.btn-summary-retry').fire('click'); await flush();
    f.el('.quick-mass').value = '10';
    f.el('.quick-half').value = '0.25';
    await f.el('.btn-add').fire('click'); await flush();
    await f.resolve('curvePosts', 0, exact('10.00'));
    assert.equal(f.el('.summary-error').hidden, true);
    assert.match(f.table, /10\.00/);
    await f.reject('summaryPosts', 1, 'late redundant summary error');
    assert.equal(f.el('.summary-error').hidden, true);
    assert.equal(f.status, 'job.done');
  } finally { f.view.unmount(); }
});

test('summary recovery uses both registered languages and preserves unrelated input focus', async () => {
  const originalLanguage = lang();
  setLang('zh');
  const f = await fixture({}, translate);
  try {
    await f.summaryCreated(0, 'cancelled-summary');
    await f.resolve('watchers', 0, { status: 'cancelled' });
    assert.equal(f.el('.btn-summary-retry').textContent, '重试');
    assert.equal(f.el('.summary-error-message').textContent, translate('job.cancelled'));
    const input = f.el('.quick-mass');
    f.document.activeElement = input;
    setLang('en'); f.store.set({ langchange: 'en' });
    assert.equal(f.el('.btn-summary-retry').textContent, 'Retry');
    assert.equal(f.el('.summary-error-message').textContent, translate('job.cancelled'));
    assert.equal(f.status, translate('job.cancelled'));
    assert.equal(f.document.activeElement, input);
  } finally { f.view.unmount(); setLang(originalLanguage); }
});

for (const [index, language] of ['zh', 'en'].entries()) {
  test(`${language} empty depth guidance remains complete, measured and centered at narrow canvas sizes`, async () => {
    assert.equal(emptyMessages.length, 2);
    const message = emptyMessages[index];
    const f = await fixture({}, (key) => key === 'profiles.empty' ? message : key);
    try {
      const canvas = f.canvases.at(-1), ctx = canvas.renderContext;
      ctx.measureText = (text) => ({ width: [...text].reduce((sum, glyph) => sum
        + (/\p{Script=Han}/u.test(glyph) ? 13 : /[il .,]/u.test(glyph) ? 3.5 : 7.5), 0) });
      for (const width of [390, 240, 150]) {
        canvas.parentElement.clientWidth = width;
        canvas.parentElement.clientHeight = 200;
        f.observers[0].callback();
        const lines = ctx.textPlacements;
        assert.equal(lines.map(({ text }) => text).join('').replace(/\s/g, ''), message.replace(/\s/g, ''));
        assert.equal((lines[0].y + lines.at(-1).y) / 2, 100);
        for (const line of lines) {
          assert.equal(line.x, width / 2);
          assert.equal(line.font, '13px "Segoe UI", sans-serif');
          assert.ok(ctx.measureText(line.text).width <= width - 32);
          assert.ok(line.y >= 13 && line.y <= 187);
        }
        if (language === 'en' || width <= 240) assert.ok(lines.length > 1);
      }
    } finally { f.view.unmount(); }
  });
}

test('late summary progress and completion cannot overwrite the new dataset', async () => {
  const f = await fixture();
  await f.summaryCreated(0, 'summary-A');
  f.changeDataset('B');
  await f.summaryCreated(1, 'summary-B');
  await f.resolve('watchers', 1, summary(2));
  f.store.set({ llmWindows: [windowOf('B-ion', 20, 21)] });
  await flush();
  await f.resolve('curvePosts', 0, exact('B-ion'));
  f.queues.watchers[0].options.onProgress({ message: 'obsolete progress', progress: 0.7 });
  assert.equal(f.status, 'job.done');
  await f.resolve('watchers', 0, summary(0));
  assert.match(f.table, /B-ion/);
  assert.equal(f.status, 'job.done');
  f.el('.rate-input').value = '0';
  await f.el('.rate-input').fire('change');
  assert.ok(f.canvasText.includes('profiles.axis.time'));
  assert.ok(f.queues.cancelled.includes('summary-A'));
  f.view.unmount();
});

test('new dataset summary and curve pumping proceed while the old requests remain hung', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('old-ion', 10, 11)] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 1);
  f.changeDataset('B');
  assert.equal(f.queues.summaryPosts.length, 2);
  f.store.set({ llmWindows: [windowOf('new-ion', 20, 21)] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 2);
  await f.resolve('curvePosts', 1, exact('new-ion'));
  assert.match(f.table, /new-ion/);
  await f.resolve('curvePosts', 0, exact('old-ion'));
  assert.doesNotMatch(f.table, /old-ion/);
  await f.summaryCreated(0, 'late-A');
  assert.ok(f.queues.cancelled.includes('late-A'));
  assert.equal(f.queues.watchers.length, 0);
  f.view.unmount();
});

test('unmount rejects pending summary and curve payloads and releases paint observers', async () => {
  const f = await fixture();
  await f.summaryCreated(0, 'summary-A');
  f.store.set({ llmWindows: [windowOf('old-ion', 10, 11)] });
  await flush();
  const detached = f.container.children[0];
  f.view.unmount();
  assert.equal(f.observers[0].disconnected, true);
  assert.equal(f.frames.size, 0);
  f.view.mount(f.container);
  await f.resolve('curvePosts', 0, exact('old-ion'));
  await f.resolve('watchers', 0, summary());
  assert.equal(f.table, '');
  assert.equal(detached.querySelector('.curve-table-wrap').textContent, '');
  assert.equal(f.status, 'status.working');
  assert.equal(f.queues.summaryPosts.length, 2);
  f.store.set({ llmWindows: [windowOf('new-ion', 20, 21)] });
  await flush();
  await f.resolve('curvePosts', 1, exact('new-ion'));
  assert.match(f.table, /new-ion/);
  f.view.unmount();
});

test('clearing curves invalidates in-flight results and permits a fresh pump immediately', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('old-ion', 10, 11)] });
  await flush();
  await f.el('.btn-clear').fire('click');
  f.store.set({ llmWindows: [windowOf('new-ion', 20, 21)] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 2);
  await f.resolve('curvePosts', 1, exact('new-ion'));
  await f.resolve('curvePosts', 0, exact('old-ion'));
  assert.match(f.table, /new-ion/);
  assert.doesNotMatch(f.table, /old-ion/);
  await f.summaryCreated(0, 'cleared-summary');
  assert.ok(f.queues.cancelled.includes('cleared-summary'));
  await f.el('.btn-clear').fire('click');
  assert.equal(f.table, '');
  assert.deepEqual(f.canvasText, ['profiles.empty']);
  f.view.unmount();
});

test('clearing during the final curve payload fetch prevents restored curves', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  await f.resolve('curvePosts', 0, { job_id: 'curve-job' });
  await f.resolve('watchers', 0, { status: 'succeeded', result: {} });
  assert.equal(f.queues.curveGets.length, 1);
  await f.el('.btn-clear').fire('click');
  assert.equal(f.queues.curveGets[0].options.signal.aborted, true);
  await f.resolve('curveGets', 0, exact('ion'));
  assert.equal(f.table, '');
  assert.deepEqual(f.canvasText, ['profiles.empty']);
  f.view.unmount();
});

test('a stale curve job returned after switching dataset is cancelled without being watched', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('old-ion', 10, 11)] });
  await flush();
  f.changeDataset('B');
  await f.resolve('curvePosts', 0, { job_id: 'stale-curve-job' });
  assert.ok(f.queues.cancelled.includes('stale-curve-job'));
  assert.equal(f.queues.watchers.length, 0);
  assert.equal(f.table, '');
  f.view.unmount();
});

test('queued and live LLM windows are consumed once across remounts', async () => {
  const f = await fixture({ llmWindows: [windowOf('queued-ion', 10, 11)] });
  assert.equal(f.store.llmWindows.length, 0);
  assert.equal(f.queues.curvePosts.length, 1);
  await f.resolve('curvePosts', 0, exact('queued-ion'));
  f.store.set({ llmWindows: [windowOf('live-ion', 20, 21)] });
  await flush();
  assert.equal(f.store.llmWindows.length, 0);
  assert.equal(f.queues.curvePosts.length, 2);
  await f.resolve('curvePosts', 1, exact('live-ion'));
  assert.match(f.table, /queued-ion/);
  assert.match(f.table, /live-ion/);
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.queues.curvePosts.length, 2);
  assert.match(f.table, /queued-ion/);
  assert.match(f.table, /live-ion/);
  f.view.unmount();
});

test('invalid quick-add masses keep the entered value and existing curves without scheduling work', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('existing', 10, 11)] });
  await flush();
  await f.resolve('curvePosts', 0, exact('existing'));
  const cache = f.store.depthSummary, table = f.table;
  for (const value of ['', '0', '-1', 'invalid', '12junk', '0x10', 'Infinity', '1e309']) {
    f.el('.quick-mass').value = value;
    await f.el('.btn-add').fire('click');
    assert.equal(f.el('.quick-mass').value, value);
    assert.equal(f.el('.quick-mass').attrs['aria-invalid'], 'true');
    assert.equal(f.el('.quick-half').attrs['aria-invalid'], 'false');
    assert.equal(f.el('.quick-input-error').hidden, false);
    assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.mass.invalid');
    assert.equal(f.queues.curvePosts.length, 1);
    assert.equal(f.store.depthSummary, cache);
    assert.equal(f.table, table);
    assert.equal(f.status, 'job.done');
  }
  f.view.unmount();
});

test('invalid integration half-widths do not silently default or clamp the requested window', async () => {
  const f = await fixture();
  f.el('.quick-mass').value = '69';
  for (const value of ['', '0', '-1', '0.005', 'invalid', 'Infinity', '70']) {
    f.el('.quick-half').value = value;
    await f.el('.btn-add').fire('click');
    assert.equal(f.el('.quick-mass').value, '69');
    assert.equal(f.el('.quick-half').value, value);
    assert.equal(f.el('.quick-half').attrs['aria-invalid'], 'true');
    assert.equal(f.el('.quick-mass').attrs['aria-invalid'], 'false');
    assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.window.invalid');
    assert.equal(f.queues.curvePosts.length, 0);
    assert.equal(f.store.depthSummary, null);
  }
  f.view.unmount();
});

test('finite quick-add values still reject overflowed or indistinguishable bounds', async () => {
  const f = await fixture();
  for (const [mass, half] of [['1e308', '1e308'], ['1e20', '0.25']]) {
    f.el('.quick-mass').value = mass; f.el('.quick-half').value = half;
    await f.el('.btn-add').fire('click');
    assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.window.range.invalid');
    assert.equal(f.el('.quick-mass').attrs['aria-invalid'], 'true');
    assert.equal(f.el('.quick-half').attrs['aria-invalid'], 'true');
    assert.equal(f.el('.quick-mass').value, mass);
    assert.equal(f.el('.quick-half').value, half);
    assert.equal(f.queues.curvePosts.length, 0);
  }
  f.view.unmount();
});

test('corrected decimal masses accept the default half-width and clear only after valid scheduling', async () => {
  const f = await fixture();
  f.el('.quick-mass').value = '-1';
  await f.el('.btn-add').fire('click');
  assert.equal(f.el('.quick-half').value, '0.25');
  for (const selector of ['.quick-mass', '.quick-half', '.rate-input']) {
    assert.equal(f.el(selector).attrs.step, 'any');
  }
  const mass = 69.1234;
  f.el('.quick-mass').value = String(mass);
  await f.el('.btn-add').fire('click');
  assert.equal(f.queues.curvePosts.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('69.12', mass - 0.25, mass + 0.25)]);
  assert.equal(f.el('.quick-mass').value, '');
  assert.equal(f.el('.quick-half').value, '0.25');
  assert.equal(f.el('.quick-input-error').hidden, true);
  assert.equal(f.el('.quick-input-error').textContent, '');
  assert.equal(f.el('.quick-mass').attrs['aria-invalid'], 'false');
  assert.equal(f.el('.quick-half').attrs['aria-invalid'], 'false');
  f.view.unmount();
});

test('native bad-input validity is respected even when a value is numerically finite', async () => {
  const f = await fixture();
  f.el('.quick-mass').value = '69';
  const valid = f.el('.quick-mass').checkValidity;
  f.el('.quick-mass').checkValidity = () => false;
  await f.el('.btn-add').fire('click');
  assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.mass.invalid');
  assert.equal(f.queues.curvePosts.length, 0);
  f.el('.quick-mass').checkValidity = valid;
  f.el('.quick-half').checkValidity = () => false;
  await f.el('.btn-add').fire('click');
  assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.window.invalid');
  assert.equal(f.queues.curvePosts.length, 0);
  f.view.unmount();
});

test('correcting the half-width can submit with Enter without returning to the mass field', async () => {
  const f = await fixture();
  f.el('.quick-mass').value = '69'; f.el('.quick-half').value = '0';
  await f.el('.btn-add').fire('click');
  f.el('.quick-half').value = '0.25';
  let prevented = false;
  for (const listener of f.el('.quick-half').listeners.get('keydown')) {
    listener({ key: 'Enter', preventDefault() { prevented = true; } });
  }
  await flush();
  assert.equal(prevented, true);
  assert.equal(f.queues.curvePosts.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('69.00', 68.75, 69.25)]);
  assert.equal(f.el('.quick-mass').value, '');
  assert.equal(f.el('.quick-input-error').hidden, true);
  f.view.unmount();
});

test('valid quick-add input stays available when supported depth data cannot accept work', async () => {
  for (const patch of [
    { dataset: null }, { dataset: { is_depth_profile: false } },
    { dataset: { is_depth_profile: true, analysis_supported: false } }, { loadingDataset: true },
  ]) {
    const f = await fixture(patch);
    f.el('.quick-mass').value = '69';
    await f.el('.btn-add').fire('click');
    assert.equal(f.queues.curvePosts.length, 0);
    assert.equal(f.el('.quick-mass').value, '69');
    assert.equal(f.el('.quick-half').value, '0.25');
    assert.equal(f.el('.quick-mass').attrs['aria-invalid'], 'false');
    assert.equal(f.el('.quick-half').attrs['aria-invalid'], 'false');
    assert.equal(f.el('.quick-input-error').hidden, false);
    assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.unavailable');
    f.view.unmount();
  }
});

test('invalid sputter rates preserve calibration, curves and drafts through late curve updates', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('existing', 10, 11)] });
  await flush(); await f.resolve('curvePosts', 0, exact('existing'));
  f.el('.rate-input').value = '2'; await f.el('.rate-input').fire('change');
  const cache = f.store.depthSummary, table = f.table;
  for (const value of ['', '-1', 'Infinity', 'invalid', '3junk']) {
    f.el('.rate-input').value = value;
    await f.el('.rate-input').fire('change');
    assert.equal(f.el('.rate-input').value, value);
    assert.equal(f.el('.rate-input').attrs['aria-invalid'], 'true');
    assert.equal(f.el('.rate-input-error').hidden, false);
    assert.equal(f.el('.rate-input-error').textContent, 'profiles.input.rate.invalid');
    assert.equal(f.store.depthSummary, cache);
    assert.equal(f.store.depthSummary.sputterRate, 2);
    assert.equal(f.store.depthSummary.xUnit, 'depth');
    assert.equal(f.table, table);
    assert.ok(f.canvasText.includes('profiles.axis.depth'));
    assert.equal(f.queues.curvePosts.length, 1);
  }
  f.store.set({ llmWindows: [windowOf('new', 20, 21)] });
  await flush(); await f.resolve('curvePosts', 1, exact('new'));
  f.store.set({ langchange: 'en' });
  assert.equal(f.el('.rate-input').value, '3junk');
  assert.equal(f.store.depthSummary.sputterRate, 2);
  assert.equal(f.el('.rate-input-error').hidden, false);
  assert.match(f.table, /existing/); assert.match(f.table, /new/);
  f.view.unmount();
});

test('corrected sputter rate accepts decimal precision and explicit zero without new analysis work', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush(); await f.resolve('curvePosts', 0, exact('ion'));
  f.el('.rate-input').value = '-2'; await f.el('.rate-input').fire('change');
  for (const value of ['0.0012345', '0']) {
    f.el('.rate-input').value = value; await f.el('.rate-input').fire('change');
    assert.equal(f.el('.rate-input').value, value);
    assert.equal(f.store.depthSummary.sputterRate, Number(value));
    assert.equal(f.store.depthSummary.xUnit, Number(value) ? 'depth' : 'time');
    assert.equal(f.el('.rate-input').attrs['aria-invalid'], 'false');
    assert.equal(f.el('.rate-input-error').hidden, true);
    assert.equal(f.el('.rate-input-error').textContent, '');
    assert.equal(f.queues.curvePosts.length, 1);
  }
  f.view.unmount();
});

test('an in-progress sputter-rate draft survives curve redraw before committing the change', async () => {
  const f = await fixture();
  f.el('.rate-input').value = '-'; await f.el('.rate-input').fire('input');
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush(); await f.resolve('curvePosts', 0, exact('ion'));
  assert.equal(f.el('.rate-input').value, '-');
  assert.equal(f.store.depthSummary.sputterRate, 0);
  await f.el('.rate-input').fire('change');
  assert.equal(f.el('.rate-input-error').hidden, false);
  f.changeDataset('B');
  assert.equal(f.el('.rate-input').value, '0');
  assert.equal(f.el('.rate-input').attrs['aria-invalid'], 'false');
  assert.equal(f.el('.rate-input-error').hidden, true);
  f.view.unmount();
});

test('language refresh and remount retain manual curves and axis controls without API repeats', async () => {
  const f = await fixture();
  f.el('.quick-mass').value = '69';
  f.el('.quick-half').value = '0.2';
  await f.el('.btn-add').fire('click');
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('69.00', 68.8, 69.2)]);
  await f.resolve('curvePosts', 0, exact('69.00'));
  f.el('.rate-input').value = '1.75';
  await f.el('.rate-input').fire('change');
  f.el('.ctl-log').checked = false;
  await f.el('.ctl-log').fire('change');
  const cache = f.store.depthSummary;
  assert.equal(cache.sputterRate, 1.75);
  assert.equal(cache.logY, false);
  assert.equal(cache.xUnit, 'depth');
  f.store.set({ langchange: 'en' });
  assert.match(f.table, /69\.00/);
  assert.equal(f.queues.curvePosts.length, 1);
  assert.equal(f.queues.summaryPosts.length, 1);
  f.view.unmount();
  assert.equal(f.store.depthSummary, cache);
  f.view.mount(f.container);
  assert.match(f.table, /69\.00/);
  assert.equal(f.el('.rate-input').value, '1.75');
  assert.equal(f.el('.ctl-log').checked, false);
  assert.ok(f.canvasText.includes('profiles.axis.depth'));
  assert.equal(f.queues.curvePosts.length, 1);
  assert.equal(f.queues.summaryPosts.length, 1);
  // The cancelled summary cannot replace the restored cache when it returns.
  await f.summaryCreated(0, 'late-summary');
  assert.equal(f.store.depthSummary, cache);
  assert.match(f.table, /69\.00/);
  f.view.unmount();
});

test('an accepted quick-add half-width survives a same-dataset language remount and governs the next exact window', async (context) => {
  const f = await fixture(); context.after(() => f.view.unmount());
  f.el('.quick-mass').value = '69'; f.el('.quick-half').value = '0.05';
  await f.el('.btn-add').fire('click'); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('69.00', 68.95, 69.05)]);
  await f.resolve('curvePosts', 0, exact('69.00'));
  const cache = f.store.depthSummary, revision = f.store.datasetRevision;
  assert.equal(cache.quickHalfWidth, 0.05);
  f.store.set({ langchange: 'en' }); f.view.unmount(); f.view.mount(f.container);
  assert.equal(f.store.datasetRevision, revision); assert.equal(f.store.depthSummary, cache);
  assert.equal(f.el('.quick-half').value, '0.05'); assert.equal(f.queues.curvePosts.length, 1);
  f.el('.quick-mass').value = '70'; await f.el('.btn-add').fire('click'); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[1].windows)), [windowOf('70.00', 69.95, 70.05)]);
  await f.resolve('curvePosts', 1, exact('70.00'));
  assert.equal(f.store.depthSummary.quickHalfWidth, 0.05);
  assert.deepEqual(Array.from(f.store.depthSummary.curves[0].window), [68.95, 69.05]);
});

test('invalid or merely typed half-width drafts never replace the last accepted value across remount', async (context) => {
  const f = await fixture(); context.after(() => f.view.unmount());
  f.el('.quick-mass').value = '69'; f.el('.quick-half').value = '0.05';
  await f.el('.btn-add').fire('click'); await flush(); await f.resolve('curvePosts', 0, exact('69.00'));
  const cache = f.store.depthSummary;
  for (const draft of ['', '0', '0.001', '-1', '2', 'not-a-number', '1e309']) {
    f.el('.quick-mass').value = '0.5'; f.el('.quick-half').value = draft;
    await f.el('.btn-add').fire('click'); await flush();
    assert.equal(f.el('.quick-half').value, draft);
    assert.equal(f.queues.curvePosts.length, 1); assert.equal(cache.quickHalfWidth, 0.05);
    f.view.unmount(); f.view.mount(f.container);
    assert.equal(f.el('.quick-half').value, '0.05'); assert.equal(f.store.depthSummary, cache);
  }
  f.el('.quick-half').value = '0.125';
  f.view.unmount(); f.view.mount(f.container);
  assert.equal(f.el('.quick-half').value, '0.05', 'a valid draft is not an accepted integration parameter');
  assert.equal(f.queues.curvePosts.length, 1);
});

test('rejected submissions preserve the previous half-width while accepted backend failures retain it for remount and retry', async (context) => {
  const f = await fixture(); context.after(() => f.view.unmount());
  f.el('.quick-mass').value = '69'; f.el('.quick-half').value = '0.05';
  await f.el('.btn-add').fire('click'); await flush(); await f.resolve('curvePosts', 0, exact('69.00'));
  f.store.loadingDataset = true;
  f.el('.quick-mass').value = '70'; f.el('.quick-half').value = '0.125';
  await f.el('.btn-add').fire('click'); await flush();
  assert.equal(f.queues.curvePosts.length, 1);
  assert.equal(f.store.depthSummary.quickHalfWidth, 0.05);
  assert.equal(f.el('.quick-input-error').textContent, 'profiles.input.unavailable');
  f.store.loadingDataset = false;
  await f.el('.btn-add').fire('click'); await flush();
  const requested = windowOf('70.00', 69.875, 70.125);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[1].windows)), [requested]);
  await f.reject('curvePosts', 1, 'backend unavailable');
  const cache = f.store.depthSummary;
  assert.equal(cache.quickHalfWidth, 0.125);
  assert.deepEqual(JSON.parse(JSON.stringify(cache.failedWindows)), [
    ['70.00', { lo: requested.lo, hi: requested.hi, error: 'backend unavailable' }],
  ]);
  assert.deepEqual(Array.from(cache.curves[0].window), [68.95, 69.05]);
  f.store.set({ langchange: 'en' }); f.view.unmount(); f.view.mount(f.container); await flush();
  assert.equal(f.el('.quick-half').value, '0.125');
  assert.equal(f.store.depthSummary, cache);
  assert.equal(f.el('.curve-error').hidden, false);
  assert.equal(f.queues.curvePosts.length, 2, 'a remount does not silently repeat the failed request');
  await f.el('.btn-curve-retry').fire('click'); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[2].windows)), [requested]);
  await f.resolve('curvePosts', 2, exact('70.00'));
  assert.equal(f.store.depthSummary.quickHalfWidth, 0.125);
  assert.equal(f.store.depthSummary.failedWindows.length, 0);
  assert.equal(f.el('.curve-error').hidden, true);
});

test('a new dataset revision cannot restore the previous sample accepted half-width or curves', async (context) => {
  const f = await fixture(); context.after(() => f.view.unmount());
  f.el('.quick-mass').value = '69'; f.el('.quick-half').value = '0.05';
  await f.el('.btn-add').fire('click'); await flush(); await f.resolve('curvePosts', 0, exact('69.00'));
  const staleCache = f.store.depthSummary;
  f.view.unmount(); f.changeDataset('B');
  f.store.depthSummary = staleCache;
  f.view.mount(f.container);
  assert.equal(f.el('.quick-half').value, '0.25'); assert.equal(f.table, '');
  assert.equal(f.el('.rate-input').value, '0'); assert.equal(f.el('.ctl-log').checked, true);
  assert.equal(f.queues.curvePosts.length, 1);
});

test('explicit curve clear retains the accepted half-width without restoring cleared curves on remount', async (context) => {
  const f = await fixture(); context.after(() => f.view.unmount());
  f.el('.quick-mass').value = '69'; f.el('.quick-half').value = '0.05';
  await f.el('.btn-add').fire('click'); await flush(); await f.resolve('curvePosts', 0, exact('69.00'));
  await f.el('.btn-clear').fire('click');
  assert.equal(f.store.depthSummary.curves.length, 0); assert.equal(f.store.depthSummary.quickHalfWidth, 0.05);
  f.view.unmount(); f.view.mount(f.container); await flush();
  assert.equal(f.table, ''); assert.equal(f.status, 'status.ready');
  assert.equal(f.el('.quick-half').value, '0.05'); assert.equal(f.queues.curvePosts.length, 1);
});

test('curve guidance switches between import instructions and actual chart gestures', async () => {
  const f = await fixture();
  assert.equal(f.el('.curve-guidance').textContent, 'profiles.empty');
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  assert.equal(f.el('.curve-guidance').textContent, 'profiles.empty', 'Queued work is not yet a visible curve');
  await f.resolve('curvePosts', 0, exact('ion'));
  assert.equal(f.el('.curve-guidance').textContent, 'profiles.ready.hint');
  const cache = f.store.depthSummary;
  f.store.set({ langchange: 'en' });
  assert.equal(f.el('.curve-guidance').textContent, 'profiles.ready.hint');
  assert.equal(f.store.depthSummary, cache);
  assert.equal(f.queues.curvePosts.length, 1);
  await f.el('.btn-clear').fire('click');
  assert.equal(f.el('.curve-guidance').textContent, 'profiles.empty');
  assert.equal(f.table, '');
  f.view.unmount();
});

test('language changes and remount translate guidance while retaining exact curves and parameters', async () => {
  let language = 'zh';
  const messages = {
    zh: { 'profiles.ready.hint': '滚轮缩放；拖动平移；双击复位。', 'profiles.empty': '加载深度数据后生成曲线。' },
    en: { 'profiles.ready.hint': 'Scroll to zoom; drag to pan; double-click to reset.', 'profiles.empty': 'Load depth data and generate curves.' },
  };
  const f = await fixture({}, (key) => messages[language][key] || key);
  assert.equal(f.el('.curve-guidance').textContent, messages.zh['profiles.empty']);
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush(); await f.resolve('curvePosts', 0, exact('ion'));
  f.el('.rate-input').value = '0.2'; await f.el('.rate-input').fire('change');
  const cache = f.store.depthSummary;
  const counts = cache.curves[0].payload.intensity;
  assert.equal(f.el('.curve-guidance').textContent, messages.zh['profiles.ready.hint']);
  language = 'en'; f.store.set({ langchange: 'en' });
  assert.equal(f.el('.curve-guidance').textContent, messages.en['profiles.ready.hint']);
  f.view.unmount(); f.view.mount(f.container);
  assert.equal(f.el('.curve-guidance').textContent, messages.en['profiles.ready.hint']);
  assert.equal(f.store.depthSummary, cache);
  assert.equal(f.store.depthSummary.curves[0].payload.intensity, counts);
  assert.deepEqual(Array.from(counts), [2, 3, 4]);
  assert.equal(f.el('.rate-input').value, '0.2');
  assert.equal(f.queues.curvePosts.length, 1);
  assert.equal(f.queues.summaryPosts.length, 1);
  await f.el('.btn-clear').fire('click');
  assert.equal(f.el('.curve-guidance').textContent, messages.en['profiles.empty']);
  f.view.unmount();
});

test('cleared curves remain cleared after remount and report a ready status', async () => {
  const f = await fixture({ selectedPeaks: [{ mass: 10.5, mass_low: 10, mass_high: 11, ion_label: 'ion' }] });
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  await f.resolve('curvePosts', 0, exact('ion'));
  await f.el('.btn-clear').fire('click');
  assert.equal(f.status, 'status.ready');
  assert.equal(f.store.depthSummary.curves.length, 0);
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.table, '');
  assert.equal(f.status, 'status.ready');
  assert.equal(f.queues.curvePosts.length, 1);
  assert.equal(f.queues.summaryPosts.length, 1);
  f.view.unmount();
});

test('selection changes during summary loading use the latest selected windows', async () => {
  const f = await fixture();
  await f.summaryCreated(0, 'summary');
  f.store.set({ selectedPeaks: [{ mass: 10.5, mass_low: 10, mass_high: 11, ion_label: 'old' }] });
  await flush();
  f.store.set({ selectedPeaks: [{ mass: 20.5, mass_low: 20, mass_high: 21, ion_label: 'new' }] });
  await flush();
  await f.resolve('watchers', 0, summary());
  assert.equal(f.queues.curvePosts.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('new', 20, 21)]);
  await f.resolve('curvePosts', 0, exact('new'));
  for (const request of f.queues.curvePosts) {
    assert.ok(request.windows.every((window) => window.label === 'new'));
  }
  f.view.unmount();
});

test('switching dataset clears cached curves and per-sample sputter settings', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('A-ion', 10, 11)] });
  await flush();
  await f.resolve('curvePosts', 0, exact('A-ion'));
  f.el('.rate-input').value = '3';
  await f.el('.rate-input').fire('change');
  assert.equal(f.store.depthSummary.curves.length, 1);
  f.changeDataset('B');
  assert.equal(f.store.depthSummary, null);
  assert.equal(f.table, '');
  assert.equal(f.el('.rate-input').value, '0');
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.table, '');
  assert.equal(f.el('.rate-input').value, '0');
  assert.equal(f.el('.ctl-log').checked, true);
  assert.equal(f.store.depthSummary, null);
  f.view.unmount();
});

test('restored selection skips completed windows and still accepts new selections', async () => {
  const selected = { mass: 10.5, mass_low: 10, mass_high: 11, ion_label: 'ion' };
  const f = await fixture({ selectedPeaks: [selected] });
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  await f.resolve('curvePosts', 0, exact('ion'));
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.queues.curvePosts.length, 1);
  assert.match(f.table, /ion/);
  f.store.set({ selectedPeaks: [{ ...selected, mass_low: 9, mass_high: 12 }] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 2);
  await f.resolve('curvePosts', 1, exact('ion'));
  assert.match(f.table, /9\.000/);
  assert.match(f.table, /12\.000/);
  assert.equal(f.store.depthSummary.curves.length, 1);
  f.view.unmount();
});

test('latest same-label integration window supersedes pending earlier results', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  f.store.set({ llmWindows: [windowOf('ion', 20, 21), windowOf('ion', 30, 31)] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 1);
  await f.resolve('curvePosts', 0, exact('ion', [100, 100, 100]));
  assert.equal(f.table, '');
  assert.equal(f.queues.curvePosts.length, 2);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[1].windows)), [windowOf('ion', 30, 31)]);
  await f.resolve('curvePosts', 1, exact('ion', [2, 3, 4]));
  assert.match(f.table, /30\.5000/);
  assert.match(f.table, /30\.000/);
  assert.match(f.table, /31\.000/);
  assert.doesNotMatch(f.table, /10\.000/);
  assert.equal(f.el('.curve-table-wrap').querySelectorAll('tbody')[0].children.length, 1);
  f.view.unmount();
});

test('stale errors cannot replace the current dataset status', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('old-ion', 10, 11)] });
  await flush();
  f.changeDataset('B');
  f.store.set({ llmWindows: [windowOf('new-ion', 20, 21)] });
  await flush();
  await f.resolve('curvePosts', 1, exact('new-ion'));
  await f.reject('curvePosts', 0, 'obsolete curve failure');
  await f.reject('summaryPosts', 0, 'obsolete summary failure');
  assert.equal(f.status, 'job.done');
  assert.match(f.table, /new-ion/);
  f.view.unmount();
});

test('single-cycle mount explains the depth requirement and never starts depth analysis', async () => {
  const f = await fixture({ dataset: { name: 'surface', is_depth_profile: false } });
  assert.equal(f.status, 'profiles.need.depth');
  assert.equal(f.queues.summaryPosts.length, 0);
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 0);
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.status, 'profiles.need.depth');
  assert.equal(f.queues.summaryPosts.length, 0);
  f.view.unmount();
});

test('three selected peaks waiting on summary are integrated in exactly one batch', async () => {
  const f = await fixture();
  await f.summaryCreated(0, 'summary');
  f.store.set({ selectedPeaks: [10, 20, 30].map((mass) => ({
    mass, mass_low: mass - 0.1, mass_high: mass + 0.1, ion_label: `ion-${mass}`,
  })) });
  await f.resolve('watchers', 0, summary());
  assert.equal(f.queues.curvePosts.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [10, 20, 30]
    .map((mass) => windowOf(`ion-${mass}`, mass - 0.1, mass + 0.1)));
  await f.resolve('curvePosts', 0, {
    cycles: [0, 1, 2], sputter_interval_s: 2,
    curves: { 'ion-10': [2, 3, 4], 'ion-20': [3, 4, 5], 'ion-30': [4, 5, 6] },
  });
  assert.equal(f.queues.curvePosts.length, 1);
  assert.match(f.table, /ion-10/);
  assert.match(f.table, /ion-20/);
  assert.match(f.table, /ion-30/);
  f.view.unmount();
});

test('three synchronous advised windows are integrated in one batch with the latest duplicate bounds', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('a', 10, 11), windowOf('b', 20, 21), windowOf('c', 30, 31)] });
  f.store.set({ llmWindows: [windowOf('a', 9, 12)] });
  assert.equal(f.queues.curvePosts.length, 0);
  await flush();
  assert.equal(f.queues.curvePosts.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [
    windowOf('a', 9, 12), windowOf('b', 20, 21), windowOf('c', 30, 31),
  ]);
  f.view.unmount();
});

const manyWindows = (count) => Array.from({ length: count }, (_, index) => windowOf(`ion-${index}`, index + 1, index + 1.1));
const batchCurves = (windows) => ({ cycles: [0, 1, 2], sputter_interval_s: 2,
  curves: Object.fromEntries(windows.map(({ label, lo }) => [label, [lo, lo + 1, lo + 2]])) });

for (const count of [149, 256]) {
  test(`${count} advised windows complete through bounded 128-window RAW jobs without dropping queued curves`, async () => {
    const f = await fixture();
    const windows = manyWindows(count);
    f.store.set({ llmWindows: windows }); await flush();
    const batches = Math.ceil(count / 128);
    for (let index = 0; index < batches; index++) {
      const posted = f.queues.curvePosts[index].windows;
      assert.equal(posted.length, Math.min(128, count - index * 128));
      assert.deepEqual(JSON.parse(JSON.stringify(posted)), windows.slice(index * 128, (index + 1) * 128));
      await f.resolve('curvePosts', index, { job_id: `raw-${index}` });
      await f.resolve('watchers', index, { status: 'succeeded', result: {} });
      await f.resolve('curveGets', index, batchCurves(posted));
    }
    assert.equal(f.queues.curvePosts.length, batches);
    assert.equal(f.store.depthSummary.curves.length, count);
    assert.deepEqual(Array.from(f.store.depthSummary.curves, (curve) => curve.label), windows.map(({ label }) => label));
    for (const curve of f.store.depthSummary.curves) {
      const original = windows.find(({ label }) => label === curve.label);
      assert.deepEqual(Array.from(curve.window), [original.lo, original.hi]);
      assert.deepEqual(Array.from(curve.payload.intensity), [original.lo, original.lo + 1, original.lo + 2]);
    }
    assert.equal(f.status, 'job.done');
    f.view.unmount();
  });
}

test('bounded batches retain queued edits and new windows while same-label in-flight changes publish only the latest bounds', async () => {
  const f = await fixture();
  const windows = manyWindows(149);
  f.store.set({ llmWindows: windows }); await flush();
  f.store.set({ llmWindows: [windowOf('ion-0', 1000, 1001), windowOf('ion-128', 2000, 2001),
    windowOf('added', 3000, 3001), windows[1]] });
  await f.resolve('curvePosts', 0, batchCurves(f.queues.curvePosts[0].windows));
  assert.equal(f.store.depthSummary.curves.some(({ label }) => label === 'ion-0'), false);
  const second = f.queues.curvePosts[1].windows;
  assert.equal(second.length, 23);
  assert.deepEqual(JSON.parse(JSON.stringify(second.find(({ label }) => label === 'ion-128'))), windowOf('ion-128', 2000, 2001));
  assert.deepEqual(JSON.parse(JSON.stringify(second.find(({ label }) => label === 'ion-0'))), windowOf('ion-0', 1000, 1001));
  f.store.set({ llmWindows: [windowOf('ion-128', 4000, 4001), windowOf('later', 5000, 5001)] });
  await f.resolve('curvePosts', 1, batchCurves(second));
  assert.equal(f.store.depthSummary.curves.some(({ label }) => label === 'ion-128'), false);
  const third = f.queues.curvePosts[2].windows;
  assert.deepEqual(JSON.parse(JSON.stringify(third)), [windowOf('ion-128', 4000, 4001), windowOf('later', 5000, 5001)]);
  await f.resolve('curvePosts', 2, batchCurves(third));
  assert.equal(f.queues.curvePosts.length, 3);
  const curves = f.store.depthSummary.curves;
  assert.equal(curves.length, 151);
  assert.equal(new Set(curves.map(({ label }) => label)).size, 151);
  assert.deepEqual(Array.from(curves.find(({ label }) => label === 'ion-0').window), [1000, 1001]);
  assert.deepEqual(Array.from(curves.find(({ label }) => label === 'ion-128').window), [4000, 4001]);
  assert.equal(curves.filter(({ label }) => label === 'ion-1').length, 1);
  f.view.unmount();
});

test('149 windows retain a visible partial failure after the remaining 21 succeed and recover only on explicit retry', async () => {
  const f = await fixture();
  let activities = [];
  const unsubscribe = f.subscribeActivity((snapshot) => { activities = snapshot; });
  const windows = manyWindows(149);
  f.store.set({ llmWindows: windows }); await flush();
  await f.reject('curvePosts', 0, 'first scan failed');
  assert.equal(f.el('.curve-error').hidden, false);
  assert.equal(f.el('.curve-error').attrs.role, 'alert');
  assert.match(f.el('.curve-error-message').textContent, /profiles.curves.partial \(128\).*first scan failed/);
  assert.equal(f.el('.btn-curve-retry').disabled, true);
  assert.equal(f.queues.curvePosts[1].windows.length, 21);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[1].windows)), windows.slice(128));
  await f.resolve('curvePosts', 1, batchCurves(f.queues.curvePosts[1].windows));
  const batches = activities.filter((record) => record.kind === 'depth_batch');
  assert.equal(batches.length, 2);
  assert.deepEqual(Array.from(batches, (record) => record.status), ['failed', 'succeeded']);
  assert.equal(f.store.depthSummary.curves.length, 21);
  assert.equal(f.queues.curvePosts.length, 2);
  assert.equal(f.status, 'profiles.curves.partial');
  assert.equal(f.el('.curve-error').hidden, false);
  assert.equal(f.el('.btn-curve-retry').disabled, false);
  await flush(); assert.equal(f.queues.curvePosts.length, 2); // No automatic retry loop.
  await f.el('.btn-curve-retry').fire('click'); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[2].windows)), windows.slice(0, 128));
  await f.resolve('curvePosts', 2, { job_id: 'retry-failed-128' });
  await f.resolve('watchers', 0, { status: 'succeeded', result: {} });
  await f.resolve('curveGets', 0, batchCurves(f.queues.curvePosts[2].windows));
  assert.equal(f.store.depthSummary.curves.length, 149);
  assert.equal(f.store.depthSummary.failedWindows.length, 0);
  assert.equal(f.el('.curve-error').hidden, true);
  assert.equal(f.status, 'job.done');
  assert.equal(f.queues.curvePosts.length, 3);
  unsubscribe();
  f.view.unmount();
});

test('failed batch retry retains only unsuperseded bounds and the latest queued replacement succeeds independently', async () => {
  const f = await fixture();
  const windows = manyWindows(149);
  f.store.set({ llmWindows: windows }); await flush();
  f.store.set({ llmWindows: [windowOf('ion-0', 1000, 1001)] });
  await f.reject('curvePosts', 0, 'failed original batch');
  assert.equal(f.store.depthSummary.failedWindows.length, 127);
  assert.equal(f.store.depthSummary.failedWindows.some(([label]) => label === 'ion-0'), false);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[1].windows.at(-1))), windowOf('ion-0', 1000, 1001));
  await f.resolve('curvePosts', 1, batchCurves(f.queues.curvePosts[1].windows));
  assert.equal(f.status, 'profiles.curves.partial');
  await f.el('.btn-curve-retry').fire('click'); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[2].windows)), windows.slice(1, 128));
  await f.resolve('curvePosts', 2, batchCurves(f.queues.curvePosts[2].windows));
  assert.equal(f.store.depthSummary.curves.length, 149);
  assert.deepEqual(Array.from(f.store.depthSummary.curves.find(({ label }) => label === 'ion-0').window), [1000, 1001]);
  assert.equal(f.el('.curve-error').hidden, true);
  f.view.unmount();
});

test('failed-window feedback and retry survive a same-dataset remount without repeating successful curves', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: manyWindows(149) }); await flush();
  await f.reject('curvePosts', 0, 'batch error');
  await f.resolve('curvePosts', 1, batchCurves(f.queues.curvePosts[1].windows));
  f.view.unmount(); f.view.mount(f.container); await flush();
  assert.equal(f.queues.curvePosts.length, 2);
  assert.equal(f.status, 'profiles.curves.partial');
  assert.equal(f.el('.curve-error').hidden, false);
  assert.match(f.el('.curve-error-message').textContent, /128.*batch error/);
  await f.el('.btn-curve-retry').fire('click'); await flush();
  assert.equal(f.queues.curvePosts[2].windows.length, 128);
  await f.resolve('curvePosts', 2, batchCurves(f.queues.curvePosts[2].windows));
  assert.equal(f.store.depthSummary.curves.length, 149);
  assert.equal(f.status, 'job.done');
  f.view.unmount();
});

test('failed asynchronous job exposes retry but a cancelled retry keeps the warning until explicit clear', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] }); await flush();
  await f.resolve('curvePosts', 0, { job_id: 'failed-job' });
  await f.resolve('watchers', 0, { status: 'failed', error: 'RAW scan failed' });
  assert.equal(f.el('.curve-error').hidden, false);
  assert.match(f.el('.curve-error-message').textContent, /RAW scan failed/);
  await f.el('.btn-curve-retry').fire('click'); await flush();
  await f.resolve('curvePosts', 1, { job_id: 'cancelled-retry' });
  await f.resolve('watchers', 1, { status: 'cancelled', result: null });
  assert.equal(f.el('.curve-error').hidden, false);
  assert.equal(f.el('.btn-curve-retry').disabled, false);
  assert.equal(f.queues.curvePosts.length, 2);
  await f.el('.btn-clear').fire('click');
  assert.equal(f.el('.curve-error').hidden, true);
  assert.equal(f.store.depthSummary.failedWindows.length, 0);
  assert.equal(f.status, 'status.ready');
  f.view.unmount();
});

test('dataset replacement discards failed-window retries and ignores their late errors', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('old', 10, 11)] }); await flush();
  await f.reject('curvePosts', 0, 'original failure');
  await f.el('.btn-curve-retry').fire('click'); await flush();
  f.changeDataset('B');
  f.store.set({ llmWindows: [windowOf('new', 20, 21)] }); await flush();
  await f.resolve('curvePosts', 2, exact('new'));
  await f.reject('curvePosts', 1, 'late retry failure');
  assert.equal(f.el('.curve-error').hidden, true);
  assert.equal(f.store.depthSummary.failedWindows.length, 0);
  assert.equal(f.status, 'job.done');
  assert.match(f.table, /new/);
  assert.doesNotMatch(f.table, /old/);
  f.view.unmount();
});

test('clearing a bounded submission cancels its late job and discards every unsubmitted window', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: manyWindows(256) }); await flush();
  await f.el('.btn-clear').fire('click');
  await f.resolve('curvePosts', 0, { job_id: 'cleared-raw' });
  assert.deepEqual(f.queues.cancelled, ['cleared-raw']);
  assert.equal(f.queues.curvePosts.length, 1);
  assert.equal(f.queues.watchers.length, 0);
  assert.equal(f.table, '');
  f.store.set({ llmWindows: [windowOf('fresh', 10, 11)] }); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[1].windows)), [windowOf('fresh', 10, 11)]);
  await f.resolve('curvePosts', 1, exact('fresh'));
  assert.equal(f.store.depthSummary.curves.length, 1);
  f.view.unmount();
});

test('queued microtasks are discarded on clear, unmount and dataset replacement', async () => {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('clear-me', 10, 11)] });
  await f.el('.btn-clear').fire('click');
  await flush();
  assert.equal(f.queues.curvePosts.length, 0);
  f.store.set({ llmWindows: [windowOf('unmount-me', 20, 21)] });
  f.view.unmount();
  await flush();
  assert.equal(f.queues.curvePosts.length, 0);
  f.view.mount(f.container);
  f.store.set({ llmWindows: [windowOf('old-dataset', 30, 31)] });
  f.changeDataset('B');
  f.store.set({ llmWindows: [windowOf('new-dataset', 40, 41)] });
  await flush();
  assert.equal(f.queues.curvePosts.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(f.queues.curvePosts[0].windows)), [windowOf('new-dataset', 40, 41)]);
  await f.resolve('curvePosts', 0, exact('new-dataset'));
  assert.match(f.table, /new-dataset/);
  f.view.unmount();
});

test('a zero-valued profile draws finite baseline coordinates in linear mode', async () => {
  const f = await fixture();
  try {
    f.store.set({ llmWindows: [windowOf('zero-ion', 10, 11)] });
    await flush();
    await f.resolve('curvePosts', 0, exact('zero-ion', [0, 0, 0]));
    f.el('.ctl-log').checked = false;
    await f.el('.ctl-log').fire('change');
    const points = f.canvases.at(-1).renderContext.points;
    assert.equal(points.length, 3);
    assert.ok(points.every((point) => point.every(Number.isFinite)));
    assert.equal(new Set(points.map((point) => point[1])).size, 1);
    assert.ok(points[0][0] < points[1][0] && points[1][0] < points[2][0]);
    assert.match(f.table, /zero-ion/);
  } finally { f.view.unmount(); }
});

async function plottedFixture(values = [2, 3, 4]) {
  const f = await fixture();
  f.store.set({ llmWindows: [windowOf('ion', 10, 11)] });
  await flush();
  await f.resolve('curvePosts', 0, exact('ion', values));
  return f;
}

function displayed(f) {
  const data = f.canvases.at(-1).dataset;
  return { x: JSON.parse(data.xRange), y: JSON.parse(data.yRange), unit: data.xUnit, scale: data.yScale };
}

async function setRanges(f, xMin, xMax, yMin, yMax) {
  for (const [name, value] of [['x-min', xMin], ['x-max', xMax], ['y-min', yMin], ['y-max', yMax]]) {
    f.el(`.axis-${name}`).value = String(value);
  }
  await f.el('.btn-axis-apply').fire('click');
}

function pointer(f, name, patch = {}) {
  const canvas = f.canvases.at(-1);
  const event = { target: canvas, offsetX: 180, offsetY: 80, pointerId: 1, button: 0,
    preventDefault() { this.prevented = true; }, ...patch };
  for (const callback of canvas.listeners.get(name) || []) callback(event);
  return event;
}

test('explicit ranges, invalid input, automatic reset and no-data controls are observable', async () => {
  const f = await fixture();
  try {
    for (const selector of ['.axis-x-min', '.axis-y-min', '.btn-axis-apply', '.btn-axis-reset', '.ctl-log']) {
      assert.equal(f.el(selector).disabled, true);
    }
    f.store.set({ llmWindows: [windowOf('ion', 10, 11)] }); await flush();
    await f.resolve('curvePosts', 0, exact('ion'));
    assert.equal(f.el('.btn-axis-apply').disabled, false);
    const auto = displayed(f);
    const dataBefore = JSON.stringify(f.store.depthSummary.curves);
    await setRanges(f, 0.5, 3, 2, 100);
    assert.deepEqual(displayed(f), { x: [0.5, 3], y: [2, 100], unit: 'time', scale: 'log' });
    const accepted = displayed(f);
    for (const args of [[3, 0.5, 2, 100], [0.5, 3, 0, 100], ['', 3, 2, 100], [0.5, Infinity, 2, 100]]) {
      await setRanges(f, ...args);
      assert.deepEqual(displayed(f), accepted);
      assert.equal(f.el('.axis-feedback').textContent, 'profiles.axis.invalid.log');
    }
    await f.el('.btn-axis-reset').fire('click');
    assert.deepEqual(displayed(f), auto);
    assert.equal(JSON.stringify(f.store.depthSummary.curves), dataBefore);
    assert.equal(f.queues.curvePosts.length, 1);
  } finally { f.view.unmount(); }
});

test('cycle/time/depth unit changes and sputter rate preserve the same manual cycle interval', async () => {
  const f = await plottedFixture();
  try {
    await setRanges(f, 1, 3, 1, 100); // time seconds at 2 s per cycle
    f.el('.axis-x-unit').value = 'cycle'; await f.el('.axis-x-unit').fire('change');
    assert.deepEqual(displayed(f).x, [0.5, 1.5]);
    f.el('.rate-input').value = '3'; await f.el('.rate-input').fire('change');
    assert.equal(displayed(f).unit, 'cycle');
    f.el('.axis-x-unit').value = 'depth'; await f.el('.axis-x-unit').fire('change');
    assert.deepEqual(displayed(f).x, [3, 9]);
    f.el('.rate-input').value = '5'; await f.el('.rate-input').fire('change');
    assert.deepEqual(displayed(f).x, [5, 15]);
    f.el('.rate-input').value = '0'; await f.el('.rate-input').fire('change');
    assert.equal(displayed(f).unit, 'time');
    assert.deepEqual(displayed(f).x, [1, 3]);
    assert.equal(f.el('.axis-x-unit').querySelector('option[value="depth"]').disabled, true);
  } finally { f.view.unmount(); }
});

test('linear zero minimum switches safely to logarithmic automatic Y while retaining X range', async () => {
  const f = await plottedFixture([0, 3, 0]);
  try {
    f.el('.ctl-log').checked = false; await f.el('.ctl-log').fire('change');
    await setRanges(f, 1, 3, 0, 20);
    f.el('.ctl-log').checked = true; await f.el('.ctl-log').fire('change');
    assert.deepEqual(displayed(f).x, [1, 3]);
    assert.ok(displayed(f).y[0] > 0);
    assert.equal(f.el('.axis-feedback').textContent, 'profiles.axis.log.zero');
    const ctx = f.canvases.at(-1).renderContext;
    assert.equal(ctx.points.length, 1);
    assert.ok(ctx.points.flat().every(Number.isFinite));
    assert.deepEqual(JSON.parse(JSON.stringify(f.store.depthSummary.curves[0].payload.intensity)), [0, 3, 0]);
    assert.equal(ctx.clips.length, 1);
  } finally { f.view.unmount(); }
});

test('ordinary plot wheel zooms both axes around the cursor and can zoom beyond automatic data bounds', async () => {
  const f = await plottedFixture();
  const near = (actual, expected) => assert.ok(Math.abs(actual - expected) <= 1e-10 * Math.max(1, Math.abs(expected)));
  try {
    await setRanges(f, 0, 4, 1, 100);
    const counts = JSON.stringify(f.store.depthSummary.curves);
    const xFraction = (180 - 66) / (300 - 66 - 16);
    const yFraction = 1 - (80 - 16) / (200 - 16 - 36);
    assert.equal(pointer(f, 'wheel', { deltaY: -100 }).prevented, true);
    const zoomed = displayed(f);
    assert.ok(zoomed.x[1] - zoomed.x[0] < 4);
    assert.ok(zoomed.y[1] / zoomed.y[0] < 100);
    near(zoomed.x[0] + xFraction * (zoomed.x[1] - zoomed.x[0]), xFraction * 4);
    near(Math.log10(zoomed.y[0]) + yFraction * Math.log10(zoomed.y[1] / zoomed.y[0]), yFraction * 2);
    pointer(f, 'wheel', { deltaY: 100 });
    near(displayed(f).x[0], 0); near(displayed(f).x[1], 4);
    near(displayed(f).y[0], 1); near(displayed(f).y[1], 100);
    pointer(f, 'wheel', { deltaY: 100 });
    assert.ok(displayed(f).x[0] < 0 && displayed(f).x[1] > 4);
    assert.ok(displayed(f).y[0] < 1 && displayed(f).y[1] > 100);
    const accepted = displayed(f);
    f.observers[0].callback();
    f.view.unmount(); f.view.mount(f.container);
    assert.deepEqual(displayed(f), accepted);
    assert.equal(JSON.stringify(f.store.depthSummary.curves), counts);
    assert.equal(f.queues.curvePosts.length, 1);
  } finally { f.view.unmount(); }
});

test('ordinary wheel over horizontal and vertical axis margins only zooms the corresponding axis', async () => {
  const f = await plottedFixture();
  try {
    for (const [offsetX, offsetY, axis] of [[180, 185, 'x'], [180, 5, 'x'], [10, 80, 'y'], [290, 80, 'y']]) {
      await setRanges(f, 0, 4, 1, 100);
      assert.equal(pointer(f, 'wheel', { offsetX, offsetY, deltaY: -100 }).prevented, true);
      const zoomed = displayed(f);
      if (axis === 'x') {
        assert.deepEqual(zoomed.y, [1, 100]);
        assert.ok(zoomed.x[1] - zoomed.x[0] < 4);
      } else {
        assert.deepEqual(zoomed.x, [0, 4]);
        assert.ok(zoomed.y[1] / zoomed.y[0] < 100);
      }
    }
    pointer(f, 'dblclick', { offsetX: 10 });
    assert.deepEqual(displayed(f).x, [0, 4]);
    assert.equal(f.store.depthSummary.axisRanges.y, null);
    pointer(f, 'wheel', { offsetX: 10, offsetY: 185, deltaY: -100 });
    assert.ok(displayed(f).x[1] - displayed(f).x[0] < 4);
    assert.ok(displayed(f).y[1] / displayed(f).y[0] < 10);
  } finally { f.view.unmount(); }
});

test('wheel modifiers isolate axes, events outside the canvas are ignored, and double click resets', async () => {
  const f = await plottedFixture();
  try {
    await setRanges(f, 0, 4, 1, 20);
    const initial = displayed(f);
    const outside = pointer(f, 'wheel', { offsetX: -10, deltaY: -100 });
    assert.equal(outside.prevented, undefined); assert.deepEqual(displayed(f), initial);
    assert.equal(pointer(f, 'wheel', { deltaY: -100, shiftKey: true }).prevented, true);
    const zoomed = displayed(f);
    assert.ok(zoomed.x[1] - zoomed.x[0] < 4);
    assert.deepEqual(zoomed.y, initial.y); // no log/exp round-trip for X-only gestures
    pointer(f, 'wheel', { deltaY: -100, altKey: true });
    assert.deepEqual(displayed(f).x, zoomed.x);
    assert.ok(displayed(f).y[1] / displayed(f).y[0] < 20);
    pointer(f, 'dblclick');
    assert.deepEqual(displayed(f).x, [0, 4]);
    assert.equal(f.store.depthSummary.axisRanges.x, null);
  } finally { f.view.unmount(); }
});

test('wheel normalizes pixel, line, page and horizontal deltas with fine trackpad increments', async () => {
  const f = await plottedFixture();
  try {
    const zoom = async (event) => {
      await setRanges(f, 0, 4, 1, 100);
      assert.equal(pointer(f, 'wheel', event).prevented, true);
      return displayed(f);
    };
    const pixels = await zoom({ deltaY: -48, deltaMode: 0 });
    assert.deepEqual(await zoom({ deltaY: -3, deltaMode: 1 }), pixels);
    assert.deepEqual(await zoom({ deltaY: -48 / 148, deltaMode: 2 }), pixels);
    assert.deepEqual(await zoom({ deltaY: 0, deltaX: -48 }), pixels);
    const fine = await zoom({ deltaY: -1 });
    assert.ok(fine.x[1] - fine.x[0] > pixels.x[1] - pixels.x[0]);
    assert.ok(fine.x[1] - fine.x[0] < 4);
    const coarse = await zoom({ deltaY: -1e6 });
    assert.ok(coarse.x[1] - coarse.x[0] < pixels.x[1] - pixels.x[0]);
    assert.ok([...coarse.x, ...coarse.y].every(Number.isFinite));
    const shift = await zoom({ deltaY: 0, deltaX: -48, shiftKey: true });
    assert.deepEqual(shift.y, [1, 100]);
    assert.deepEqual(shift.x, pixels.x);
    for (const deltaY of [0, NaN, Infinity, -Infinity]) {
      assert.equal(pointer(f, 'wheel', { deltaY }).prevented, undefined);
      assert.deepEqual(displayed(f), shift);
    }
  } finally { f.view.unmount(); }
});

test('wheel and drag use rendered canvas coordinates when its screen rectangle is scaled', async () => {
  const f = await plottedFixture();
  try {
    await setRanges(f, 0, 4, 1, 100);
    pointer(f, 'wheel', { deltaY: -100 });
    const expected = displayed(f);
    await setRanges(f, 0, 4, 1, 100);
    const canvas = f.canvases.at(-1);
    canvas.getBoundingClientRect = () => ({ left: 100, top: 50, width: 600, height: 400 });
    pointer(f, 'wheel', { clientX: 460, clientY: 210, offsetX: 360, offsetY: 160, deltaY: -100 });
    assert.deepEqual(displayed(f), expected);
    pointer(f, 'pointerdown', { clientX: 460, clientY: 210 });
    pointer(f, 'pointermove', { clientX: 500, clientY: 210 });
    pointer(f, 'pointerup');
    assert.ok(displayed(f).x[0] < expected.x[0]);
    assert.deepEqual(displayed(f).y, expected.y);
    const before = displayed(f);
    pointer(f, 'wheel', { clientX: 460, clientY: 420, deltaY: -100 });
    assert.deepEqual(displayed(f).y, before.y); // bottom X-axis in screen coordinates
    assert.ok(displayed(f).x[1] - displayed(f).x[0] < before.x[1] - before.x[0]);
  } finally { f.view.unmount(); }
});

test('no-data wheel leaves browser scrolling available', async () => {
  const f = await fixture();
  try {
    assert.equal(pointer(f, 'wheel', { deltaY: -100 }).prevented, undefined);
    assert.equal(f.canvases.at(-1).dataset.xRange, undefined);
  } finally { f.view.unmount(); }
});

test('drag pans in screen direction and stops on cancellation or scale changes', async () => {
  const f = await plottedFixture();
  try {
    await setRanges(f, 0, 4, 1, 100);
    pointer(f, 'pointerdown');
    pointer(f, 'pointermove', { offsetX: 200, offsetY: 90 });
    const panned = displayed(f);
    assert.ok(panned.x[0] < 0); assert.equal(panned.x[1] - panned.x[0], 4);
    assert.ok(panned.y[0] > 1);
    pointer(f, 'pointercancel');
    pointer(f, 'pointermove', { offsetX: 210 });
    assert.deepEqual(displayed(f), panned);
    pointer(f, 'pointerdown');
    f.el('.ctl-log').checked = false; await f.el('.ctl-log').fire('change');
    const switched = displayed(f);
    pointer(f, 'pointermove', { offsetX: 230 });
    assert.deepEqual(displayed(f), switched);
  } finally { f.view.unmount(); }
});

test('manual viewport survives curve additions and language remount but not dataset revision changes', async () => {
  const f = await plottedFixture();
  try {
    await setRanges(f, 1, 3, 1, 20);
    const expected = displayed(f);
    f.store.set({ llmWindows: [windowOf('new-ion', 20, 21)] }); await flush();
    await f.resolve('curvePosts', 1, exact('new-ion', [100, 200, 300]));
    assert.deepEqual(displayed(f), expected);
    f.view.unmount(); f.view.mount(f.container);
    assert.deepEqual(displayed(f), expected);
    const staleCache = f.store.depthSummary;
    f.view.unmount(); f.store.datasetRevision++;
    f.store.depthSummary = staleCache;
    f.view.mount(f.container);
    assert.equal(f.el('.btn-axis-apply').disabled, true);
    assert.equal(f.canvases.at(-1).dataset.xRange, undefined);
    assert.equal(f.table, '');
  } finally { f.view.unmount(); }
});

test('unmount removes every canvas interaction listener before a new view is mounted', async () => {
  const f = await plottedFixture();
  const oldCanvas = f.canvases.at(-1);
  pointer(f, 'pointerdown');
  f.view.unmount();
  assert.ok([...oldCanvas.listeners.values()].every((listeners) => listeners.length === 0));
  assert.equal(f.frames.size, 0);
  f.view.mount(f.container);
  assert.ok(f.canvases.at(-1).listeners.get('wheel').length === 1);
  f.view.unmount();
});

test('real API display offset is removed exactly once without changing response arrays or scientific counts', async () => {
  const f = await fixture();
  try {
    const payload = Object.freeze({
      cycles: Object.freeze([0, 1, 2]), sputter_interval_s: 2, display_offset: 1.0,
      curves: Object.freeze({ ion: Object.freeze([1, 2, 2001]) }),
    });
    const original = JSON.stringify(payload);
    f.store.set({ llmWindows: [windowOf('ion', 10, 11)] }); await flush();
    await f.resolve('curvePosts', 0, payload);
    const actual = () => Array.from(f.store.depthSummary.curves[0].payload.intensity);
    assert.deepEqual(actual(), [0, 1, 2000]);
    assert.notEqual(f.store.depthSummary.curves[0].payload.intensity, payload.curves.ion);
    assert.equal(f.canvases.at(-1).renderContext.points.length, 2); // true zero omitted on log axis
    assert.deepEqual(displayed(f).y, [1, 2160]);
    await setRanges(f, 1, 3, 1, 100);
    pointer(f, 'wheel', { deltaY: -100 });
    pointer(f, 'pointerdown'); pointer(f, 'pointermove', { offsetX: 200 }); pointer(f, 'pointerup');
    f.el('.ctl-log').checked = false; await f.el('.ctl-log').fire('change');
    await f.el('.btn-axis-reset').fire('click');
    assert.equal(f.canvases.at(-1).renderContext.points.length, 3); // linear displays the real zero
    assert.deepEqual(displayed(f).y, [0, 2160]);
    f.view.unmount(); f.view.mount(f.container);
    assert.deepEqual(actual(), [0, 1, 2000]); // remount does not remove offset a second time
    assert.equal(JSON.stringify(payload), original);
    assert.equal(f.queues.curvePosts.length, 1);
  } finally { f.view.unmount(); }
});

test('only an explicitly finite nonnegative numeric display offset is removed', async () => {
  for (const offset of [undefined, NaN, Infinity, -1, '1', 0, 0.5]) {
    const f = await fixture();
    try {
      f.store.set({ llmWindows: [windowOf('ion', 10, 11)] }); await flush();
      const payload = { ...exact('ion', [1, 2, 3]), display_offset: offset };
      await f.resolve('curvePosts', 0, payload);
      assert.deepEqual(Array.from(f.store.depthSummary.curves[0].payload.intensity),
        offset === 0.5 ? [0.5, 1.5, 2.5] : [1, 2, 3]);
      assert.deepEqual(payload.curves.ion, [1, 2, 3]);
    } finally { f.view.unmount(); }
  }
});

test('range drafts survive focus changes, resize, late curves and remount until explicitly applied', async () => {
  const f = await plottedFixture();
  try {
    const initial = displayed(f);
    f.el('.axis-x-min').value = '0.75'; await f.el('.axis-x-min').fire('input');
    f.el('.axis-x-max').focus();
    f.el('.axis-x-max').value = '3.25'; await f.el('.axis-x-max').fire('input');
    f.observers[0].callback();
    assert.equal(f.el('.axis-x-min').value, '0.75');
    assert.equal(f.el('.axis-x-max').value, '3.25');
    assert.deepEqual(displayed(f), initial); // typing alone does not change the plotted range
    f.store.set({ llmWindows: [windowOf('new-ion', 20, 21)] }); await flush();
    await f.resolve('curvePosts', 1, exact('new-ion', [100, 200, 300]));
    assert.equal(f.el('.axis-x-min').value, '0.75');
    assert.equal(f.el('.axis-x-max').value, '3.25');
    assert.equal(Number(f.el('.axis-y-max').value), initial.y[1]); // all bounds retain their draft identity
    f.view.unmount(); f.view.mount(f.container);
    assert.equal(f.el('.axis-x-min').value, '0.75');
    assert.equal(f.el('.axis-x-max').value, '3.25');
    await f.el('.btn-axis-apply').fire('click');
    assert.deepEqual(displayed(f).x, [0.75, 3.25]);
    assert.equal(f.store.depthSummary.axisDraft, null);
    assert.deepEqual(displayed(f).y, initial.y);
  } finally { f.view.unmount(); }
});

test('invalid drafts persist through redraw while reset, units, gestures and dataset changes replace them', async () => {
  const f = await plottedFixture();
  const edit = async (value) => {
    f.el('.axis-x-min').value = value; await f.el('.axis-x-min').fire('input');
  };
  try {
    const initial = displayed(f);
    await edit('9'); await f.el('.btn-axis-apply').fire('click');
    f.observers[0].callback();
    assert.equal(f.el('.axis-x-min').value, '9');
    assert.equal(f.el('.axis-feedback').textContent, 'profiles.axis.invalid.log');
    assert.deepEqual(displayed(f), initial);
    await f.el('.btn-axis-reset').fire('click');
    assert.equal(f.el('.axis-x-min').value, '0');
    assert.equal(f.store.depthSummary.axisDraft, null);
    await edit('0.75');
    f.el('.axis-x-unit').value = 'cycle'; await f.el('.axis-x-unit').fire('change');
    assert.equal(f.el('.axis-x-min').value, '0');
    await edit('0.75');
    pointer(f, 'wheel', { deltaY: -100, shiftKey: true });
    assert.equal(f.store.depthSummary.axisDraft, null);
    assert.equal(Number(f.el('.axis-x-min').value), Number(displayed(f).x[0].toPrecision(12)));
    await edit('0.75'); f.changeDataset('new');
    assert.equal(f.el('.axis-x-min').value, '');
    assert.equal(f.el('.axis-x-min').disabled, true);
  } finally { f.view.unmount(); }
});
