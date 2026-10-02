import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import * as lifetime from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const clone = (value) => JSON.parse(JSON.stringify(value));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const currentContext = (extra = {}) => ({ generation: 9, has_spectrum: true, compound_supported: true,
  compound_reason: null, polarity: 'Positive', source: 'sample.raw', limits: { max_formula_length: 160, max_top_n: 20, max_atoms: 512 }, ...extra });
const formulaResult = (extra = {}) => ({ formula: 'C2H4', exact_mass: 28.031300128, mass_unit: 'u',
  mass_convention: 'neutral_monoisotopic', composition: { C: 2, H: 4 },
  markers: [{ mass: 28.031300128, relative_intensity: 1, label: 'C2H4' }, { mass: 29.03465, relative_intensity: 0.0216, label: 'M+1' }],
  warnings: [{ code: 'isotope_truncated', message: 'Truncated pattern' }], isotope_limits: { max_delta_da: 2.2, max_satellites: 8 },
  provenance: { advisory: true, source_data_modified: false }, operation_record: { operation_key: 'spectral_formula' }, ...extra });
const matchResult = (extra = {}) => ({ generation: 9, result_id: '9:1', status: 'matched',
  matches: [{ identifier: '50-00-0', comment: 'Reference candidate', score: 0.7, matched_peak_count: 2,
    technique: 'SIMS', path: 'reference/candidate.spc', structure_path: 'reference/candidate.mol', matched_masses: [28.0313, 29.0347] }],
  library: { available: true, spectra_count: 50 }, parameters: { top_n: 10, tolerance_da: null },
  source: { path: 'sample.raw', total_counts: 100, calibrated: false }, warnings: [{ code: 'reference_candidates_only', message: 'Candidates only' }],
  provenance: { source_data_modified: false }, operation_record: { operation_key: 'compound_id' }, ...extra });

async function fixture({ noDataset = false, contexts = [], ignoreAbort = false } = {}) {
  let document;
  class SpectralElement extends Element {
    setAttribute(key, value) { this.attrs[key] = String(value); }
    replaceChildren(...children) { this.children.forEach((child) => { child.parent = null; }); this.children = []; this._text = ''; children.forEach((child) => this.appendChild(child)); }
    remove() { super.remove(); this.parent = null; }
    get isConnected() { return this === root || !!(this.parent?.children.includes(this) && this.parent.isConnected); }
    focus() { document.activeElement = this; }
    querySelectorAll(selector) { return selector.includes(',')
      ? [...new Set(selector.split(',').flatMap((part) => super.querySelectorAll(part.trim())))] : super.querySelectorAll(selector); }
  }
  const root = new SpectralElement();
  const listeners = new Map(), contextCalls = [], calculations = [], creates = [], watchers = [], latest = [], cancelled = [], observers = [], overlays = [], patches = [];
  const selected = { peak_id: 'p', mass: 28.0313, formula: 'C2H4', ion_label: 'C2H4+' };
  const store = { dataset: noDataset ? null : { name: 'sample.raw', generation: 9 }, datasetRevision: 2, view: 'spectrum',
    loadingDataset: false, selectedPeak: noDataset ? null : selected, selectedPeaks: noDataset ? [] : [selected],
    annotation: noDataset ? null : { peaks: [selected] }, spectrum: noDataset ? null : { mass: [1, 28, 30, 100], intensity: [3, 50, 40, 7] },
    on(topic, callback) { if (!listeners.has(topic)) listeners.set(topic, new Set()); listeners.get(topic).add(callback); return () => listeners.get(topic).delete(callback); },
    set(patch) { Object.assign(this, patch); patches.push(patch); for (const key of Object.keys(patch)) for (const cb of listeners.get(key) || []) cb(this[key]); },
  };
  const api = {
    spectralToolsContext(options) { contextCalls.push(options); const response = contexts.shift(); return response?.promise || Promise.resolve(response ?? currentContext(noDataset ? { generation: 0, has_spectrum: false, compound_supported: false, source: '', compound_reason: { code: 'dataset_missing' } } : {})); },
    spectralFormula(body, options) { const gate = deferred(); calculations.push({ body, options, ...gate }); return gate.promise; },
    compoundMatch(body) { const gate = deferred(); creates.push({ body, ...gate }); return gate.promise; },
    watchJob(id, options) { const gate = deferred(); watchers.push({ id, options, ...gate });
      if (!ignoreAbort) options.signal.addEventListener('abort', () => gate.reject(lifetime.abortError()), { once: true });
      return gate.promise; },
    compoundMatchResult(options) { const gate = deferred(); latest.push({ options, ...gate }); return gate.promise; },
    cancelJob: async (id) => { cancelled.push(id); },
  };
  document = { activeElement: null, getElementById: () => root, createElement: (tag) => new SpectralElement(tag) };
  class Observer { constructor(callback) { this.callback = callback; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } }
  const context = vm.createContext({ document, MutationObserver: Observer });
  const mocks = { '../async-state.js': lifetime, '../api.js': { api }, '../store.js': { store },
    '../i18n.js': { t: (key) => key.endsWith('.') ? key : `[${key}]` } };
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/spectral-tools-dialog.js', import.meta.url), 'utf8'), { context });
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () { for (const [key, value] of Object.entries(values)) this.setExport(key, value); }, { context });
  });
  await module.evaluate();
  const show = () => module.namespace.showSpectralToolsDialog({ onOverlay: (value) => overlays.push(value) });
  const close = show(), overlay = root.children[0]; await tick();
  return { root, document, store, contextCalls, calculations, creates, watchers, latest, cancelled, observers, overlays, patches, listeners,
    original: clone([store.spectrum, store.annotation]), show, close, overlay, el: (selector) => overlay.querySelector(selector) };
}
async function calculate(f, result = formulaResult()) {
  if (!f.el('.st-formula').value) f.el('.st-formula').value = 'C2H4';
  const completion = f.el('.st-formula-submit').fire('click');
  const request = f.calculations.at(-1); request.resolve(result); await completion; return request;
}
async function startMatch(f) {
  const completion = f.el('.st-match-submit').fire('click');
  const request = f.creates.at(-1); request.resolve({ job_id: `match-${f.creates.length}` }); await tick();
  return { completion, watcher: f.watchers.at(-1) };
}
async function finishMatch(f, result = matchResult()) {
  const active = await startMatch(f); active.watcher.resolve({ status: 'succeeded', result: { result_id: '9:1' } });
  await tick(); f.latest.at(-1).resolve(result); await active.completion;
}

