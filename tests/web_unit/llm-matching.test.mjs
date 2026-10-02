import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import * as lifetime from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

async function fixture({ peaks = [], species, dataset = {}, jobs = [], description } = {}) {
  const root = new Element();
  const listeners = new Map();
  const store = {
    dataset: { name: 'sample.raw', source_path: 'sample.raw', raw_analysis_supported: true,
      analysis_supported: true, is_depth_profile: true, n_cycles: 3,
      instrument: 'PHI', polarity: 'positive', mass_range_amu: [0, 100], ...dataset },
    datasetRevision: 1, selectedPeak: null, selectedPeaks: [], llmWindows: [], gotoMass: null,
    view: 'peaks', annotation: { peaks }, spectrum: { mass: [0, 12, 100], intensity: [1, 2, 3] },
    on(topic, fn) { if (!listeners.has(topic)) listeners.set(topic, new Set()); listeners.get(topic).add(fn); return () => listeners.get(topic).delete(fn); },
    set(patch) { Object.assign(this, patch); for (const key of Object.keys(patch)) for (const fn of listeners.get(key) || []) fn(this[key]); },
  };
  const originals = { annotation: store.annotation, spectrum: store.spectrum, data: JSON.stringify([store.annotation, store.spectrum]) };
  const result = { provenance: 'llm-advised', species: species || [{ ion: 'C+', verified_mz: 12, llm_mz: 12 }] };
  const descriptions = [];
  const api = {
    llmSuggest: async (value) => { descriptions.push(value); return { job_id: 'suggest' }; },
    watchJob: async () => jobs.shift() || ({ status: 'succeeded', result }),
    cancelJob: async () => {},
  };
  const context = vm.createContext({
    document: {
      getElementById: () => root,
      createElement(tag) {
        const element = new Element(tag);
        Object.defineProperty(element, 'isConnected', { get: () => root.children.includes(element) });
        return element;
      },
    },
    MutationObserver: class { observe() {} disconnect() {} },
  });
  const mocks = { '../async-state.js': lifetime, '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key } };
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/llm-dialog.js', import.meta.url), 'utf8'), { context });
  await module.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () {
      for (const [key, value] of Object.entries(values)) this.setExport(key, value);
    }, { context });
  });
  await module.evaluate();
  module.namespace.showLlmDialog();
  const overlay = root.children[0];
  if (description !== undefined) overlay.querySelector('.llm-desc').value = description;
  await overlay.querySelector('.llm-go').fire('click');
  return { root, store, originals, overlay, descriptions, el: (selector) => overlay.querySelector(selector) };
}

test('LLM matching prefers a weak nearby peak over a strong distant peak', async () => {
  const near = { mass: 12.001, intensity: 2 };
  const f = await fixture({ peaks: [{ mass: 12.2, intensity: 1000 }, near] });
  await f.el('.llm-match').fire('click');
  assert.equal(f.store.selectedPeak, near);
  assert.deepEqual(Array.from(f.store.selectedPeaks), [near]);
});

test('equidistant matches prefer intensity, then keep annotation order for a full tie', async () => {
  const weaker = { mass: 11.75, intensity: 2 };
  const stronger = { mass: 12.25, intensity: 100 };
  const first = await fixture({ peaks: [weaker, stronger] });
  await first.el('.llm-match').fire('click');
  assert.equal(first.store.selectedPeak, stronger);
  const tied = { mass: 11.75, intensity: 100 };
  const second = await fixture({ peaks: [tied, stronger] });
  await second.el('.llm-match').fire('click');
  assert.equal(second.store.selectedPeak, tied);
});

test('unmatched verified mass opens spectrum navigation without inventing a peak', async () => {
  const f = await fixture({ peaks: [{ mass: 20, intensity: 100 }] });
  await f.el('.llm-match').fire('click');
  assert.equal(f.store.view, 'spectrum');
  assert.equal(f.store.gotoMass, 12);
  assert.equal(f.store.selectedPeak, null);
  assert.equal(f.store.selectedPeaks.length, 0);
});

test('an exact verified match remains advisory and does not change mass data or annotations', async () => {
  const exact = { mass: 12, intensity: 1, ion_label: 'engine label', provenance: 'deterministic' };
  const f = await fixture({ peaks: [exact, { mass: 13, intensity: 1000 }], species: [
    { ion: 'C+', verified_mz: 12, llm_mz: 13, correction: 'mass-recomputed-from-formula' },
  ] });
  assert.match(f.el('.llm-result').textContent, /llm.advisory/);
  await f.el('.llm-match').fire('click');
  assert.equal(f.store.selectedPeak, exact);
  assert.equal(f.store.annotation, f.originals.annotation);
  assert.equal(f.store.spectrum, f.originals.spectrum);
  assert.equal(JSON.stringify([f.store.annotation, f.store.spectrum]), f.originals.data);
});

