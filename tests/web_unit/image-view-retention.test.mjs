import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const flush = () => new Promise((resolve) => setImmediate(resolve));
const peak = (mass) => ({ peak_id: String(mass), mass, mass_low: mass - 0.1, mass_high: mass + 0.1 });
const payload = (label, offset = 0) => ({ label, mass: offset, width: 4, height: 4,
  counts: Array.from({ length: 16 }, (_, index) => index + 1 + offset),
  stats: { sum: 136 + 16 * offset, min: 1 + offset, max: 16 + offset }, pixel_size_um: 1 });

function drawingContext() {
  return {
    strokes: [], stack: [], setTransform() {}, drawImage() {}, putImageData() {}, fillRect() {}, fillText() {},
    createImageData(width, height) { return { data: new Uint8ClampedArray(width * height * 4) }; },
    clearRect() { this.strokes = []; }, measureText(text) { return { width: String(text).length * 6 }; },
    strokeRect(x, y, w, h) { this.strokes.push({ x, y, w, h, color: this.strokeStyle }); },
    setLineDash() {}, save() { this.stack.push({ strokeStyle: this.strokeStyle, lineWidth: this.lineWidth }); },
    restore() { Object.assign(this, this.stack.pop()); },
  };
}

// Execute both production modules. Only transport, translation and dialog
// boundaries are replaced; pointer ROI calculation and drawing are real.
async function fixture(patch = {}, { realDialog = false } = {}) {
  const listeners = new Map(), requests = [], projections = [], watches = [], downloads = [], cancelled = [];
  const renderers = [], observers = [], frames = new Map(), dialogs = [];
  const modalRoot = new Element(), documentListeners = new Map(), dialogObservers = [], multivariateSubmissions = [];
  modalRoot.replaceChildren = (...children) => { modalRoot.children = []; children.forEach((child) => modalRoot.appendChild(child)); };
  let language = 'en', frame = 0;
  const store = {
    dataset: { name: 'A', generation: 1 }, datasetRevision: 1, loadingDataset: false,
    annotation: { revision: 'A:1' }, selectedPeak: null, selectedPeaks: [], peakHistory: [], ...patch,
    on(topic, callback) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic).add(callback); return () => listeners.get(topic).delete(callback);
    },
    set(changes) {
      Object.assign(this, changes);
      for (const key of Object.keys(changes)) this.emit(key, this[key]);
    },
    emit(topic, value) { for (const callback of listeners.get(topic) || []) callback(value); },
  };
  const api = {
    ionImage(params, options) {
      return new Promise((resolve, reject) => requests.push({ params, ...options, resolve, reject }));
    },
    projectImages(body) { return new Promise((resolve, reject) => projections.push({ body, resolve, reject })); },
    watchJob(id, options) {
      return new Promise((resolve, reject) => {
        watches.push({ id, ...options, resolve, reject });
        options.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
      });
    },
    projectedImages(id, options) {
      return new Promise((resolve, reject) => downloads.push({ id, ...options, resolve, reject }));
    },
    async cancelJob(id) { cancelled.push(id); },
    async multivariateContext() {
      return { supported: true, generation: store.dataset.generation, n_cycles: 1, source: 'synthetic dense fixture',
        max_count: { pca: 3, kmeans: 3, mcr: 3 } };
    },
    async multivariate(body) { multivariateSubmissions.push(body); throw new Error('Unexpected multivariate submission'); },
  };
  const context = vm.createContext({ AbortController, Uint8ClampedArray,
    window: { devicePixelRatio: 1 },
    document: { activeElement: null, getElementById: () => modalRoot,
      addEventListener(event, callback) {
        if (!documentListeners.has(event)) documentListeners.set(event, new Set());
        documentListeners.get(event).add(callback);
      },
      removeEventListener(event, callback) { documentListeners.get(event)?.delete(callback); },
      createElement(tag) {
      const element = new Element(tag); element.ctx = drawingContext();
      element.getContext = () => element.ctx; element.setPointerCapture = () => {};
      Object.defineProperty(element, 'isConnected', { get: () => modalRoot.children.includes(element) });
      return element;
    } },
    MutationObserver: class {
      constructor(callback) { this.callback = callback; dialogObservers.push(this); }
      observe() {} disconnect() { this.disconnected = true; }
    },
    ResizeObserver: class {
      constructor(callback) { this.callback = callback; observers.push(this); }
      observe() {} disconnect() { this.disconnected = true; }
    },
    requestAnimationFrame(callback) { frames.set(++frame, callback); return frame; },
    cancelAnimationFrame(id) { frames.delete(id); },
  });
  const rendererModule = new vm.SourceTextModule(await readFile(new URL(
    '../../tof_sims_studio/web/js/components/ion-image.js', import.meta.url), 'utf8'), { context });
  await rendererModule.link(() => new vm.SyntheticModule(['THEME'], function () {
    this.setExport('THEME', { chartBg: 'white', panelBorder: 'gray', colorbarBorder: 'gray', axisText: 'black' });
  }, { context }));
  await rendererModule.evaluate();
  class Canvas extends rendererModule.namespace.IonImageCanvas {
    constructor(container) {
      container.clientWidth = 450; container.clientHeight = 350;
      super(container); renderers.push(this);
    }
  }
  let showDialog = (options) => {
    const dialog = { ...options, close() { this.closed = true; } }; dialogs.push(dialog); return dialog;
  };
  if (realDialog) {
    const dialogModule = new vm.SourceTextModule(await readFile(new URL(
      '../../tof_sims_studio/web/js/components/multivariate-dialog.js', import.meta.url), 'utf8'), { context });
    const dialogMocks = { '../async-state.js': lifecycle, '../api.js': { api }, '../store.js': { store },
      '../i18n.js': { t: (key) => `${language}:${key}` } };
    await dialogModule.link((specifier) => {
      const exports = dialogMocks[specifier]; assert.ok(exports, `Unexpected dialog import: ${specifier}`);
      return new vm.SyntheticModule(Object.keys(exports), function () {
        for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
      }, { context });
    });
    await dialogModule.evaluate();
    showDialog = (options) => {
      const dialog = dialogModule.namespace.showMultivariateDialog(options); dialogs.push(dialog); return dialog;
    };
  }
  const mocks = {
    '../async-state.js': lifecycle, '../api.js': { api }, '../store.js': { store },
    '../i18n.js': { t: (key) => `${language}:${key}` },
    '../components/ion-image.js': { IonImageCanvas: Canvas, COLORMAP_NAMES: rendererModule.namespace.COLORMAP_NAMES },
    './peaks.js': { integrationWindow: (item) => [item.mass_low, item.mass_high] },
    '../components/multivariate-dialog.js': { showMultivariateDialog: showDialog },
  };
  const source = await readFile(new URL('../../tof_sims_studio/web/js/views/images.js', import.meta.url), 'utf8');
  const module = new vm.SourceTextModule(source, { context });
  await module.link((specifier) => {
    const exports = mocks[specifier]; assert.ok(exports, `Unexpected import: ${specifier}`);
    return new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
    }, { context });
  });
  await module.evaluate();
  const container = new Element(); module.namespace.mount(container);
  return {
    store, requests, projections, watches, downloads, cancelled, renderers, observers, frames, dialogs, container,
    modalRoot, documentListeners, dialogObservers, multivariateSubmissions,
    view: module.namespace, get canvas() { return renderers.at(-1); }, el: (selector) => container.querySelector(selector),
    countListeners() { return [...listeners.values()].reduce((sum, set) => sum + set.size, 0); },
    async resolve(index, image) { requests[index].resolve(image); await flush(); },
    async reject(index, message) { requests[index].reject(new Error(message)); await flush(); },
    async mode(value) { this.el(`input[name="img-mode"][value="${value}"]`).fire('change'); await flush(); },
    async cmap(value) { this.el('.sel-cmap').value = value; await this.el('.sel-cmap').fire('change'); },
    remount(nextLanguage = language) {
      // Same unmount + host clear + mount sequence used by the shell for tabs
      // and its language event, not a simulated call to a private refresh.
      this.view.unmount(); container.innerHTML = ''; language = nextLanguage; this.view.mount(container);
    },
    selectRoi() {
      const rect = this.canvas._imageRect();
      const pointer = (event, x, y) => {
        for (const callback of this.canvas.canvas.listeners.get(event) || []) callback({ offsetX: x, offsetY: y, pointerId: 1 });
      };
      pointer('pointerdown', rect.x + 1.2 * rect.scale, rect.y + 1.2 * rect.scale);
      pointer('pointerup', rect.x + 1.8 * rect.scale, rect.y + 1.8 * rect.scale);
      return this.canvas.getRoi();
    },
    async startProjection(index) {
      const id = `projection-${index}`; projections[index].resolve({ job_id: id }); await flush();
      return watches.find((item) => item.id === id);
    },
    async completeProjection(index, result) {
      const watch = await this.startProjection(index);
      watch.resolve({ status: 'succeeded', result: { result_id: watch.id, generation: store.dataset.generation } });
      await flush(); downloads.at(-1).resolve({ result_id: watch.id, generation: store.dataset.generation,
        provenance: { sampled: false, aggregation: 'sum', n_cycles: 410 }, ...result }); await flush();
    },
  };
}

