import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { RequestScope } from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const flush = () => new Promise((resolve) => setImmediate(resolve));
const spectrum = (label, lo = 0, hi = 100) => ({ label, mass: [lo, (lo + hi) / 2, hi], intensity: [1, 20, 1], full_range: [0, 100] });
const dataset = (patch = {}) => ({
  name: 'sample.raw', source_path: 'sample.raw', analysis_supported: true,
  image_shape: [2, 2], mass_range_amu: [0, 100], n_cycles: 1,
  instrument: 'PHI', polarity: 'positive', load_mode: 'dense', ...patch,
});

async function fixture(patch = {}) {
  const listeners = new Map();
  const requests = [], charts = [], events = [];
  let dialogs = 0, toolsOptions = null, subspectraOptions = null, toolCloses = 0;
  const store = {
    dataset: dataset(), datasetRevision: 1, spectrum: spectrum('full'),
    annotation: null, activeJob: null, loadingDataset: false, selectedPeak: null,
    ...patch,
    on(topic, callback) {
      if (!listeners.has(topic)) listeners.set(topic, new Set());
      listeners.get(topic).add(callback);
      return () => listeners.get(topic).delete(callback);
    },
    emit(topic, value) {
      events.push([topic, value]);
      for (const callback of listeners.get(topic) || []) callback(value);
    },
    set(changes) {
      Object.assign(this, changes);
      for (const key of Object.keys(changes)) this.emit(key, this[key]);
    },
  };
  const api = {
    spectrum(params, options) {
      return new Promise((resolve, reject) => requests.push({ params, options, resolve, reject }));
    },
  };
  // Reproduce the real chart's range callback, including callbacks from reset,
  // so duplicate go-to requests and recursive refreshes cannot hide in a mock.
  class Chart {
    constructor() { this.homeX = null; this.paints = []; this.overlays = {}; charts.push(this); }
    setData(data, { reset = true } = {}) {
      assert.ok(!this.destroyed, 'A destroyed chart received data');
      this.data = data; this.paints.push(data);
      if (reset || this.homeX === null) {
        this.xMin = data.mass[0] ?? 0;
        this.xMax = data.mass.at(-1) ?? 1;
        this.homeX = [this.xMin, this.xMax];
        this.onRangeChange?.(this.xMin, this.xMax);
      }
    }
    setRange(lo, hi) { this.xMin = lo; this.xMax = hi; this.onRangeChange?.(lo, hi); }
    setOptions() {}
    setOverlays(overlays) { Object.assign(this.overlays, overlays); }
    destroy() { this.destroyed = true; }
  }
  const context = vm.createContext({ document: { createElement: (tag) => new Element(tag) } });
  const mocks = {
    '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key },
    '../async-state.js': { RequestScope },
    '../components/spectrum-chart.js': { SpectrumChart: Chart },
    '../components/calibration-dialog.js': { showCalibrationDialog: () => { dialogs++; } },
    '../components/spectral-tools-dialog.js': { showSpectralToolsDialog: (options) => { toolsOptions = options; return () => { toolCloses++; }; } },
    '../components/subspectra-dialog.js': { showSubspectraDialog: (options) => { subspectraOptions = options; return () => { toolCloses++; }; } },
  };
  const source = await readFile(new URL('../../tof_sims_studio/web/js/views/spectrum.js', import.meta.url), 'utf8');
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
  return {
    store, requests, events, container, view: module.namespace,
    get chart() { return charts.at(-1); }, get dialogs() { return dialogs; },
    get toolsOptions() { return toolsOptions; }, get subspectraOptions() { return subspectraOptions; }, get toolCloses() { return toolCloses; },
    el: (selector) => container.querySelector(selector),
    async resolve(index, data) { requests[index].resolve(data); await flush(); },
    async reject(index, message) { requests[index].reject(new Error(message)); await flush(); },
  };
}

