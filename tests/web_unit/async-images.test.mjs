import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';

test('ion image has immediate waiting feedback and abort removes its activity on unmount', async () => {
  let records; const off = lifecycle.subscribeJobActivity((value) => { records = value; });
  const f = await fixture();
  assert.equal(f.el('.img-info').textContent, 'images.loading');
  const id = records.find((r) => r.kind === 'image' && !r.finishedAt).id;
  f.view.unmount(); assert.ok(!records.some((r) => r.id === id));
  await f.resolve(0, payload('too late'));
  assert.ok(!records.some((r) => r.id === id)); off();
});

test('image retry keeps keyboard focus in the stable image region and obsolete retry buttons do nothing', async () => {
  const f = await fixture();
  await f.reject(0, 'temporary image failure');
  const retry = f.el('.img-retry');
  f.document.activeElement = retry;
  retry.fire('click'); await flush();
  assert.equal(f.document.activeElement, f.el('.img-box'));
  assert.equal(f.requests.length, 2);
  await f.reject(1, 'retry failed');
  f.document.activeElement = f.el('.btn-tic');
  retry.fire('click'); await flush();
  assert.equal(f.requests.length, 2);
  assert.equal(f.document.activeElement, f.el('.btn-tic'));
  f.el('.img-retry').fire('click'); await flush();
  assert.equal(f.requests.length, 3);
  assert.equal(f.document.activeElement, f.el('.btn-tic'));
  f.view.unmount();
});

test('image cancel transfers only its own focus and a late cancellation error cannot steal toolbar focus', async () => {
  const f = await fixture({ dataset: streamedDataset(), cancelError: 'offline cancellation' });
  await f.startProjection(0);
  f.document.activeElement = f.el('.img-cancel');
  const cancelling = f.el('.img-cancel').fire('click');
  assert.equal(f.document.activeElement, f.el('.img-box'));
  f.document.activeElement = f.el('.btn-tic');
  await cancelling; await flush();
  assert.equal(f.document.activeElement, f.el('.btn-tic'));
  assert.match(f.el('.img-empty').textContent, /offline cancellation/);
  f.view.unmount();
});

test('depth image capability is distinct from network, revision and server errors', async () => {
  for (const [status, message, capability] of [
    [409, 'No dense cube for this dataset (streamed depth profile)', true],
    [500, 'Server failed', false], [409, 'Dataset revision changed', false],
    [undefined, 'Network unavailable', false],
  ]) {
    const f = await fixture({ dataset: { name: 'depth', is_depth_profile: true } });
    f.requests[0].reject(Object.assign(new Error(message), { status })); await flush();
    assert.equal(!!f.el('.img-goto3d'), capability);
    if (!capability) assert.match(f.el('.img-empty').textContent, new RegExp(message));
    f.view.unmount();
  }
});

test('dataset revision notification after a fresh metadata request does not abort the new image', async () => {
  const f = await fixture();
  f.store.set({ dataset: { name: 'next' }, datasetRevision: 2 });
  await f.resolve(1, payload('next'));
  assert.equal(f.canvas.image.label, 'next');
  await f.resolve(0, payload('stale'));
  assert.equal(f.canvas.image.label, 'next'); f.view.unmount();
});
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';

// Exercise the actual view module with a small DOM and renderer boundary.
// Deferred API replies allow deterministic ordering without timing sleeps.
const flush = () => new Promise((resolve) => setImmediate(resolve));
const peak = (mass) => ({ mass, mass_low: mass - 0.1, mass_high: mass + 0.1 });
const payload = (label, value = 1) => ({
  label, mass: value, counts: [value, value + 1], width: 2, height: 1,
  stats: { sum: value * 2 + 1, max: value + 1 }, pixel_size_um: 1,
});