function assertRoi(f, bounds) {
  assert.deepEqual(JSON.parse(JSON.stringify(f.canvas.getRoi())), JSON.parse(JSON.stringify(bounds)));
  assert.ok(f.canvas.ctx.strokes.some((stroke) => stroke.color === '#ffffff'), 'Retained ROI must be drawn');
  assert.match(f.el('.roi-table').textContent, /\(1,1\)–\(2,2\)/);
}

test('single image, TIC override, colormap and real ROI survive repeated shell and language remount without IO', async () => {
  const selected = peak(27), f = await fixture({ selectedPeak: selected });
  await f.resolve(0, payload('Al', 27));
  f.el('.btn-tic').fire('click'); await flush();
  const tic = payload('TIC'); await f.resolve(1, tic); await f.cmap('viridis');
  const bounds = f.selectRoi(), originalTable = f.el('.roi-table').textContent;
  const mountedListeners = f.countListeners();
  for (let index = 0; index < 4; index++) {
    const old = f.canvas, observer = f.observers.at(-1);
    f.remount(index % 2 ? 'en' : 'zh'); await flush();
    assert.equal(old._destroyed, true); assert.equal(observer.disconnected, true);
    assert.equal(f.canvas.image, tic, 'An explicit TIC must not be replaced by the selected peak');
    assert.equal(f.canvas.colormap, 'viridis'); assert.equal(f.el('.sel-cmap').value, 'viridis');
    assert.equal(f.requests.length, 2); assertRoi(f, bounds);
    assert.equal(f.el('.roi-table').textContent.replace(/zh:/g, 'en:'), originalTable);
    assert.equal(f.countListeners(), mountedListeners, 'View listeners must not accumulate');
    assert.equal(f.frames.size, 1, 'Only the current renderer may retain a first-paint callback');
  }
  f.view.unmount(); assert.equal(f.frames.size, 0);
  assert.equal(f.countListeners(), 6, 'Only the bounded module invalidation subscriptions remain');
});