test('formula works without a dataset while reference matching and overlay stay unavailable', async () => {
  const f = await fixture({ noDataset: true });
  assert.equal(f.el('.st-formula-submit').disabled, false);
  assert.equal(f.el('.st-match-submit').disabled, true);
  assert.match(f.el('.st-match-status').textContent, /spectral.reason.dataset_missing/);
  const request = await calculate(f);
  assert.deepEqual(clone(request.body), { formula: 'C2H4', min_relative_intensity: 0.01 });
  assert.match(f.el('.st-formula-results').textContent, /28.031300/);
  assert.equal(f.el('.st-overlay').disabled, true);
  assert.match(f.el('.st-overlay-note').textContent, /spectral.overlay.no.spectrum/);
  await f.el('.st-overlay').fire('click');
  assert.equal(f.overlays.length, 0);
  assert.deepEqual(clone([f.store.spectrum, f.store.annotation]), f.original);
  f.close();
});

test('formula input, thresholds, neutral convention and explicit overlay preserve measured arrays and annotations', async () => {
  const f = await fixture();
  f.el('.st-formula').value = '  C2H4  ';
  f.el('.st-minimum').value = '0.1';
  const result = formulaResult(); const request = await calculate(f, result);
  assert.deepEqual(clone(request.body), { formula: 'C2H4', min_relative_intensity: 0.1 });
  assert.match(f.el('.st-formula-results').textContent, /spectral.warning.isotope_truncated/);
  assert.match(f.overlay.textContent, /spectral.mass.convention/);
  assert.equal(f.el('.st-overlay').disabled, false);
  assert.equal(f.overlays.length, 0);
  await f.el('.st-overlay').fire('click');
  assert.deepEqual(clone(f.overlays), [{ generation: 9, formula: result.formula, markers: result.markers }]);
  f.overlays[0].markers[0].mass = 999;
  assert.equal(result.markers[0].mass, 28.031300128);
  assert.deepEqual(clone([f.store.spectrum, f.store.annotation]), f.original);
  assert.equal(f.root.children.length, 0);
});

test('out-of-range formula mass shows the theoretical table with an explained disabled overlay', async () => {
  const f = await fixture(); await calculate(f, formulaResult({ exact_mass: 300 }));
  assert.equal(f.el('.st-overlay').disabled, true);
  assert.match(f.el('.st-overlay-note').textContent, /spectral.overlay.outside/);
  assert.match(f.el('.st-formula-results').textContent, /300.000000/);
  await f.el('.st-overlay').fire('click'); assert.equal(f.overlays.length, 0); f.close();
});