async function fixture(patch = {}) {
  const listeners = new Map();
  const requests = [];
  const projections = [], watches = [], projected = [], cancelled = [];
  const canvases = [];
  const dialogs = [];
  const store = {
    dataset: { name: 'A' }, datasetRevision: 1, selectedPeak: null, peakHistory: [], ...patch,
    on(topic, callback) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic).add(callback);
      return () => listeners.get(topic).delete(callback);
    },
    set(changes) {
      Object.assign(this, changes);
      for (const key of Object.keys(changes)) for (const callback of listeners.get(key) || []) callback(this[key]);
    },
  };
  const api = {
    ionImage(params) {
      return new Promise((resolve, reject) => requests.push({ params, resolve, reject }));
    },
    projectImages(body) {
      return new Promise((resolve, reject) => projections.push({ body, resolve, reject }));
    },
    watchJob(id, options) {
      return new Promise((resolve, reject) => {
        watches.push({ id, ...options, resolve, reject });
        options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
      });
    },
    projectedImages(id, options) {
      return new Promise((resolve, reject) => projected.push({ id, ...options, resolve, reject }));
    },
    async cancelJob(id) { cancelled.push(id); if (patch.cancelError) throw new Error(patch.cancelError); },
  };
  class Canvas {
    constructor() { this.image = null; this.rgb = null; this.paints = []; canvases.push(this); }
    setImage(image) { this.image = image; this.rgb = null; this.paints.push(image); }
    setRgb(channels, meta) { this.image = meta; this.rgb = channels; this.paints.push(meta); }
    setColormap() {}
    destroy() { this.destroyed = true; }
  }
  const document = { activeElement: null, createElement(tag) {
    const element = new Element(tag);
    element.contains = (candidate) => {
      for (let node = candidate; node; node = node.parentElement) if (node === element) return true;
      return false;
    };
    return element;
  } };
  const context = vm.createContext({ AbortController, document });
  const mocks = {
    '../async-state.js': lifecycle,
    '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key },
    '../components/ion-image.js': { IonImageCanvas: Canvas, COLORMAP_NAMES: ['inferno', 'gray'] },
    './peaks.js': { integrationWindow: (item) => [item.mass_low, item.mass_high] },
    '../components/multivariate-dialog.js': { showMultivariateDialog: (options) => {
      const dialog = { ...options, closed: false, close() { this.closed = true; } };
      dialogs.push(dialog); return dialog;
    } },
  };
  const source = await readFile(new URL('../../tof_sims_studio/web/js/views/images.js', import.meta.url), 'utf8');
  const module = new vm.SourceTextModule(source, { context });
  await module.link((specifier) => {
    const exports = mocks[specifier];
    assert.ok(exports, `Unexpected dependency: ${specifier}`);
    return new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
    }, { context });
  });
  await module.evaluate();
  const container = new Element();
  module.namespace.mount(container);
  const imageBox = container.querySelector('.img-box');
  imageBox.focus = () => { document.activeElement = imageBox; };
  return {
    store, requests, projections, watches, projected, cancelled, canvases, container, dialogs, document, view: module.namespace,
    get canvas() { return canvases.at(-1); },
    el: (selector) => container.querySelector(selector),
    async resolve(index, data) { requests[index].resolve(data); await flush(); },
    async reject(index, error) { requests[index].reject(new Error(error)); await flush(); },
    async startProjection(index) {
      const id = `projection-${index}`;
      projections[index].resolve({ job_id: id }); await flush();
      return watches.find((item) => item.id === id);
    },
    async completeProjection(index, result) {
      const id = `projection-${index}`;
      let watch = watches.find((item) => item.id === id);
      if (!watch) watch = await this.startProjection(index);
      watch.resolve({ status: 'succeeded', result: { result_id: id, generation: result.generation } }); await flush();
      const fetch = projected.find((item) => item.id === id);
      fetch.resolve({ result_id: id, ...result }); await flush();
    },
    async mode(value) {
      // Do not await the event promise: it deliberately waits for deferred IO.
      container.querySelector(`input[name="img-mode"][value="${value}"]`).fire('change');
      await flush();
    },
  };
}

test('only the latest selected ion may paint, regardless of response order', async () => {
  const f = await fixture();
  f.store.set({ selectedPeak: peak(10) });
  f.store.set({ selectedPeak: peak(20) });
  assert.equal(f.requests.length, 3);
  await f.resolve(2, payload('twenty', 20));
  await f.resolve(0, payload('late TIC'));
  await f.reject(1, 'late failure');
  assert.equal(f.canvas.image.label, 'twenty');
  assert.equal(f.el('.img-label').textContent, 'twenty');
  assert.equal(f.el('.img-empty'), null);
  f.view.unmount();
});

test('changing dataset clears image, caption and ROI before loading new data', async () => {
  const f = await fixture();
  await f.resolve(0, payload('A'));
  f.el('.roi-table').innerHTML = '<tr><td>old ROI</td></tr>';
  f.store.set({ selectedPeak: peak(10) });
  f.store.selectedPeak = null;
  f.store.set({ dataset: { name: 'B' } });
  assert.equal(f.canvas.image, null);
  assert.equal(f.el('.img-caption').textContent, '');
  assert.equal(f.el('.roi-table').textContent, '');
  await f.resolve(1, payload('old ion'));
  assert.equal(f.canvas.image, null);
  await f.resolve(2, payload('B'));
  assert.equal(f.canvas.image.label, 'B');
  f.store.set({ dataset: null });
  assert.equal(f.canvas.image, null);
  assert.equal(f.el('.img-info').textContent, 'images.empty');
  f.view.unmount();
});

test('requests cannot write into a remounted view or its destroyed canvas', async () => {
  const f = await fixture();
  const oldCanvas = f.canvas;
  f.view.unmount();
  f.view.mount(f.container);
  await f.resolve(0, payload('old view'));
  assert.equal(oldCanvas.destroyed, true);
  assert.equal(f.canvas.image, null);
  await f.resolve(1, payload('new view'));
  assert.equal(f.canvas.image.label, 'new view');
  assert.equal(oldCanvas.paints.filter(Boolean).length, 0);
  f.view.unmount();
});

test('opening another dataset invalidates replies before its metadata arrives', async () => {
  const f = await fixture();
  f.store.set({ datasetRevision: 2 });
  await f.resolve(0, payload('superseded load'));
  assert.equal(f.canvas.image, null);
  f.view.unmount();
});

test('one selected RGB channel fetches once and leaves missing channels black', async () => {
  const f = await fixture({ selectedPeak: peak(10) });
  await f.resolve(0, payload('single'));
  await f.mode('rgb');
  assert.equal(f.requests.length, 2);
  assert.equal(f.requests[1].params.mass, 10);
  await f.resolve(1, payload('red', 10));
  assert.equal(f.canvas.rgb.r.label, 'red');
  assert.deepEqual(Array.from(f.canvas.rgb.g.counts), [0, 0]);
  assert.deepEqual(Array.from(f.canvas.rgb.b.counts), [0, 0]);
  assert.match(f.el('.img-info').textContent, /R:red  G:—  B:—/);
  assert.equal(f.el('.cmap-ctl').hidden, true);
  f.view.unmount();
});