test('RGB custom channels and each source-count ROI survive a shell remount with retained hidden colormap', async () => {
  const f = await fixture({ peakHistory: [10, 20, 30, 40].map(peak) });
  await f.resolve(0, payload('TIC')); await f.cmap('gray'); await f.mode('rgb');
  const red = payload('red', 10), green = payload('green', 20), blue = payload('blue', 30);
  await f.resolve(1, red); await f.resolve(2, green); await f.resolve(3, blue);
  f.el('.rgb-g').value = '40'; f.el('.rgb-g').fire('change'); await flush();
  const replacement = payload('custom green', 40); await f.resolve(4, replacement);
  const bounds = f.selectRoi();
  const table = f.el('.roi-table').textContent;
  f.remount('zh'); await flush();
  assert.equal(f.requests.length, 5); assert.equal(f.canvas.rgb.r, red);
  assert.equal(f.canvas.rgb.g, replacement); assert.equal(f.canvas.rgb.b, blue);
  assert.equal(f.el('.rgb-r').value, '10'); assert.equal(f.el('.rgb-g').value, '40'); assert.equal(f.el('.rgb-b').value, '30');
  assert.equal(f.el('input[name="img-mode"][value="rgb"]').checked, true);
  assert.equal(f.el('.rgb-panel').hidden, false); assert.equal(f.el('.cmap-ctl').hidden, true);
  assert.equal(f.canvas.colormap, 'gray'); assertRoi(f, bounds);
  assert.equal(f.el('.roi-table').textContent.replace(/zh:/g, 'en:'), table);
  assert.deepEqual(red.counts, payload('red', 10).counts, 'Display restoration cannot rewrite counts');
  await f.mode('single'); await f.resolve(5, payload('TIC again'));
  assert.equal(f.canvas.colormap, 'gray'); f.view.unmount();
});