test('theoretical overlay is explicit, independently removable, and retired with a new spectrum', async () => {
  const f = await fixture({ dataset: dataset({ generation: 4 }) });
  const original = f.store.spectrum;
  await f.el('.ctl-spectral-tools').fire('click');
  const markers = [{ mass: 12, relative_intensity: 1, label: 'C' }, { mass: 13, relative_intensity: .01, label: 'M+1' }];
  f.toolsOptions.onOverlay({ formula: 'C', generation: 4, markers });
  assert.equal(f.chart.overlays.references, markers);
  assert.equal(f.store.spectrum, original);
  assert.equal(f.el('.spectrum-reference-hint').hidden, false);
  await f.el('.ctl-clear-reference').fire('click');
  assert.equal(f.chart.overlays.references.length, 0);
  f.toolsOptions.onOverlay({ formula: 'C', generation: 4, markers });
  f.store.set({ spectrum: spectrum('changed') });
  assert.equal(f.chart.overlays.references.length, 0);
  f.toolsOptions.onOverlay({ formula: 'C', generation: 4, markers });
  assert.equal(f.chart.overlays.references.length, 0, 'old dialog may not paint a replacement source');
  f.view.unmount();
  assert.equal(f.toolCloses, 1);
});

test('sub-spectrum receives the visible interval without changing the original source', async () => {
  const f = await fixture();
  const original = f.store.spectrum;
  f.chart.setRange(10, 20);
  await f.el('.ctl-subspectra').fire('click');
  assert.deepEqual(Array.from(f.subspectraOptions.initialRange), [10, 20]);
  assert.equal(f.store.spectrum, original);
});

test('only the latest spectrum range response can paint the chart', async () => {
  const f = await fixture();
  f.chart.setRange(10, 12);
  f.chart.setRange(20, 22);
  assert.equal(f.requests.length, 2);
  assert.equal(f.requests[0].options.signal.aborted, true);
  await f.resolve(1, spectrum('latest', 20, 22));
  await f.resolve(0, spectrum('stale', 10, 12));
  assert.equal(f.chart.data.label, 'latest');
  assert.deepEqual([f.chart.xMin, f.chart.xMax], [20, 22]);
  f.view.unmount();
});

test('reset and full-range zoom invalidate detailed requests and restore full cached data', async () => {
  const f = await fixture();
  f.chart.setRange(10, 12);
  await f.el('.ctl-reset').fire('click');
  await f.resolve(0, spectrum('late detail', 10, 12));
  assert.equal(f.chart.data.label, 'full');
  f.chart.setRange(30, 32);
  f.chart.setRange(0, 100);
  await f.resolve(1, spectrum('late detail 2', 30, 32));
  assert.equal(f.chart.data.label, 'full');
  assert.equal(f.requests.length, 2);
  f.view.unmount();
});

test('go-to performs one request and bounds an out-of-range target to the spectrum', async () => {
  const f = await fixture();
  f.el('.ctl-goto').value = '69';
  await f.el('.ctl-goto').fire('change');
  assert.equal(f.requests.length, 1);
  assert.deepEqual([f.requests[0].params.x0, f.requests[0].params.x1], [66, 72]);
  await f.resolve(0, spectrum('69 window', 66, 72));
  assert.equal(f.requests.length, 1);
  f.el('.ctl-goto').value = '999';
  await f.el('.ctl-goto').fire('change');
  assert.deepEqual([f.requests[1].params.x0, f.requests[1].params.x1], [94, 100]);
  f.view.unmount();
  await f.resolve(1, spectrum('beyond', 94, 100));
});

test('unmount and remount cannot receive an earlier chart request', async () => {
  const f = await fixture();
  const oldChart = f.chart;
  f.chart.setRange(10, 12);
  const oldPaints = oldChart.paints.length;
  f.view.unmount();
  f.view.mount(f.container);
  oldChart.setRange(40, 42);
  assert.equal(f.requests.length, 1, 'Queued range events from a destroyed chart must not start a new request');
  await f.resolve(0, spectrum('old mounted view', 10, 12));
  assert.equal(oldChart.destroyed, true);
  assert.equal(oldChart.paints.length, oldPaints);
  assert.equal(f.chart.data.label, 'full');
  f.view.unmount();
});

test('remounted spectrum controls reflect the chart options retained by the view', async () => {
  const f = await fixture();
  f.el('.ctl-log').checked = true;
  await f.el('.ctl-log').fire('change');
  f.el('.ctl-marks').checked = false;
  await f.el('.ctl-marks').fire('change');
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.el('.ctl-log').checked, true);
  assert.equal(f.el('.ctl-marks').checked, false);
  f.view.unmount();
});