test('RGB ROI labels each measured channel and never presents a hidden base-channel total', async () => {
  const f = await fixture({ peakHistory: [peak(10), peak(20)] });
  await f.resolve(0, payload('TIC'));
  await f.mode('rgb');
  await f.resolve(1, payload('red', 10));
  await f.resolve(2, payload('green', 20));
  assert.equal(f.el('.roi-rgb-note').hidden, false);
  assert.equal(f.canvas.rgb.b.empty, true);
  const channel = (label, sum) => ({ label, sum, mean: sum / 2, median: sum / 2, std: 0.5, min: sum / 2 - 0.5, max: sum / 2 + 0.5 });
  f.canvas.onRoi({ x0: 0, x1: 1, y0: 0, y1: 0, pixels: 2, channels: {
    r: channel('Na+ <source>', 21), g: channel('K+', 41),
  } });
  const table = f.el('.roi-table');
  assert.deepEqual(table.querySelectorAll('.roi-channel').map((row) => row.textContent), ['R · Na+ &lt;source&gt;', 'G · K+']);
  assert.equal(table.querySelectorAll('tbody').length, 3);
  assert.match(table.querySelectorAll('tbody')[1].textContent, /images\.roi\.sum21images\.roi\.mean10\.50/);
  assert.match(table.querySelectorAll('tbody')[2].textContent, /images\.roi\.sum41images\.roi\.mean20\.50/);
  assert.doesNotMatch(table.innerHTML, /<source>/);
  await f.mode('single');
  assert.equal(f.el('.roi-rgb-note').hidden, true);
  assert.equal(table.textContent, '');
  await f.resolve(3, payload('TIC restored'));
  f.canvas.onRoi({ x0: 0, x1: 1, y0: 0, y1: 0, pixels: 2, ...channel('TIC', 3) });
  assert.equal(table.querySelectorAll('.roi-channel').length, 0);
  assert.match(table.textContent, /images\.roi\.sum3images\.roi\.mean1\.50/);
  f.view.unmount();
});

test('RGB retains channel choices and payloads when another channel or mode changes', async () => {
  const f = await fixture({ peakHistory: [10, 20, 30, 40].map(peak) });
  await f.resolve(0, payload('TIC'));
  await f.mode('rgb');
  await f.resolve(1, payload('red', 10));
  await f.resolve(2, payload('green', 20));
  await f.resolve(3, payload('blue', 30));
  f.el('.rgb-g').value = '40';
  f.el('.rgb-g').fire('change');
  assert.equal(f.requests.length, 5);
  assert.equal(f.requests[4].params.mass, 40);
  await f.resolve(4, payload('new green', 40));
  assert.equal(f.canvas.rgb.r.label, 'red');
  assert.equal(f.canvas.rgb.b.label, 'blue');
  await f.mode('single');
  await f.resolve(5, payload('TIC again'));
  await f.mode('rgb');
  assert.equal(f.requests.length, 6);
  assert.equal(f.el('.rgb-r').value, '10');
  assert.equal(f.el('.rgb-g').value, '40');
  assert.equal(f.el('.rgb-b').value, '30');
  assert.equal(f.canvas.rgb.g.label, 'new green');
  f.view.unmount();
});

test('late RGB reply cannot overwrite single-channel mode', async () => {
  const f = await fixture({ peakHistory: [peak(10)] });
  await f.resolve(0, payload('TIC'));
  await f.mode('rgb');
  await f.mode('single');
  await f.resolve(2, payload('current single'));
  await f.resolve(1, payload('late RGB', 10));
  assert.equal(f.canvas.rgb, null);
  assert.equal(f.canvas.image.label, 'current single');
  assert.equal(f.el('.img-label').textContent, 'current single');
  f.view.unmount();
});

test('rapid RGB selections keep the latest red channel and retain green and blue', async () => {
  const f = await fixture({ peakHistory: [10, 20, 30].map(peak) });
  await f.resolve(0, payload('TIC'));
  await f.mode('rgb');
  await f.resolve(1, payload('red', 10));
  await f.resolve(2, payload('green', 20));
  await f.resolve(3, payload('blue', 30));
  f.store.set({ selectedPeak: peak(40) });
  f.store.set({ selectedPeak: peak(50) });
  assert.equal(f.requests.length, 6);
  await f.resolve(5, payload('latest red', 50));
  await f.resolve(4, payload('stale red', 40));
  assert.equal(f.canvas.rgb.r.label, 'latest red');
  assert.equal(f.canvas.rgb.g.label, 'green');
  assert.equal(f.canvas.rgb.b.label, 'blue');
  assert.equal(f.el('.rgb-r').value, '50');
  f.view.unmount();
});

test('a failed RGB replacement clears old pixels and a retry removes the error', async () => {
  const f = await fixture({ peakHistory: [peak(10)] });
  await f.resolve(0, payload('TIC'));
  await f.mode('rgb');
  await f.resolve(1, payload('red', 10));
  f.store.set({ selectedPeak: peak(20) });
  await f.reject(2, 'image request failed');
  assert.equal(f.canvas.image, null);
  assert.match(f.el('.img-empty').textContent, /image request failed/);
  f.store.set({ selectedPeak: peak(30) });
  await f.resolve(3, payload('recovered', 30));
  assert.equal(f.canvas.rgb.r.label, 'recovered');
  assert.equal(f.el('.img-empty'), null);
  f.view.unmount();
});