for (const mass of [1, 100]) {
  test(`full source range permits a boundary marker at ${mass} omitted by display decimation`, async () => {
    const f = await fixture();
    f.store.spectrum = { mass: [2, 98], intensity: [10, 20], full_range: [1, 100] };
    await calculate(f, formulaResult({ exact_mass: mass, markers: [{ mass, relative_intensity: 1, label: 'M' }] }));
    assert.equal(f.el('.st-overlay').disabled, false);
    await f.el('.st-overlay').fire('click');
    assert.equal(f.overlays.length, 1); assert.equal(f.overlays[0].markers[0].mass, mass);
  });
}

test('invalid full_range metadata falls back to the actual visible mass bounds', async () => {
  const f = await fixture(); f.store.spectrum.full_range = [NaN, 100];
  await calculate(f); assert.equal(f.el('.st-overlay').disabled, false); f.close();
});

for (const value of ['', '-0.1', '0', '0.0001', '1.1', 'NaN']) {
  test(`invalid formula relative threshold ${JSON.stringify(value)} is blocked before transport`, async () => {
    const f = await fixture(); f.el('.st-minimum').value = value;
    await f.el('.st-formula-submit').fire('click'); assert.equal(f.calculations.length, 0);
    assert.match(f.el('.st-formula-status').textContent, /spectral.formula.invalid/); f.close();
  });
}

test('formula HTTP failure is localized, editable and retryable without changing its input', async () => {
  const f = await fixture(); const completion = f.el('.st-formula-submit').fire('click');
  f.calculations[0].reject(Object.assign(new Error('English explanation'), { code: 'formula_invalid' })); await completion;
  assert.match(f.el('.st-formula-status').textContent, /spectral.error.formula_invalid/);
  assert.equal(f.el('.st-formula').value, 'C2H4'); assert.equal(f.el('.st-formula').disabled, false);
  await calculate(f); assert.equal(f.el('.st-formula-results').hidden, false); f.close();
});

for (const result of [formulaResult({ exact_mass: NaN }), formulaResult({ mass_convention: 'charged' }),
  formulaResult({ markers: [] }), formulaResult({ markers: [{ mass: 2, relative_intensity: -1 }] }),
  formulaResult({ markers: Array.from({ length: 10 }, () => ({ mass: 2, relative_intensity: 1 })) })]) {
  test(`invalid formula result (${result.mass_convention}, ${result.exact_mass}, ${result.markers.length}) cannot overlay`, async () => {
    const f = await fixture(); await calculate(f, result);
    assert.equal(f.el('.st-formula-results').hidden, true);
    assert.match(f.el('.st-formula-status').textContent, /spectral.invalid.result/);
    assert.equal(f.overlays.length, 0); f.close();
  });
}

test('formula cancellation aborts transport and ignores a late response after a successful retry', async () => {
  const f = await fixture(); const old = f.el('.st-formula-submit').fire('click');
  await f.el('.st-formula-cancel').fire('click'); assert.equal(f.calculations[0].options.signal.aborted, true);
  await calculate(f); const before = f.el('.st-formula-results').textContent;
  f.calculations[0].resolve(formulaResult({ formula: 'late' })); await old;
  assert.equal(f.el('.st-formula-results').textContent, before); f.close();
});

test('editing formula inputs invalidates the old overlay button immediately', async () => {
  const f = await fixture(); await calculate(f); const old = f.el('.st-overlay');
  f.el('.st-formula').value = 'C'; await f.el('.st-formula').fire('input'); await old.fire('click');
  assert.equal(f.el('.st-formula-results').hidden, true); assert.equal(f.overlays.length, 0); f.close();
});

test('reference job sends bounded parameters and exact generation, progress and read-only candidate evidence', async () => {
  const f = await fixture(); f.el('.st-top-n').value = '3'; f.el('.st-tolerance').value = '0.02';
  const active = await startMatch(f);
  assert.deepEqual(clone(f.creates[0].body), { generation: 9, top_n: 3, tolerance_da: 0.02 });
  active.watcher.options.onProgress({ progress: 0.45 }); assert.match(f.el('.st-match-status').textContent, /45%/);
  assert.equal(f.el('.st-progress').value, 0.45); assert.equal(f.el('.st-match-submit').disabled, true);
  active.watcher.resolve({ status: 'succeeded', result: { result_id: '9:1' } }); await tick();
  f.latest[0].resolve(matchResult()); await active.completion;
  for (const text of ['50-00-0', '0.7000', 'SIMS', 'reference/candidate.spc', 'reference/candidate.mol', 'spectral.compound.candidate']) {
    assert.ok(f.el('.st-compound-results').textContent.includes(text), text);
  }
  assert.deepEqual(clone([f.store.spectrum, f.store.annotation]), f.original);
  assert.equal(f.el('.st-progress').hidden, true);
  await f.el('.st-locate').fire('click');
  assert.deepEqual(clone(f.patches), [{ view: 'spectrum' }, { gotoMass: 28.0313 }]);
  assert.deepEqual(clone([f.store.spectrum, f.store.annotation]), f.original);
});