test('completed signed multivariate component, summary, evidence and ROI restore with no computation or image request', async () => {
  const f = await fixture(); await f.resolve(0, payload('TIC'));
  await f.el('.btn-multivariate').fire('click');
  const result = { algorithm: 'pca', generation: 1, result_id: 'pca-1', parameters: { cycle: 0, count: 2 },
    summary: { n_pixels: 16 }, provenance: { mass_axis_scope: 'source_dataset_axis_not_annotation_calibrated' },
    images: ['PC 1', 'PC 2'].map((label, index) => ({ ...payload(label), kind: 'score',
      counts: Array.from({ length: 16 }, (_, i) => i - 8 - index), stats: { min: -9, max: 7, sum: -8 } })) };
  f.dialogs[0].onResult(result);
  f.el('.mv-image-select').value = '1'; await f.el('.mv-image-select').fire('change');
  await f.cmap('fire'); const bounds = f.selectRoi();
  const audit = f.el('.mv-audit').querySelector('pre').textContent;
  f.remount('zh'); await flush();
  assert.equal(f.requests.length, 1); assert.equal(f.dialogs.length, 1);
  assert.equal(f.dialogs[0].closed, true); assert.equal(f.canvas.image, result.images[1]);
  assert.equal(f.el('.mv-image-select').value, '1'); assert.equal(f.el('.mv-results').hidden, false);
  assert.equal(f.el('.mv-audit').querySelector('pre').textContent, audit);
  assert.match(f.el('.mv-summary').textContent, /16/); assert.equal(f.canvas.colormap, 'fire'); assertRoi(f, bounds);
  f.view.unmount();
});

for (const [name, change] of [
  ['new dataset', (f) => f.store.set({ dataset: { name: 'B', generation: 1 } })],
  ['open/reload revision', (f) => f.store.set({ datasetRevision: 2 })],
  ['source generation', (f) => { f.store.dataset.generation = 2; f.store.emit('dataset', f.store.dataset); }],
  ['annotation or calibration', (f) => f.store.set({ annotation: { revision: 'A:2', calibration: { coefficients: [1, 2] } } })],
  ['primary peak', (f) => f.store.set({ selectedPeak: peak(20) })],
  ['multi-selection', (f) => f.store.set({ selectedPeaks: [peak(10), peak(20)] })],
  ['peak window mutation', (f) => { f.store.selectedPeak.mass_high += 0.01; f.store.emit('selectedPeak', f.store.selectedPeak); }],
]) {
  test(`${name} while inactive invalidates the previous image and ROI`, async () => {
    const f = await fixture({ selectedPeak: peak(10), selectedPeaks: [peak(10)] });
    await f.resolve(0, payload('old', 10)); await f.cmap('gray'); f.selectRoi(); f.view.unmount();
    change(f); f.view.mount(f.container); await flush();
    assert.equal(f.canvas.image, null); assert.equal(f.canvas.getRoi(), null);
    assert.equal(f.el('.roi-table').textContent, ''); assert.equal(f.requests.length, 2);
    assert.equal(f.canvas.colormap, 'inferno'); await f.resolve(1, payload('fresh', 20));
    assert.equal(f.canvas.image.label, 'fresh'); f.view.unmount();
  });
}

test('selection away and back and failed open intent cannot resurrect an old completed presentation', async () => {
  const a = peak(10), f = await fixture({ selectedPeak: a }); await f.resolve(0, payload('A', 10));
  f.view.unmount(); f.store.set({ selectedPeak: peak(20) }); f.store.set({ selectedPeak: a });
  f.view.mount(f.container); await flush(); assert.equal(f.requests.length, 2); assert.equal(f.canvas.image, null);
  await f.resolve(1, payload('new A', 10)); f.view.unmount();
  f.store.set({ loadingDataset: true }); f.store.set({ loadingDataset: false }); f.view.mount(f.container);
  assert.equal(f.canvas.image, null); assert.equal(f.requests.length, 3); f.view.unmount();
});