test('empty red channel keeps the green label in the green position', async () => {
  const f = await fixture({ peakHistory: [peak(10), peak(20)] });
  await f.resolve(0, payload('TIC'));
  await f.mode('rgb');
  await f.resolve(1, payload('red', 10));
  await f.resolve(2, payload('green', 20));
  f.el('.rgb-r').value = '';
  await f.el('.rgb-r').fire('change');
  assert.equal(f.requests.length, 3);
  assert.deepEqual(Array.from(f.canvas.rgb.r.counts), [0, 0]);
  assert.equal(f.canvas.rgb.g.label, 'green');
  assert.match(f.el('.img-info').textContent, /R:—  G:green  B:—/);
  f.view.unmount();
});

test('dataset change discards RGB channels and cached selections', async () => {
  const f = await fixture({ peakHistory: [peak(10)] });
  await f.resolve(0, payload('A'));
  await f.mode('rgb');
  await f.resolve(1, payload('red from A', 10));
  f.store.peakHistory = [];
  f.store.set({ dataset: { name: 'B' } });
  await flush();
  assert.equal(f.canvas.image, null);
  assert.equal(f.canvas.rgb, null);
  assert.equal(f.el('.rgb-r').value, '');
  assert.equal(f.el('.img-label').textContent, '');
  assert.equal(f.requests.length, 2);
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.requests.length, 3);
  assert.equal(f.requests[2].params.mode, 'tic');
  await f.resolve(2, payload('B'));
  assert.equal(f.canvas.rgb, null);
  f.view.unmount();
});

test('unsupported metadata datasets do not request single or RGB images', async () => {
  const f = await fixture({ dataset: { analysis_supported: false }, peakHistory: [peak(10)] });
  assert.equal(f.requests.length, 0);
  assert.equal(f.el('.img-info').textContent, 'notice.legacy');
  await f.mode('rgb');
  assert.equal(f.requests.length, 0);
  assert.equal(f.canvas.image, null);
  assert.equal(f.el('.img-info').textContent, 'notice.legacy');
  f.view.unmount();
});

for (const [scale, expected] of [
  [0, 'images.scale.unknown'], [null, 'images.scale.unknown'],
  [NaN, 'images.scale.unknown'], [Infinity, 'images.scale.unknown'],
  [-1, 'images.scale.unknown'], [2.345, '2.35 µm/px'],
]) {
  test(`single and RGB images display pixel scale ${String(scale)} without changing counts`, async () => {
    const f = await fixture({ selectedPeak: peak(10) });
    const single = { ...payload('single'), pixel_size_um: scale };
    await f.resolve(0, single);
    assert.ok(f.el('.img-info').textContent.endsWith(`images.scale: ${expected}`));
    assert.equal(f.canvas.image.counts, single.counts);
    await f.mode('rgb');
    const red = { ...payload('red', 10), pixel_size_um: scale };
    await f.resolve(1, red);
    assert.ok(f.el('.img-info').textContent.endsWith(`images.scale: ${expected}`));
    assert.equal(f.canvas.rgb.r.counts, red.counts);
    assert.equal(f.canvas.image.counts, red.counts);
    f.view.unmount();
  });
}

const multivariatePayload = () => ({
  algorithm: 'pca', generation: 1, result_id: '1:1', parameters: { cycle: 0, count: 2 },
  summary: { n_pixels: 2 }, provenance: { mass_axis_scope: 'source_dataset_axis_not_annotation_calibrated' },
  images: [
    { ...payload('PC 1'), counts: [-2, 2], kind: 'score', stats: { min: -2, max: 2, sum: 0 } },
    { ...payload('PC 2'), counts: [-1, 1], kind: 'score', stats: { min: -1, max: 1, sum: 0 } },
  ],
});

test('multivariate completion paints actual signed components and rejects an old TIC reply', async () => {
  const f = await fixture();
  await f.el('.btn-multivariate').fire('click');
  f.dialogs[0].onResult(multivariatePayload());
  await f.resolve(0, payload('late TIC'));
  assert.equal(f.canvas.image.label, 'PC 1');
  assert.deepEqual(Array.from(f.canvas.image.counts), [-2, 2]);
  assert.equal(f.el('.mv-results').hidden, false);
  assert.match(f.el('.img-caption').textContent, /mv.units.score/);
  f.el('.mv-image-select').value = '1'; await f.el('.mv-image-select').fire('change');
  assert.equal(f.canvas.image.label, 'PC 2');
  f.view.unmount(); assert.equal(f.dialogs[0].closed, true);
});

test('TIC and peak selection remain usable after multivariate output, and old results cannot cross datasets', async () => {
  const f = await fixture(); await f.resolve(0, payload('TIC'));
  await f.el('.btn-multivariate').fire('click'); f.dialogs[0].onResult(multivariatePayload());
  await f.el('.btn-tic').fire('click'); await f.resolve(1, payload('TIC restored'));
  assert.equal(f.canvas.image.label, 'TIC restored');
  f.el('.mv-image-select').value = '0'; await f.el('.mv-image-select').fire('change');
  f.store.set({ selectedPeak: peak(20) }); await f.resolve(2, payload('selected ion'));
  assert.equal(f.canvas.image.label, 'selected ion');
  f.store.selectedPeak = null;
  f.store.set({ datasetRevision: 2, dataset: { name: 'B' } });
  f.dialogs[0].onResult(multivariatePayload());
  assert.equal(f.canvas.image, null); assert.equal(f.el('.mv-results').hidden, true);
  await f.resolve(3, payload('B')); assert.equal(f.canvas.image.label, 'B'); f.view.unmount();
});

const streamedDataset = (generation = 1) => ({ name: '008 depth', load_mode: 'metadata_streamed',
  is_depth_profile: true, analysis_supported: true, raw_analysis_supported: true, raw_image_supported: true,
  n_cycles: 410, generation });
