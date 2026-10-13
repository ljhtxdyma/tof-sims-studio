import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';

const clone = (value) => JSON.parse(JSON.stringify(value));
const peak = (id, mass, label, formula, status, provenance = 'auto') => Object.freeze({
  peak_id: id, mass, ion_label: label, formula, status, provenance,
  intensity: 100 - id, confidence: status === 'assigned' ? 'A' : 'C',
  lo_mass: mass - 0.005, hi_mass: mass + 0.005, candidates: [],
});
const samplePeaks = () => Object.freeze([
  peak(1, 26.9815385, 'Al+', 'Al', 'assigned'),
  peak(2, 27.010895, 'CH3+', 'CH3', 'ambiguous'),
  peak(3, 77.039125, 'C6H5+', 'C6H5', 'unassigned'),
  peak(4, 28.976, 'SiH+', 'SiH', 'flagged', 'manual'),
  peak(5, 50.01, '', '', undefined),
]);

async function dispatch(target, type, properties = {}) {
  const event = { target, key: '', defaultPrevented: false, stopped: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...properties };
  const pending = [];
  for (let node = target; node && !event.stopped; node = node.parent) {
    for (const callback of node.listeners.get(type) || []) pending.push(callback(event));
  }
  await Promise.all(pending);
  return event;
}

async function fixture({ peaks = samplePeaks(), selected = [], undo } = {}) {
  const document = { activeElement: null, createElement: (tag) => new Element(tag),
    createTextNode: (text) => { const node = new Element('text'); node.textContent = text; return node; } };
  Element.prototype.focus = function () { document.activeElement = this; };
  Element.prototype.matches = function (selector) {
    const tag = selector.match(/^[\w-]+/)?.[0];
    if (tag && tag !== this.tag) return false;
    if ([...selector.replace(/\[[^\]]*\]/g, '').matchAll(/\.([\w-]+)/g)]
      .some(([, cls]) => !this.className.split(/\s+/).includes(cls))) return false;
    return [...selector.matchAll(/\[([\w-]+)="([^"]*)"\]/g)].every(([, key, value]) =>
      (key.startsWith('data-') ? this.dataset[key.slice(5)] : this.attrs[key]) === value);
  };
  Element.prototype.closest = function (selector) { return this.matches(selector) ? this : this.parent?.closest(selector) || null; };
  const context = vm.createContext({ document });
  const storage = new vm.SyntheticModule(['readArray', 'safeRead', 'safeWrite'], function () {
    this.setExport('readArray', () => []); this.setExport('safeRead', () => 'zh'); this.setExport('safeWrite', () => {});
  }, { context });
  const load = async (path, mocks) => {
    const module = new vm.SourceTextModule(await readFile(new URL(`../../tof_sims_studio/web/js/${path}`, import.meta.url), 'utf8'), { context });
    await module.link((specifier) => {
      const value = mocks[specifier]; assert.ok(value, specifier);
      if (value instanceof vm.Module) return value;
      return new vm.SyntheticModule(Object.keys(value), function () {
        for (const [key, exported] of Object.entries(value)) this.setExport(key, exported);
      }, { context });
    });
    await module.evaluate();
    return module;
  };
  const state = await load('store.js', { './storage.js': storage });
  const dictionary = await load('i18n.js', { './storage.js': storage });
  const store = state.namespace.store, i18n = dictionary.namespace;
  store.set({ dataset: { source_path: 'synthetic.raw', generation: 7 }, view: 'peaks',
    annotation: { peaks, generation: 7, edit_state: { generation: 7, revision: 'first', can_undo: !!undo } },
    selectedPeak: selected.at(-1) || null, selectedPeaks: selected });
  const calls = [];
  const view = await load('views/peaks.js', {
    '../store.js': state, '../i18n.js': dictionary,
    '../api.js': { api: { undoPeakEdit: async (body) => { calls.push(body); return undo(store); } } },
    '../components/llm-dialog.js': { showLlmDialog() {} },
    '../components/candidate-review-dialog.js': { showCandidateReviewDialog() {} },
    '../components/ion-report-dialog.js': { showIonReportDialog() {} },
    '../components/cube-tuner-dialog.js': { showCubeTunerDialog() {} },
  });
  const container = new Element(); view.namespace.mount(container);
  const el = (selector) => container.querySelector(selector);
  const rows = () => el('.peaks-table-wrap').querySelector('tbody')?.querySelectorAll('tr') || [];
  return { store, i18n, document, peaks, calls, view: view.namespace, container, el, rows,
    shown: () => rows().filter((row) => !row.hidden),
    ids: () => rows().filter((row) => !row.hidden).map((row) => Number(row.dataset.peakId)),
    search: async (value) => { el('.peak-search').value = value; await dispatch(el('.peak-search'), 'input'); },
    filter: async (value) => { el('.peak-filter-assignment').value = value; await dispatch(el('.peak-filter-assignment'), 'change'); },
    onlySelected: async (checked) => { el('.peak-filter-selected').checked = checked; await dispatch(el('.peak-filter-selected'), 'change'); },
    close: () => view.namespace.unmount(),
  };
}

