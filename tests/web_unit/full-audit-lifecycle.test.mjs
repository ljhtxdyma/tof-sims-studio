import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { RequestScope } from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

Element.prototype.dispatchEvent = function (event) {
  for (const callback of this.listeners.get(event.type) || []) callback({ ...event, target: this });
  return true;
};

const peak = (id, mass, intensity = 10) => ({ peak_id: id, mass, intensity, lo_mass: mass - 0.1, hi_mass: mass + 0.1, candidates: [] });
const dataset = {
  name: 'sample.raw', source_path: 'sample.raw', instrument: 'PHI', polarity: 'positive',
  image_shape: [2, 2], mass_range_amu: [0, 100], n_cycles: 1, analysis_supported: true, load_mode: 'dense',
};

async function fixture(kind, patch = {}) {
  const context = vm.createContext({
    document: {
      createElement: (tag) => new Element(tag),
      createTextNode(text) { const element = new Element('text'); element.textContent = text; return element; },
    },
    Event: class { constructor(type) { this.type = type; } },
  });
  const state = new vm.SourceTextModule(
    await readFile(new URL('../../tof_sims_studio/web/js/store.js', import.meta.url), 'utf8'), { context },
  );
  await state.link(() => new vm.SyntheticModule(['readArray', 'safeWrite'], function () {
    this.setExport('readArray', () => []);
    this.setExport('safeWrite', () => {});
  }, { context }));
  await state.evaluate();
  const store = state.namespace.store;
  store.set({ dataset, spectrum: { mass: [0, 50, 100], intensity: [1, 10, 1], full_range: [0, 100] },
    annotation: { peaks: [peak('a', 10, 30), peak('b', 20, 20), peak('c', 30)] }, ...patch });
  const charts = [], requests = [];
  class Chart {
    constructor() { this.overlays = {}; charts.push(this); }
    setData(data, { reset = true } = {}) {
      this.data = data;
      if (reset) { this.xMin = data.mass[0] ?? 0; this.xMax = data.mass.at(-1) ?? 1; }
    }
    setRange(lo, hi) { this.xMin = lo; this.xMax = hi; this.onRangeChange?.(lo, hi); }
    setOptions() {}
    setOverlays(overlays) { Object.assign(this.overlays, overlays); }
    destroy() { this.destroyed = true; }
  }
  const api = {
    llmStatus: async () => ({ server_running: false }),
    spectrum: (params) => { requests.push(params); return new Promise(() => {}); },
  };
  const mocks = {
    '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key },
    '../components/llm-dialog.js': { showLlmDialog: () => {} },
    '../components/candidate-review-dialog.js': { showCandidateReviewDialog: () => () => {} },
    '../components/ion-report-dialog.js': { showIonReportDialog: () => () => {} },
    '../components/cube-tuner-dialog.js': { showCubeTunerDialog: () => () => {} },
    '../components/spectral-tools-dialog.js': { showSpectralToolsDialog: () => () => {} },
    '../components/subspectra-dialog.js': { showSubspectraDialog: () => () => {} },
    '../components/spectrum-chart.js': { SpectrumChart: Chart },
    '../components/calibration-dialog.js': { showCalibrationDialog: () => {} },
    '../async-state.js': { RequestScope },
  };
  const view = new vm.SourceTextModule(
    await readFile(new URL(`../../tof_sims_studio/web/js/views/${kind}.js`, import.meta.url), 'utf8'), { context },
  );
  await view.link((specifier) => {
    const exports = mocks[specifier];
    assert.ok(exports, specifier);
    return new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
    }, { context });
  });
  await view.evaluate();
  const container = new Element();
  view.namespace.mount(container);
  return {
    store, requests, view: view.namespace, container,
    get chart() { return charts.at(-1); },
    el: (selector) => container.querySelector(selector),
    rows: () => container.querySelector('.peaks-table-wrap').querySelector('tbody').children,
  };
}