test('candidate and formula server text is rendered safely as text nodes', async () => {
  const f = await fixture(); await calculate(f, formulaResult({ formula: '<img src=x>', markers: [{ mass: 28, relative_intensity: 1, label: '<script>bad()</script>' }] }));
  const result = matchResult(); result.matches[0].identifier = '<img src=x>'; result.matches[0].comment = '<script>bad()</script>';
  await finishMatch(f, result);
  assert.match(f.el('.st-compound-results').textContent, /<script>bad\(\)<\/script>/);
  assert.match(f.el('.st-formula-results').textContent, /<img src=x>/);
  assert.equal(f.overlay.querySelector('img'), null); assert.equal(f.overlay.querySelector('script'), null); f.close();
});

for (const status of ['no_matches', 'library_unavailable']) {
  test(`${status} has a separate actionable result and retains provenance`, async () => {
    const f = await fixture(); await finishMatch(f, matchResult({ status, matches: [] }));
    assert.match(f.el('.st-match-status').textContent, new RegExp(`spectral.compound.${status}`));
    assert.equal(f.el('.st-compound-results').querySelectorAll('.st-candidate').length, 0);
    assert.match(f.el('.st-compound-results').textContent, /source_data_modified/);
    assert.equal(f.el('.st-match-submit').disabled, false); f.close();
  });
}

for (const [count, tolerance] of [['0', ''], ['21', ''], ['1.5', ''], ['10', '0'], ['10', '0.0009'], ['10', '1.1'], ['10', 'bad']]) {
  test(`invalid match parameters ${count}/${tolerance} do not start a job`, async () => {
    const f = await fixture(); f.el('.st-top-n').value = count; f.el('.st-tolerance').value = tolerance;
    await f.el('.st-match-submit').fire('click'); assert.equal(f.creates.length, 0);
    assert.match(f.el('.st-match-status').textContent, /spectral.compound.invalid/); f.close();
  });
}

test('context fetch failure can retry while independent formula calculation remains usable', async () => {
  const gate = deferred(); const f = await fixture({ contexts: [gate] });
  gate.reject(new Error('context unavailable')); await tick();
  assert.match(f.el('.st-context-status').textContent, /context unavailable/);
  assert.equal(f.el('.st-match-submit').disabled, true);
  await calculate(f); assert.equal(f.el('.st-formula-results').hidden, false);
  await f.el('.st-refresh-context').fire('click'); assert.equal(f.el('.st-match-submit').disabled, false);
  assert.equal(f.el('.st-overlay').disabled, false); f.close();
});

test('a context from a different generation is rejected without disabling independent formulas', async () => {
  const f = await fixture({ contexts: [currentContext({ generation: 10 })] });
  assert.match(f.el('.st-context-status').textContent, /spectral.stale/);
  assert.equal(f.el('.st-match-submit').disabled, true); await calculate(f);
  assert.equal(f.el('.st-overlay').disabled, true); f.close();
});

test('cancel during compound submission cancels its late job id without overwriting a retry', async () => {
  const f = await fixture(); const old = f.el('.st-match-submit').fire('click');
  await f.el('.st-match-cancel').fire('click');
  assert.equal(f.el('.st-match-submit').disabled, false);
  await finishMatch(f); const before = f.el('.st-compound-results').textContent;
  f.creates[0].resolve({ job_id: 'late' }); await old;
  assert.deepEqual(f.cancelled, ['late']); assert.equal(f.el('.st-compound-results').textContent, before); f.close();
});

test('cancel during compound watching aborts the watcher and cancels the server job', async () => {
  const f = await fixture(); const active = await startMatch(f);
  await f.el('.st-match-cancel').fire('click'); await active.completion;
  assert.equal(active.watcher.options.signal.aborted, true);
  assert.deepEqual(f.cancelled, ['match-1']); assert.equal(f.latest.length, 0); f.close();
});

test('compound transport failures show feedback, retire the running job and support a retry', async () => {
  const f = await fixture(); const active = await startMatch(f);
  active.watcher.reject(new Error('Progress transport failed')); await active.completion;
  assert.match(f.el('.st-match-status').textContent, /Progress transport failed/);
  assert.deepEqual(f.cancelled, ['match-1']); assert.equal(f.el('.st-match-submit').disabled, false);
  await finishMatch(f); assert.equal(f.el('.st-compound-results').hidden, false); f.close();
});