test('search matches ion, formula and displayed or full-precision mass without changing source values', async () => {
  const f = await fixture(), before = clone(f.peaks);
  await f.search('al'); assert.deepEqual(f.ids(), [1]);
  await f.search('AL 26.98'); assert.deepEqual(f.ids(), [1]);
  await f.search('C6H5'); assert.deepEqual(f.ids(), [3]);
  await f.search('26.9815'); assert.deepEqual(f.ids(), [1]);
  await f.search('9815385'); assert.deepEqual(f.ids(), [1]);
  await f.search('   '); assert.equal(f.shown().length, 5);
  assert.deepEqual(clone(f.store.annotation.peaks), before);
  assert.equal(f.store.annotation.peaks, f.peaks);
  f.close();
});

test('typing keeps the focused search control and caret while counts include hidden selections', async () => {
  const peaks = samplePeaks(), f = await fixture({ peaks, selected: [peaks[0], peaks[2]] });
  const input = f.el('.peak-search'); input.focus(); input.selectionStart = 2; input.selectionEnd = 2;
  await f.search('Al');
  assert.equal(f.el('.peak-search'), input);
  assert.equal(f.document.activeElement, input);
  assert.equal(input.selectionStart, 2); assert.equal(input.selectionEnd, 2);
  assert.match(f.el('.peaks-count').textContent, /1 \/ 5/);
  assert.match(f.el('.sel-count').textContent, /2/);
  assert.deepEqual(Array.from(f.store.selectedPeaks), [peaks[0], peaks[2]]);
  assert.equal(f.store.selectedPeak, peaks[2]);
  f.close();
});

test('assignment filters keep ambiguous, unassigned and flagged states distinct', async () => {
  const f = await fixture();
  for (const [status, ids] of [['assigned', [1]], ['ambiguous', [2]], ['unassigned', [3, 5]], ['flagged', [4]]]) {
    await f.filter(status); assert.deepEqual(f.ids(), ids);
  }
  await f.search('Al'); assert.equal(f.shown().length, 0);
  assert.equal(f.el('.peak-filter-empty').hidden, false);
  assert.match(f.el('.peaks-count').textContent, /0 \/ 5/);
  f.close();
});

test('no-match feedback and clear filters restore the list without clearing hidden selections', async () => {
  const peaks = samplePeaks(), f = await fixture({ peaks, selected: [peaks[2]] });
  await f.filter('assigned'); await f.onlySelected(true); await f.search('<unknown>');
  assert.equal(f.el('.peak-filter-empty').hidden, false);
  assert.match(f.el('.peak-filter-empty').textContent, /已选峰仍保留/);
  await dispatch(f.el('.peak-filter-clear'), 'click');
  assert.equal(f.shown().length, 5);
  assert.equal(f.el('.peak-search').value, '');
  assert.equal(f.el('.peak-filter-assignment').value, 'all');
  assert.equal(f.el('.peak-filter-selected').checked, false);
  assert.equal(f.document.activeElement, f.el('.peak-search'));
  assert.equal(f.el('.peak-filter-clear').disabled, true);
  assert.deepEqual(Array.from(f.store.selectedPeaks), [peaks[2]]);
  f.close();
});

test('Escape clears just the search and leaves the assignment filter and selection intact', async () => {
  const f = await fixture();
  await f.filter('flagged'); await f.search('Al');
  const input = f.el('.peak-search'); input.focus();
  const event = await dispatch(input, 'keydown', { key: 'Escape' });
  assert.equal(event.defaultPrevented, true); assert.equal(input.value, '');
  assert.equal(f.document.activeElement, input);
  assert.equal(f.el('.peak-filter-assignment').value, 'flagged');
  assert.deepEqual(f.ids(), [4]);
  f.close();
});

test('selected-only follows external selections and retains row targets when a checkbox deselects', async () => {
  const peaks = samplePeaks(), f = await fixture({ peaks, selected: [peaks[0], peaks[2]] });
  await f.onlySelected(true); assert.deepEqual(f.ids(), [1, 3]);
  const row = f.rows()[0], checkbox = row.querySelector('.peak-select');
  await dispatch(checkbox, 'change');
  assert.equal(f.rows()[0], row); assert.equal(row.hidden, true);
  assert.deepEqual(f.ids(), [3]); assert.deepEqual(Array.from(f.store.selectedPeaks), [peaks[2]]);
  f.store.set({ selectedPeaks: [peaks[1], peaks[2]], selectedPeak: peaks[1] });
  assert.deepEqual(f.ids(), [2, 3]);
  assert.match(f.el('.peaks-count').textContent, /2 \/ 5/);
  f.close();
});