test('dataset intent invalidates pending ranges before a new dataset has finished loading', async () => {
  const f = await fixture();
  f.chart.setRange(10, 12);
  f.store.set({ datasetRevision: 2, loadingDataset: true });
  await f.resolve(0, spectrum('previous dataset', 10, 12));
  assert.equal(f.chart.data.label, 'full');
  assert.equal(f.el('.ctl-calibration').disabled, true);
  f.store.set({ dataset: dataset({ name: 'new.raw' }), spectrum: null, annotation: null });
  assert.equal(f.chart.data.mass.length, 0);
  f.view.unmount();
});

test('only current range errors are reported and rejected requests do not leak', async () => {
  const f = await fixture();
  f.chart.setRange(10, 12);
  f.chart.setRange(20, 22);
  await f.reject(0, 'stale network error');
  await f.reject(1, 'current network error');
  const toasts = f.events.filter(([topic]) => topic === 'toast');
  assert.equal(toasts.length, 1);
  assert.equal(toasts[0][1].message, 'current network error');
  f.view.unmount();
});

test('translated metadata notice retains appended streaming failure evidence', async () => {
  const f = await fixture({ dataset: dataset({ notice: 'Spectrum metadata loaded; the dense in-memory cube was skipped. A total spectrum will be streamed instead. Total spectrum streaming failed: truncated event record at 1024' }) });
  assert.equal(f.el('.spectrum-hint').hidden, false);
  assert.equal(f.el('.spectrum-hint').textContent, 'notice.spectrum Total spectrum streaming failed: truncated event record at 1024');
  f.store.set({ dataset: dataset({ notice: 'New unsupported format detail: damaged header' }) });
  assert.equal(f.el('.spectrum-hint').textContent, 'New unsupported format detail: damaged header');
  f.view.unmount();
});

test('large streamed surface notices describe total spectra and ion imaging without calling the source a depth profile', async () => {
  const notice = 'Spectrum metadata loaded; the dense in-memory cube was skipped. Total spectrum and ion images use streaming analysis.';
  const f = await fixture({ dataset: dataset({ is_depth_profile: false, load_mode: 'metadata_streamed', notice }) });
  assert.equal(f.el('.spectrum-hint').hidden, false);
  assert.equal(f.el('.spectrum-hint').textContent, 'notice.streamed');
  f.store.set({ dataset: dataset({ notice: `${notice} Total spectrum streaming failed: damaged event record` }) });
  assert.equal(f.el('.spectrum-hint').textContent, 'notice.streamed Total spectrum streaming failed: damaged event record');
  f.view.unmount();
});

test('manual calibration opens only for idle supported RAW datasets with a spectrum', async () => {
  const f = await fixture();
  assert.equal(f.el('.ctl-calibration').disabled, false);
  await f.el('.ctl-calibration').fire('click');
  assert.equal(f.dialogs, 1);
  for (const patch of [
    { dataset: dataset({ source_path: 'image.imzML' }) },
    { dataset: dataset({ analysis_supported: false }) },
    { dataset: dataset(), loadingDataset: true },
    { loadingDataset: false, activeJob: { id: 'annotation' } },
    { activeJob: null, spectrum: null },
  ]) {
    f.store.set(patch);
    assert.equal(f.el('.ctl-calibration').disabled, true);
    await f.el('.ctl-calibration').fire('click');
    assert.equal(f.dialogs, 1);
  }
  f.view.unmount();
});

test('QC and language refresh preserve the current zoom and only applied calibration is labeled', async () => {
  const f = await fixture();
  f.chart.setRange(20, 22);
  await f.resolve(0, spectrum('detail', 20, 22));
  f.store.set({ annotation: { calibration: { status: 'not_applied' } } });
  assert.equal(f.el('.spectrum-subtitle').textContent, '');
  f.store.set({ annotation: { calibration: { status: 'applied' } } });
  f.store.emit('langchange');
  assert.equal(f.el('.spectrum-subtitle').textContent, 'spectrum.calibrated');
  assert.equal(f.chart.data.label, 'detail');
  assert.deepEqual([f.chart.xMin, f.chart.xMax], [20, 22]);
  assert.equal(f.requests.length, 1);
  f.view.unmount();
});