test('pending and failed RGB replacement cannot restore completed old pixels, and late reply cannot paint the new canvas', async () => {
  for (const failed of [false, true]) {
    const f = await fixture({ selectedPeak: peak(10), peakHistory: [peak(10)] });
    await f.resolve(0, payload('single')); await f.mode('rgb'); await f.resolve(1, payload('red', 10));
    f.store.set({ selectedPeak: peak(20) });
    if (failed) await f.reject(2, 'replacement failed');
    const old = f.canvas; f.remount(); await flush();
    assert.equal(old._destroyed, true); assert.equal(f.canvas.image, null); assert.equal(f.canvas.rgb, null);
    assert.equal(f.el('input[name="img-mode"][value="single"]').checked, true);
    assert.equal(f.requests.length, 4); assert.equal(f.requests[2].signal.aborted, true);
    if (!failed) await f.resolve(2, payload('late red', 20));
    assert.equal(f.canvas.image, null); await f.resolve(3, payload('fresh single', 20));
    assert.equal(f.canvas.image.label, 'fresh single'); f.view.unmount();
  }
});

test('active annotation and selection publication clears old ROI and starts only one fresh image request', async () => {
  const selected = peak(10), f = await fixture({ selectedPeak: selected, selectedPeaks: [selected] });
  await f.resolve(0, payload('original', 10)); f.selectRoi();
  const updated = { ...selected, mass_low: 9.95 };
  f.store.set({ annotation: { revision: 'A:2' }, selectedPeak: updated, selectedPeaks: [updated] });
  assert.equal(f.canvas.image, null); assert.equal(f.el('.roi-table').textContent, '');
  await flush(); assert.equal(f.requests.length, 2); assert.equal(f.requests[1].params.lo, 9.95);
  await f.resolve(1, payload('current', 10)); f.remount(); await flush();
  assert.equal(f.requests.length, 2); assert.equal(f.canvas.image.label, 'current'); f.view.unmount();
});

test('an unsubmitted multivariate dialog retains the last complete component while stale callbacks cannot revive old components', async () => {
  const f = await fixture(); await f.resolve(0, payload('TIC'));
  await f.el('.btn-multivariate').fire('click');
  const result = { algorithm: 'pca', generation: 1, result_id: 'old', parameters: { cycle: 0 }, summary: {},
    images: [{ ...payload('old PC'), kind: 'score' }] };
  f.dialogs[0].onResult(result); assert.equal(f.canvas.image.label, 'old PC');
  await f.el('.btn-multivariate').fire('click');
  f.remount(); await flush(); assert.equal(f.canvas.image.label, 'old PC'); assert.equal(f.requests.length, 1);
  f.dialogs[1].onResult({ ...result, images: [{ ...payload('late PC'), kind: 'score' }] });
  assert.equal(f.canvas.image.label, 'old PC', 'A closed previous-view dialog cannot replace the completed component');
  await f.el('.btn-multivariate').fire('click');
  f.store.set({ annotation: { revision: 'A:2' } }); await flush();
  f.dialogs[2].onResult(result); assert.equal(f.canvas.image, null);
  assert.equal(f.requests.length, 2); await f.resolve(1, payload('new annotation TIC')); f.view.unmount();
});