const projectionResult = (images = {}, tic = null, generation = 1) => ({
  generation, images, tic,
  provenance: { sampled: false, aggregation: 'sum', n_cycles: 410, cycle_indices: [0, 409] },
});

test('streamed Al image uses an exact-window all-cycle job and presents progress and truthful counts', async () => {
  const al = { ...peak(26.981), ion_label: '27Al+' };
  const f = await fixture({ dataset: streamedDataset(), selectedPeak: al });
  assert.equal(f.requests.length, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(f.projections[0].body)), {
    windows: [{ label: 'window-0', lo: al.mass_low, hi: al.mass_high }], include_tic: false, generation: 1,
  });
  assert.match(f.el('.img-empty').textContent, /images.projection.loading/);
  const watch = await f.startProjection(0);
  watch.onProgress({ status: 'running', progress: 0.51 });
  assert.match(f.el('.img-progress-label').textContent, /51%/);
  assert.equal(f.el('.img-progress').value, 51);
  const raw = payload('window-0', 48393);
  await f.completeProjection(0, projectionResult({ 'window-0': raw }));
  assert.equal(f.canvas.image.label, '27Al+');
  assert.equal(f.canvas.image.counts, raw.counts);
  assert.equal(f.canvas.image.stats.sum, raw.stats.sum);
  assert.match(f.el('.img-info').textContent, /images.projection.scope: 410 cycle.*images.projection.unsampled/);
  assert.equal(f.el('.img-empty'), null);
  f.el('.sel-cmap').value = 'gray'; await f.el('.sel-cmap').fire('change');
  f.canvas.onRoi({ x0: 0, x1: 1, y0: 0, y1: 0, pixels: 2,
    sum: 96787, mean: 48393.5, median: 48393.5, std: 0.5, min: 48393, max: 48394 });
  f.store.set({ selectedPeak: al }); await flush();
  assert.equal(f.projections.length, 1, 'colormap, ROI and the cached same window must not rescan RAW');
  assert.equal(f.canvas.image.counts, raw.counts);
  f.view.unmount();
});

test('streamed TIC sums all cycles; RGB sends one batch and reuses selected window caches', async () => {
  const al = { ...peak(27), ion_label: 'Al+' }, ga69 = { ...peak(69), ion_label: '69Ga+' };
  const f = await fixture({ dataset: streamedDataset(), peakHistory: [al, ga69] });
  assert.deepEqual(JSON.parse(JSON.stringify(f.projections[0].body)), { windows: [], include_tic: true, generation: 1 });
  await f.completeProjection(0, projectionResult({}, payload('TIC', 100)));
  await f.mode('rgb');
  assert.equal(f.projections.length, 2);
  assert.equal(f.projections[1].body.windows.length, 2);
  assert.equal(f.projections[1].body.include_tic, false);
  const red = payload('window-0', 27), green = payload('window-1', 69);
  await f.completeProjection(1, projectionResult({ 'window-0': red, 'window-1': green }));
  assert.equal(f.canvas.rgb.r.label, 'Al+'); assert.equal(f.canvas.rgb.g.label, '69Ga+');
  assert.equal(f.canvas.rgb.b.empty, true);
  assert.equal(f.canvas.rgb.r.counts, red.counts);
  assert.match(f.el('.img-info').textContent, /R:Al\+.*G:69Ga\+.*410 cycle/);
  f.el('.rgb-b').value = '27'; await f.el('.rgb-b').fire('change');
  assert.equal(f.canvas.rgb.b.counts, red.counts);
  await f.mode('single');
  assert.equal(f.canvas.image.label, 'TIC');
  await f.mode('rgb');
  assert.equal(f.projections.length, 2, 'cached TIC and RGB switches must not rescan');
  assert.equal(f.requests.length, 0);
  f.view.unmount();
});

test('cancel before job submission returns still cancels the eventual server job and allows retry', async () => {
  const f = await fixture({ dataset: streamedDataset() });
  await f.el('.img-cancel').fire('click');
  assert.match(f.el('.img-empty').textContent, /images.projection.cancelled/);
  await f.startProjection(0);
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.equal(f.watches.length, 0);
  assert.equal(f.projected.length, 0);
  f.el('.img-retry').fire('click'); await flush();
  assert.equal(f.projections.length, 2);
  await f.completeProjection(1, projectionResult({}, payload('TIC')));
  assert.equal(f.canvas.image.label, 'TIC'); assert.equal(f.el('.img-empty'), null);
  f.view.unmount();
});

test('unmount cancels the running projection and removes its activity without downloading results', async () => {
  let records; const off = lifecycle.subscribeJobActivity((value) => { records = value; });
  const f = await fixture({ dataset: streamedDataset() });
  const activityId = records.find((item) => item.kind === 'image' && !item.finishedAt).id;
  const watch = await f.startProjection(0);
  f.view.unmount(); await flush();
  assert.equal(watch.signal.aborted, true);
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.equal(f.projected.length, 0);
  assert.ok(!records.some((item) => item.id === activityId));
  off();
});

test('a late streamed image download cannot overwrite a newer ion or populate its cache', async () => {
  const f = await fixture({ dataset: streamedDataset(), selectedPeak: peak(27) });
  const watch = await f.startProjection(0);
  watch.resolve({ status: 'succeeded', result: { result_id: 'old' } }); await flush();
  f.store.set({ selectedPeak: peak(69) });
  await f.completeProjection(1, projectionResult({ 'window-0': payload('new', 69) }));
  f.projected[0].resolve(projectionResult({ 'window-0': payload('old', 27) })); await flush();
  assert.equal(f.canvas.image.label, '69.00');
  f.store.set({ selectedPeak: peak(27) });
  assert.equal(f.projections.length, 3, 'superseded payload must not enter the cache');
  f.view.unmount(); await f.startProjection(2);
});