test('deselecting the final peak clears both primary and multi-selection', async () => {
  const f = await fixture('peaks');
  await f.rows()[0].fire('click');
  assert.equal(f.store.selectedPeaks.length, 1);
  await f.rows()[0].fire('click');
  assert.equal(f.store.selectedPeaks.length, 0);
  assert.equal(f.store.selectedPeak, null);
  f.view.unmount();
});

test('removing the primary peak selects a remaining member instead of the removed peak', async () => {
  const f = await fixture('peaks');
  await f.rows()[0].fire('click');
  await f.rows()[1].fire('click');
  await f.rows()[1].fire('click');
  assert.deepEqual(Array.from(f.store.selectedPeaks, (p) => p.peak_id), ['a']);
  assert.equal(f.store.selectedPeak.peak_id, 'a');
  f.view.unmount();
});

test('external LLM matching cannot resurrect an earlier selection on the next table click', async () => {
  const f = await fixture('peaks');
  await f.rows()[0].fire('click');
  const matched = f.store.annotation.peaks[1];
  f.store.set({ selectedPeak: matched, selectedPeaks: [matched] });
  assert.equal(f.rows()[1].className, 'sel');
  await f.rows()[1].fire('click');
  assert.equal(f.store.selectedPeaks.length, 0);
  assert.equal(f.store.selectedPeak, null);
  f.view.unmount();
});

test('selection-only store updates repaint peak rows and a new dataset clears the count', async () => {
  const f = await fixture('peaks');
  f.store.set({ selectedPeaks: [f.store.annotation.peaks[1]] });
  assert.equal(f.rows()[1].className, 'sel');
  assert.match(f.el('.sel-count').textContent, /1/);
  f.store.set({ dataset: { ...dataset, name: 'new.raw' } });
  assert.equal(f.el('.sel-count').textContent, '');
  f.view.unmount();
});

test('double-click navigation retains the clicked peak after the two click toggles', async () => {
  const f = await fixture('peaks');
  const row = f.rows()[1];
  await row.fire('click');
  assert.equal(f.rows()[1], row, 'Selection must retain the native double-click target');
  await row.fire('click');
  await row.fire('dblclick');
  assert.equal(f.store.view, 'spectrum');
  assert.equal(f.store.selectedPeak?.peak_id, 'b');
  assert.deepEqual(Array.from(f.store.selectedPeaks, (p) => p.peak_id), ['b']);
  f.view.unmount();
});

test('spectrum mount and language remount apply an already selected peak and its integration bounds', async () => {
  const selected = peak('b', 20);
  const f = await fixture('spectrum', { selectedPeak: selected, selectedPeaks: [selected] });
  assert.equal(f.chart.overlays.selPeak?.mass, 20);
  assert.deepEqual(Array.from(f.chart.overlays.windowBand || []), [19.9, 20.1]);
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.chart.overlays.selPeak?.mass, 20);
  assert.deepEqual(Array.from(f.chart.overlays.windowBand || []), [19.9, 20.1]);
  f.store.set({ selectedPeak: null, selectedPeaks: [] });
  assert.equal(f.chart.overlays.selPeak, null);
  assert.equal(f.chart.overlays.windowBand, null);
  f.view.unmount();
});

test('live go-to commands are consumed once and never replayed by a later mount', async () => {
  const f = await fixture('spectrum');
  f.store.set({ gotoMass: 69 });
  assert.equal(f.requests.length, 1);
  assert.equal(f.store.gotoMass, null);
  f.view.unmount();
  f.view.mount(f.container);
  assert.equal(f.requests.length, 1);
  f.view.unmount();
});

test('empty non-RAW peak table explains the RAW-only capability instead of requesting calibration', async () => {
  const f = await fixture('peaks', { dataset: { ...dataset, name: 'sample.imzML', raw_analysis_supported: false }, annotation: null });
  assert.match(f.el('.peaks-table-wrap').textContent, /notice.raw.only/);
  assert.doesNotMatch(f.el('.peaks-table-wrap').textContent, /peaks.empty/);
  f.view.unmount();
});