for (const mode of ['single', 'rgb']) for (const closeAction of ['close button', 'Escape']) {
  test(`the actual multivariate dialog ${closeAction} before Run retains completed RAW ${mode}, ROI and colormap without another POST`, async () => {
    const f = await fixture({ dataset: { name: 'surface', generation: 1, raw_image_supported: true, analysis_supported: true },
      selectedPeak: peak(27), peakHistory: [27, 69, 12].map(peak) }, { realDialog: true });
    const red = payload('window-0', 27);
    await f.completeProjection(0, { images: { 'window-0': red } }); await f.cmap('viridis');
    if (mode === 'rgb') {
      await f.mode('rgb');
      await f.completeProjection(1, { images: { 'window-0': payload('window-0', 69), 'window-1': payload('window-1', 12) } });
    }
    const image = f.canvas.image, rgb = f.canvas.rgb && { ...f.canvas.rgb };
    const sourceCounts = image.counts.slice();
    const bounds = f.selectRoi(), table = f.el('.roi-table').textContent;
    const projectionCount = f.projections.length, downloadCount = f.downloads.length;
    const channels = mode === 'rgb' ? ['r', 'g', 'b'].map((channel) => f.el(`.rgb-${channel}`).value) : null;
    await f.el('.btn-multivariate').fire('click'); await flush();
    assert.equal(f.modalRoot.children.length, 1, 'The actual dialog is open');
    assert.equal(f.modalRoot.querySelector('.mv-run').disabled, false, 'Context loaded but Run has not been activated');
    if (closeAction === 'close button') await f.modalRoot.querySelector('.mv-close').fire('click');
    else {
      let prevented = false;
      for (const callback of [...f.documentListeners.get('keydown') || []]) callback({ key: 'Escape', preventDefault() { prevented = true; } });
      assert.equal(prevented, true);
    }
    assert.equal(f.modalRoot.children.length, 0); assert.equal(f.documentListeners.get('keydown').size, 0);
    assert.equal(f.dialogObservers.at(-1).disconnected, true); assert.equal(f.multivariateSubmissions.length, 0);
    assert.equal(f.canvas.image, image); assertRoi(f, bounds);
    f.remount('zh'); await flush();
    assert.equal(f.projections.length, projectionCount, 'Retaining a completed image cannot start another RAW projection POST');
    assert.equal(f.downloads.length, downloadCount); assert.equal(f.requests.length, 0);
    assert.equal(f.canvas.colormap, 'viridis'); assert.equal(f.el('.sel-cmap').value, 'viridis');
    assert.equal(f.el(`input[name="img-mode"][value="${mode}"]`).checked, true);
    assert.deepEqual(image.counts, sourceCounts); assertRoi(f, bounds);
    assert.equal(f.el('.roi-table').textContent.replace(/zh:/g, 'en:'), table);
    if (mode === 'single') assert.equal(f.canvas.image, image);
    else {
      for (const channel of ['r', 'g', 'b']) assert.equal(f.canvas.rgb[channel], rgb[channel]);
      assert.deepEqual(['r', 'g', 'b'].map((channel) => f.el(`.rgb-${channel}`).value), channels);
    }
    assert.equal(f.multivariateSubmissions.length, 0); f.view.unmount();
  });
}

test('a completed RAW projection remains exact and reusable across remount; cancelled work is discarded', async () => {
  const metadata = { name: 'depth', generation: 1, raw_image_supported: true, analysis_supported: true, n_cycles: 410 };
  const f = await fixture({ dataset: metadata, selectedPeak: peak(27) });
  const al = payload('window-0', 27);
  await f.completeProjection(0, { images: { 'window-0': al } });
  const before = f.canvas.image; const bounds = f.selectRoi(); f.remount('zh'); await flush();
  assert.equal(f.projections.length, 1); assert.equal(f.requests.length, 0);
  assert.equal(f.canvas.image, before); assert.equal(f.canvas.image.counts, al.counts);
  assert.match(f.el('.img-info').textContent, /410 cycle/); assertRoi(f, bounds);
  f.store.set({ selectedPeak: peak(69) }); const watch = await f.startProjection(1);
  await f.el('.img-cancel').fire('click'); await flush(); assert.equal(watch.signal.aborted, true);
  assert.deepEqual(f.cancelled, ['projection-1']); f.remount(); await flush();
  assert.equal(f.canvas.image, null); assert.equal(f.projections.length, 3);
  const late = await f.startProjection(2); f.view.unmount(); await flush(); assert.equal(late.signal.aborted, true);
});

test('ROI restoration rejects out-of-image or fractional bounds and does not mutate source counts', async () => {
  const f = await fixture(); const image = payload('TIC'); await f.resolve(0, image);
  const valid = f.selectRoi(); f.canvas.restoreRoi(valid); assertRoi(f, valid);
  for (const bounds of [{ ...valid, x1: 4 }, { ...valid, x0: -1 }, { ...valid, y1: 1.5 }, { ...valid, x1: 0 }]) {
    f.canvas.restoreRoi(bounds); assert.equal(f.canvas.getRoi(), null);
  }
  assert.deepEqual(image.counts, payload('TIC').counts); f.view.unmount();
});