for (const [name, patch] of [
  ['stale generation', { generation: 2 }],
  ['sampled data', { provenance: { sampled: true, aggregation: 'sum', n_cycles: 120 } }],
  ['non-sum result', { provenance: { sampled: false, aggregation: 'mean', n_cycles: 410 } }],
]) {
  test(`streamed projection rejects ${name} instead of claiming raw all-cycle counts`, async () => {
    const f = await fixture({ dataset: streamedDataset() });
    await f.completeProjection(0, { ...projectionResult({}, payload('TIC')), ...patch });
    assert.equal(f.canvas.image, null);
    assert.match(f.el('.img-empty').textContent, /images.projection.invalid/);
    assert.ok(f.el('.img-retry'));
    f.view.unmount();
  });
}

test('streamed job failure keeps clear pixels, reports failure and retry requests the current source', async () => {
  let records; const off = lifecycle.subscribeJobActivity((value) => { records = value; });
  const f = await fixture({ dataset: streamedDataset() });
  const watch = await f.startProjection(0);
  watch.resolve({ status: 'failed', error: 'RAW read interrupted' }); await flush();
  assert.match(f.el('.img-empty').textContent, /RAW read interrupted/);
  assert.equal(f.canvas.image, null);
  assert.equal(records.at(-1).status, 'failed');
  f.el('.img-retry').fire('click'); await flush();
  assert.equal(f.projections.length, 2);
  await f.completeProjection(1, projectionResult({}, payload('TIC')));
  assert.equal(f.canvas.image.label, 'TIC');
  f.view.unmount(); off();
});

test('streamed projection cache is invalidated by dataset revision and calibration generation', async () => {
  const f = await fixture({ dataset: streamedDataset(), selectedPeak: peak(27) });
  await f.completeProjection(0, projectionResult({ 'window-0': payload('old', 27) }));
  f.store.set({ dataset: streamedDataset(2), datasetRevision: 2 });
  assert.equal(f.canvas.image, null);
  assert.equal(f.projections[1].body.generation, 2);
  await f.completeProjection(1, projectionResult({ 'window-0': payload('new', 28) }, null, 2));
  assert.equal(f.canvas.image.stats.sum, 57);
  f.view.unmount();
});

test('explicit cancel distinguishes stopped waiting from a failed background cancellation request', async () => {
  let records; const off = lifecycle.subscribeJobActivity((value) => { records = value; });
  const f = await fixture({ dataset: streamedDataset(), cancelError: 'Connection lost' });
  const activityId = records.find((item) => item.kind === 'image' && !item.finishedAt).id;
  await f.startProjection(0);
  await f.el('.img-cancel').fire('click'); await flush();
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.match(f.el('.img-empty').textContent, /images.projection.cancel.failed Connection lost/);
  assert.equal(f.canvas.image, null);
  assert.equal(f.projected.length, 0);
  assert.ok(!records.some((item) => item.id === activityId), 'cancel must not leave a completed-success banner');
  f.view.unmount(); off();
});

test('a late cancellation failure cannot replace the view after a new dataset open intent', async () => {
  const f = await fixture({ dataset: streamedDataset(), cancelError: 'Old cancellation failed' });
  await f.el('.img-cancel').fire('click');
  f.store.set({ datasetRevision: 2 });
  f.el('.img-info').textContent = 'Opening the next dataset';
  await f.startProjection(0);
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.equal(f.el('.img-info').textContent, 'Opening the next dataset');
  assert.doesNotMatch(f.el('.img-empty').textContent, /Old cancellation failed/);
  f.view.unmount();
});

test('a pending explicit cancellation failure cannot overlay a newly completed multivariate result', async () => {
  const f = await fixture({ dataset: streamedDataset(), cancelError: 'Old cancellation failed' });
  await f.el('.img-cancel').fire('click');
  await f.el('.btn-multivariate').fire('click');
  f.dialogs[0].onResult(multivariatePayload());
  await f.startProjection(0);
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.equal(f.canvas.image.label, 'PC 1');
  assert.equal(f.el('.img-empty'), null);
  f.view.unmount();
});

test('streamed RGB exposes each excluded spatial count and source evidence, then clears on source change', async () => {
  const f = await fixture({ dataset: streamedDataset(), peakHistory: [peak(27), peak(69)] });
  await f.completeProjection(0, projectionResult({}, payload('TIC')));
  await f.mode('rgb');
  const red = { ...payload('red', 10), raw_selected_counts: 23, invalid_spatial_events: 2 };
  const green = { ...payload('green', 20), raw_selected_counts: 44, invalid_spatial_events: 3 };
  await f.completeProjection(1, projectionResult({ 'window-0': red, 'window-1': green }));
  const warning = f.el('.img-projection-warning');
  assert.equal(warning.hidden, false);
  assert.match(warning.textContent, /images.projection.excluded 27.00: 2.*69.00: 3/);
  assert.equal(f.el('.img-projection-evidence').hidden, false);
  const audit = JSON.parse(f.el('.img-projection-evidence').querySelector('pre').textContent);
  assert.deepEqual(audit.map((item) => item.image_counts), [21, 41]);
  assert.deepEqual(audit.map((item) => item.raw_selected_counts), [23, 44]);
  assert.equal(f.canvas.rgb.r.counts, red.counts);
  f.store.peakHistory = [];
  f.store.set({ dataset: streamedDataset(2), datasetRevision: 2 });
  assert.equal(warning.hidden, true);
  assert.equal(warning.textContent, '');
  assert.equal(f.el('.img-projection-evidence').hidden, true);
  f.view.unmount();
});