test('sorting a filtered table preserves all selections and the scientific list order', async () => {
  const peaks = samplePeaks(), f = await fixture({ peaks, selected: [peaks[0], peaks[2]] });
  await f.search('C');
  assert.deepEqual(f.ids(), [2, 3]);
  await dispatch(f.el('button[data-sort="mass"]'), 'click');
  assert.deepEqual(f.ids(), [3, 2]);
  assert.deepEqual(Array.from(f.store.selectedPeaks), [peaks[0], peaks[2]]);
  assert.deepEqual(Array.from(f.store.annotation.peaks), Array.from(peaks));
  assert.equal(f.document.activeElement, f.el('button[data-sort="mass"]'));
  f.close();
});

test('selected-only row inspection and double-click keep selection and navigate to the spectrum', async () => {
  const peaks = samplePeaks(), f = await fixture({ peaks, selected: [peaks[0], peaks[2]] });
  await f.onlySelected(true);
  const row = f.shown()[0];
  await dispatch(row, 'click');
  assert.equal(row.hidden, false); assert.equal(f.store.selectedPeak, peaks[0]);
  assert.deepEqual(Array.from(f.store.selectedPeaks), [peaks[0], peaks[2]]);
  await dispatch(row, 'click'); await dispatch(row, 'dblclick');
  assert.equal(f.store.view, 'spectrum'); assert.equal(row.hidden, false);
  assert.deepEqual(Array.from(f.store.selectedPeaks), [peaks[0], peaks[2]]);
  f.close();
});

test('an authoritative edit revision refreshes hidden selected objects without resetting filters', async () => {
  const peaks = samplePeaks();
  const f = await fixture({ peaks, selected: [peaks[0], peaks[2]], undo: (store) => ({ ...store.annotation,
    peaks: peaks.map((entry) => ({ ...entry, provenance: 'manual' })),
    edit_state: { generation: 7, revision: 'undone', can_undo: false, can_redo: true } }) });
  await f.search('Al'); await f.onlySelected(true);
  await dispatch(f.el('.peak-undo'), 'click');
  assert.deepEqual(f.ids(), [1]); assert.equal(f.el('.peak-search').value, 'Al');
  assert.equal(f.store.selectedPeaks.length, 2);
  assert.equal(f.store.selectedPeaks[1].peak_id, 3);
  assert.equal(f.store.selectedPeaks[1].provenance, 'manual');
  assert.notEqual(f.store.selectedPeaks[1], peaks[2]);
  assert.equal(f.store.selectedPeak, f.store.selectedPeaks[1]);
  assert.deepEqual(clone(f.calls), [{ generation: 7, revision: 'first' }]);
  f.close();
});

test('language changes translate states, source and controls while preserving search focus', async () => {
  const f = await fixture(); await f.search('Al');
  const input = f.el('.peak-search'); input.focus();
  assert.equal(f.shown()[0].children[7].textContent, '已指认');
  assert.equal(f.shown()[0].children[8].textContent, '自动分析');
  assert.equal(f.shown()[0].children[7].title, 'assigned');
  f.i18n.setLang('en'); f.store.emit('langchange');
  assert.equal(f.shown()[0].children[7].textContent, 'Assigned');
  assert.equal(f.shown()[0].children[8].textContent, 'Automatic');
  assert.equal(f.el('.peak-search-text').textContent, 'Search peaks');
  assert.equal(f.document.activeElement, input); assert.equal(f.el('.peak-search'), input);
  assert.equal(input.value, 'Al');
  assert.match(f.el('.peaks-count').textContent, /Shown 1 \/ 5/);
  f.close();
});

test('filters persist through view remount but reset for a new dataset', async () => {
  const f = await fixture(); await f.search('Al');
  f.view.unmount(); f.view.mount(f.container);
  assert.equal(f.el('.peak-search').value, 'Al'); assert.deepEqual(f.ids(), [1]);
  f.store.set({ dataset: { source_path: 'another.raw', generation: 8 }, annotation: { peaks: f.peaks } });
  assert.equal(f.el('.peak-search').value, ''); assert.equal(f.shown().length, 5);
  assert.equal(f.el('.peak-filter-clear').disabled, true);
  assert.equal(f.store.selectedPeaks.length, 0);
  f.close();
});

test('unknown future status and source values remain visible as literal text', async () => {
  const peaks = [peak(9, 20, '<Al>', 'Al', '<status>', '<source>')];
  const f = await fixture({ peaks });
  assert.equal(f.shown()[0].children[7].textContent, '<status>');
  assert.equal(f.shown()[0].children[8].textContent, '<source>');
  assert.equal(f.shown()[0].children[7].innerHTML, '');
  await f.search('<Al>'); assert.deepEqual(f.ids(), [9]);
  f.close();
});