for (const job of [{ status: 'cancelled' }, { status: 'succeeded', result: { stale: true } }, { status: 'failed', error: 'Library read error' }]) {
  test(`${JSON.stringify(job)} restores compound controls and permits retry`, async () => {
    const f = await fixture(); const active = await startMatch(f);
    active.watcher.resolve(job); await active.completion;
    assert.equal(f.el('.st-compound-results').hidden, true); assert.equal(f.el('.st-match-submit').disabled, false);
    assert.equal(f.latest.length, 0); assert.notEqual(f.el('.st-match-status').textContent, '');
    await finishMatch(f); assert.equal(f.el('.st-compound-results').hidden, false); f.close();
  });
}

test('context response after unmount cannot revive controls or overwrite status', async () => {
  const gate = deferred(); const f = await fixture({ contexts: [gate] });
  const text = f.el('.st-context-status').textContent; f.close(); gate.resolve(currentContext()); await tick();
  assert.equal(f.contextCalls[0].signal.aborted, true); assert.equal(f.el('.st-context-status').textContent, text);
  assert.equal(f.root.children.length, 0);
});

for (const result of [matchResult({ generation: 10 }), matchResult({ result_id: '9:2' }), matchResult({ result_id: null })]) {
  test(`latest result must match generation and job result id (${result.generation}, ${result.result_id})`, async () => {
    const f = await fixture(); await finishMatch(f, result);
    assert.equal(f.el('.st-compound-results').hidden, true);
    assert.match(f.el('.st-match-status').textContent, /spectral.stale/); f.close();
  });
}

test('editing matching parameters invalidates a retained locate button', async () => {
  const f = await fixture(); await finishMatch(f); const old = f.el('.st-locate');
  f.el('.st-top-n').value = '2'; await f.el('.st-top-n').fire('input'); await old.fire('click');
  assert.equal(f.el('.st-compound-results').hidden, true); assert.deepEqual(f.patches, []); f.close();
});

for (const [name, invalidate] of [
  ['dataset', (f) => f.store.set({ dataset: { name: 'next.raw', generation: 10 } })],
  ['open intent', (f) => f.store.set({ datasetRevision: 3 })],
  ['annotation', (f) => f.store.set({ annotation: {} })],
  ['primary selection', (f) => f.store.set({ selectedPeak: null })],
  ['selection', (f) => f.store.set({ selectedPeaks: [] })],
  ['loading', (f) => f.store.set({ loadingDataset: true })],
  ['view', (f) => f.store.set({ view: 'peaks' })],
  ['language', (f) => f.store.set({ langchange: 'en' })],
  ['close', (f) => f.close()],
  ['modal replacement', (f) => { f.root.replaceChildren(); f.observers[0].callback(); }],
]) {
  test(`${name} retires formula and compound results even when transports ignore cancellation`, async () => {
    const f = await fixture({ ignoreAbort: true });
    const calculation = f.el('.st-formula-submit').fire('click'); const active = await startMatch(f);
    invalidate(f);
    f.calculations[0].resolve(formulaResult()); active.watcher.resolve({ status: 'succeeded', result: { result_id: '9:1' } });
    await Promise.all([calculation, active.completion]);
    assert.equal(f.root.children.length, 0); assert.equal(f.el('.st-formula-results').children.length, 0);
    assert.equal(f.el('.st-compound-results').children.length, 0); assert.equal(f.latest.length, 0);
    assert.equal(f.calculations[0].options.signal.aborted, true); assert.deepEqual(f.cancelled, ['match-1']);
    assert.ok(f.observers[0].disconnected); assert.ok([...f.listeners.values()].every((set) => set.size === 0));
  });
}

test('closing during latest-result fetch ignores its late body', async () => {
  const f = await fixture(); const active = await startMatch(f);
  active.watcher.resolve({ status: 'succeeded', result: { result_id: '9:1' } }); await tick();
  f.close(); f.latest[0].resolve(matchResult()); await active.completion;
  assert.equal(f.latest[0].options.signal.aborted, true);
  assert.equal(f.el('.st-compound-results').children.length, 0);
});

test('a detached dialog cannot publish an old overlay or navigation after replacement', async () => {
  const f = await fixture(); await calculate(f); await finishMatch(f);
  const oldOverlay = f.el('.st-overlay'), oldLocate = f.el('.st-locate');
  f.close(); const closeNew = f.show(); await tick();
  await oldOverlay.fire('click'); await oldLocate.fire('click');
  assert.equal(f.overlays.length, 0); assert.deepEqual(f.patches, []); closeNew();
});