test('source or calibration notices remain visible even when no spatial events were excluded', async () => {
  const f = await fixture({ dataset: streamedDataset() });
  const result = projectionResult({}, payload('TIC'));
  result.provenance.warnings = ['Source calibration is unresolved'];
  await f.completeProjection(0, result);
  assert.match(f.el('.img-projection-warning').textContent, /images.projection.warnings/);
  assert.equal(f.el('.img-projection-warning').hidden, false);
  assert.match(f.el('.img-projection-evidence').querySelector('pre').textContent, /Source calibration is unresolved/);
  f.view.unmount();
});

for (const [name, alter] of [
  ['wrong result ID', (result) => { result.result_id = 'other-result'; }],
  ['missing cycle count', (result) => { delete result.provenance.n_cycles; }],
  ['missing maximum', (result) => { delete result.tic.stats.max; }],
  ['zero image dimensions', (result) => { result.tic.width = 0; result.tic.counts = []; }],
  ['negative counts', (result) => { result.tic.counts[0] = -1; }],
  ['unsafe integer counts', (result) => { result.tic.counts[0] = Number.MAX_SAFE_INTEGER + 1; }],
]) {
  test(`streamed result validation rejects ${name} before painting or caching`, async () => {
    const f = await fixture({ dataset: streamedDataset() });
    const result = projectionResult({}, payload('TIC')); alter(result);
    await f.completeProjection(0, result);
    assert.equal(f.canvas.image, null);
    assert.match(f.el('.img-empty').textContent, /images.projection.invalid/);
    f.el('.img-retry').fire('click'); await flush();
    assert.equal(f.projections.length, 2);
    f.view.unmount(); await f.startProjection(1);
  });
}

test('multivariate output cancels a running streamed image job and cannot be replaced by it', async () => {
  const f = await fixture({ dataset: streamedDataset() });
  const watch = await f.startProjection(0);
  await f.el('.btn-multivariate').fire('click');
  f.dialogs[0].onResult(multivariatePayload()); await flush();
  assert.equal(watch.signal.aborted, true);
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.equal(f.canvas.image.label, 'PC 1');
  assert.equal(f.projected.length, 0);
  assert.equal(f.el('.img-empty'), null);
  f.view.unmount();
});

test('streamed RGB rejects individually valid but mismatched spatial grids without partial caching', async () => {
  const f = await fixture({ dataset: streamedDataset(), peakHistory: [peak(27), peak(69)] });
  await f.completeProjection(0, projectionResult({}, payload('TIC')));
  await f.mode('rgb');
  await f.completeProjection(1, projectionResult({
    'window-0': payload('red', 27), 'window-1': { ...payload('green', 69), width: 1, height: 2 },
  }));
  assert.equal(f.canvas.image, null);
  assert.match(f.el('.img-empty').textContent, /images.projection.invalid/);
  f.el('.img-retry').fire('click'); await flush();
  assert.equal(f.projections[2].body.windows.length, 2, 'invalid batch must not leave a partial cache');
  f.view.unmount(); await f.startProjection(2);
});

test('streamed RGB validates spatial grids when all channels came from cached single projections', async () => {
  const f = await fixture({ dataset: streamedDataset(), selectedPeak: peak(27), peakHistory: [peak(27), peak(69)] });
  await f.completeProjection(0, projectionResult({ 'window-0': payload('red', 27) }));
  f.store.set({ selectedPeak: peak(69) });
  await f.completeProjection(1, projectionResult({ 'window-0': { ...payload('green', 69), width: 1, height: 2 } }));
  assert.equal(f.canvas.image.label, '69.00');
  await f.mode('rgb');
  assert.equal(f.projections.length, 2, 'both windows already exist in the view cache');
  assert.equal(f.canvas.image, null);
  assert.match(f.el('.img-empty').textContent, /images.projection.invalid/);
  f.view.unmount();
});

const streamedSurface = () => ({ name: 'PET 512.raw', source_path: 'PET 512.raw',
  load_mode: 'metadata_streamed', is_depth_profile: false, analysis_supported: true,
  raw_analysis_supported: true, raw_image_supported: true, image_shape: [512, 512], n_cycles: 1, generation: 1 });
const surfaceProjection = (images = {}, tic = null) => ({ generation: 1, images, tic,
  provenance: { sampled: false, aggregation: 'sum', n_cycles: 1, cycle_range: [0, 0] } });
const surfacePayload = (label, value) => {
  const counts = new Array(512 * 512).fill(0);
  counts[0] = value; counts[256 * 512 + 256] = 1; counts[511 * 512 + 511] = value + 7;
  return { label, counts, width: 512, height: 512, pixel_size_um: 0.5,
    stats: { sum: value * 2 + 8, max: value + 7, min: 0 } };
};