test('unverified model mass cannot silently match a deterministic peak', async () => {
  const f = await fixture({ peaks: [{ mass: 12, intensity: 100 }], species: [
    { ion: 'unparsed', llm_mz: 12, verified_mz: null, correction: 'formula-unparseable-mass-unverified' },
  ] });
  assert.ok(Object.hasOwn(f.el('.llm-match').attrs, 'disabled'));
  await f.el('.llm-match').fire('click');
  assert.equal(f.store.selectedPeak, null);
  assert.equal(f.root.children.length, 1);
  await f.overlay.fire('click');
});

for (const [name, dataset, reason] of [
  ['surface spectrum', { is_depth_profile: false, n_cycles: 1 }, 'profiles.need.depth'],
  ['non-RAW dataset', { name: 'sample.imzML', source_path: 'sample.imzML', raw_analysis_supported: false }, 'notice.raw.only'],
]) {
  test(`depth action explains why it is unavailable for ${name} and keeps suggestions open`, async () => {
    const f = await fixture({ dataset });
    const button = f.el('.llm-apply-depth');
    assert.ok(Object.hasOwn(button.attrs, 'disabled'));
    assert.match(f.el('.llm-result').textContent, new RegExp(reason.replaceAll('.', '\\.')));
    await button.fire('click');
    assert.equal(f.root.children.length, 1);
    assert.equal(f.store.llmWindows.length, 0);
    assert.equal(f.store.view, 'peaks');
    await f.overlay.fire('click');
  });
}

test('supported depth action uses verified masses and mounts the destination before dispatch', async () => {
  const f = await fixture({ species: [
    { ion: 'C+', verified_mz: 12, llm_mz: 13 }, { ion: 'unparsed', verified_mz: null, llm_mz: 30 },
  ] });
  const dispatchedViews = [];
  f.store.on('llmWindows', () => dispatchedViews.push(f.store.view));
  await f.el('.llm-apply-depth').fire('click');
  assert.deepEqual(dispatchedViews, ['profiles']);
  assert.deepEqual(JSON.parse(JSON.stringify(f.store.llmWindows)), [{ label: 'C+', lo: 11.9, hi: 12.1 }]);
  assert.equal(JSON.stringify([f.store.annotation, f.store.spectrum]), f.originals.data);
});

for (const [error, expected] of [
  ['No species suggestions were returned. Please retry.', 'llm.no.species'],
  ['No candidate reviews were returned. Please retry.', 'llm.no.reviews'],
  ['Local model connection failed', 'Local model connection failed'],
]) {
  test(`failed LLM output displays ${expected} and preserves the form for a successful retry`, async () => {
    const description = 'Silicon substrate with carbon film';
    const f = await fixture({ description, jobs: [{ status: 'failed', error }] });
    assert.equal(f.el('.llm-result').textContent, expected);
    assert.equal(f.el('.llm-desc').value, description);
    assert.equal(f.el('.llm-go').disabled, false);
    assert.equal(f.el('.llm-spin').hidden, true);
    assert.equal(f.el('.llm-match'), null);
    await f.el('.llm-go').fire('click');
    assert.deepEqual(f.descriptions, [description, description]);
    assert.match(f.el('.llm-result').textContent, /llm.advisory/);
    assert.ok(f.el('.llm-match'));
    assert.equal(f.el('.llm-go').disabled, false);
    assert.equal(f.el('.llm-spin').hidden, true);
    assert.equal(JSON.stringify([f.store.annotation, f.store.spectrum]), f.originals.data);
    await f.overlay.fire('click');
  });
}

test('an empty legacy success payload shows a retry message instead of an empty result', async () => {
  const f = await fixture({ jobs: [{ status: 'succeeded', result: { species: [] } }] });
  assert.equal(f.el('.llm-result').textContent, 'llm.no.species');
  assert.equal(f.el('.llm-go').disabled, false);
  assert.equal(f.el('.llm-match'), null);
  await f.el('.llm-go').fire('click');
  assert.match(f.el('.llm-result').textContent, /llm.advisory/);
  await f.overlay.fire('click');
});