test('a streamed 512-pixel surface RAW supports single-cycle TIC, selected ions, RGB and cached display changes', async () => {
  const pet = { ...peak(193), ion_label: 'C10H9O4+' }, fragment = { ...peak(77), ion_label: 'C6H5+' };
  const f = await fixture({ dataset: streamedSurface(), peakHistory: [pet, fragment] });
  assert.equal(f.requests.length, 0, 'a supported streamed surface must not use the dense cube endpoint');
  assert.equal(f.projections[0].body.include_tic, true);
  const tic = surfacePayload('TIC', 1024);
  await f.completeProjection(0, surfaceProjection({}, tic));
  assert.equal(f.canvas.image.width, 512); assert.equal(f.canvas.image.height, 512);
  assert.equal(f.canvas.image.counts, tic.counts);
  assert.match(f.el('.img-info').textContent, /512×512 px.*images.projection.scope: 1 cycle/);
  assert.doesNotMatch(f.el('.img-info').textContent, /depth|410/);
  f.store.set({ selectedPeak: pet });
  assert.equal(f.projections[1].body.include_tic, false);
  const ion = surfacePayload('window-0', 193);
  await f.completeProjection(1, surfaceProjection({ 'window-0': ion }));
  assert.equal(f.canvas.image.label, 'C10H9O4+');
  assert.equal(f.canvas.image.counts[511 * 512 + 511], 200, 'full-resolution coordinates remain unchanged');
  await f.mode('rgb');
  assert.equal(f.projections[2].body.windows.length, 1, 'the selected ion is already cached');
  assert.equal(f.projections[2].body.windows[0].lo, fragment.mass_low);
  const green = surfacePayload('window-0', 77);
  await f.completeProjection(2, surfaceProjection({ 'window-0': green }));
  assert.equal(f.canvas.rgb.r.counts, ion.counts); assert.equal(f.canvas.rgb.g.counts, green.counts);
  assert.equal(f.canvas.rgb.b.empty, true);
  assert.match(f.el('.img-info').textContent, /R:C10H9O4\+.*G:C6H5\+.*1 cycle/);
  await f.mode('single');
  f.el('.sel-cmap').value = 'gray'; await f.el('.sel-cmap').fire('change');
  assert.equal(f.canvas.image.counts, ion.counts);
  await f.el('.btn-tic').fire('click'); await flush();
  assert.equal(f.canvas.image.counts, tic.counts);
  await f.mode('rgb');
  assert.equal(f.projections.length, 3, 'single/TIC/RGB display changes reuse validated projections');
  assert.equal(f.requests.length, 0);
  f.view.unmount();
});

test('a large streamed surface projection remains cancellable and never paints an abandoned job', async () => {
  const f = await fixture({ dataset: streamedSurface(), selectedPeak: peak(193) });
  const watch = await f.startProjection(0);
  await f.el('.img-cancel').fire('click'); await flush();
  assert.equal(watch.signal.aborted, true);
  assert.deepEqual(f.cancelled, ['projection-0']);
  assert.match(f.el('.img-empty').textContent, /images.projection.cancelled/);
  assert.equal(f.canvas.image, null); assert.equal(f.projected.length, 0);
  f.view.unmount();
});

test('exact image routing requires explicit original-RAW capability and preserves processed or imported cube imaging', async () => {
  for (const metadata of [
    { ...streamedSurface(), name: 'image.imzML', source_path: 'image.imzML', raw_analysis_supported: false, raw_image_supported: false },
    { ...streamedSurface(), load_mode: 'dense', raw_image_supported: false },
    { ...streamedSurface(), raw_image_supported: undefined },
  ]) {
    const f = await fixture({ dataset: metadata });
    assert.equal(f.projections.length, 0);
    assert.equal(f.requests.length, 1, 'existing dense imaging path remains available');
    await f.resolve(0, payload('TIC'));
    assert.equal(f.canvas.image.label, 'TIC');
    f.view.unmount();
  }
  const legacy = await fixture({ dataset: { ...streamedSurface(), load_mode: 'metadata_only', analysis_supported: false } });
  assert.equal(legacy.projections.length, 0); assert.equal(legacy.requests.length, 0);
  assert.equal(legacy.el('.img-info').textContent, 'notice.legacy');
  legacy.view.unmount();
});

test('an original dense PHI RAW sends exact selected mass bounds rather than rendering neighbouring histogram bins', async () => {
  // Bounds and totals are from the independent PMMA narrow-window audit. This
  // view test checks routing/preservation; the real RAW comparison is separate.
  const pmma = { mass: 85.03304716619284, mass_low: 84.89426182829953,
    mass_high: 85.17183250408615, ion_label: 'C4H5O2-' };
  const f = await fixture({ dataset: { ...streamedSurface(), name: 'PMMA.raw', source_path: 'PMMA.raw',
    image_shape: [1, 2], load_mode: 'dense' }, selectedPeak: pmma, peakHistory: [pmma] });
  assert.equal(f.requests.length, 0, 'do not request the approximate histogram image');
  assert.deepEqual(JSON.parse(JSON.stringify(f.projections[0].body)), {
    windows: [{ label: 'window-0', lo: pmma.mass_low, hi: pmma.mass_high }], include_tic: false, generation: 1,
  });
  const exact = { ...payload('window-0'), counts: [75755, 1], stats: { sum: 75756, max: 75755 } };
  await f.completeProjection(0, surfaceProjection({ 'window-0': exact }));
  assert.equal(f.canvas.image.label, 'C4H5O2-');
  assert.equal(f.canvas.image.counts, exact.counts);
  assert.equal(f.canvas.image.stats.sum, 75756);
  assert.match(f.el('.img-info').textContent, /75,756/);
  assert.doesNotMatch(f.el('.img-info').textContent, /84,656/);
  await f.mode('rgb');
  assert.equal(f.canvas.rgb.r.counts, exact.counts);
  await f.mode('single');
  f.el('.sel-cmap').value = 'gray'; await f.el('.sel-cmap').fire('change');
  assert.equal(f.projections.length, 1, 'the exact window remains reusable in single and RGB modes');
  assert.equal(f.requests.length, 0);
  f.view.unmount();
});
