import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';

const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const peak = (id, mass) => ({ peak_id: id, mass, intensity: 100 - id, formula: 'C', ion_label: 'C+',
  lo_mass: mass - 0.02, hi_mass: mass + 0.02, candidates: [['C+', 'A', 0]] });
const editState = (revision = 'first', extras = {}) => ({ generation: 7, revision, can_undo: false, can_redo: false, ...extras });
const fire = async (element, type) => Promise.all((element.listeners.get(type) || [])
  .map((callback) => callback({ target: element, preventDefault() {} })));

async function fixture({ peaks = [peak(1, 12), peak(2, 28)], edit, undo, redo, read } = {}) {
  const modal = new Element();
  const container = new Element();
  const calls = [], messages = [], reviewCalls = [], events = [];
  let reviewClosed = false;
  const context = vm.createContext({
    window: { dispatchEvent: (event) => events.push(event.type) },
    Event: class { constructor(type) { this.type = type; } },
    document: { getElementById: () => modal, activeElement: { focus() {} },
      createElement: (tag) => new Element(tag),
      createTextNode: (text) => { const element = new Element('text'); element.textContent = text; return element; } },
  });
  const state = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/store.js', import.meta.url), 'utf8'), { context });
  await state.link(() => new vm.SyntheticModule(['readArray', 'safeWrite'], function () {
    this.setExport('readArray', () => []); this.setExport('safeWrite', () => {});
  }, { context }));
  await state.evaluate();
  const store = state.namespace.store;
  store.set({ dataset: { source_path: 'synthetic.raw', generation: 7 }, view: 'peaks',
    annotation: { peaks, generation: 7, edit_state: editState() }, selectedPeak: peaks[0] || null,
    selectedPeaks: [...peaks], peakHistory: [...peaks], report: { html: 'old' }, volume: { old: true } });
  store.on('toast', (value) => messages.push(value));
  const defaultEdit = (body) => ({ ...store.annotation, peaks: store.annotation.peaks.map((p) => p.peak_id === body.peak_id
    ? { ...p, ion_label: body.ion_label ?? p.ion_label, formula: body.formula ?? p.formula } : p),
  edit_state: editState('next', { can_undo: true }) });
  const api = {
    editPeak: async (body) => { calls.push({ method: 'edit', body }); return (edit || defaultEdit)(body, store); },
    undoPeakEdit: async (body) => { calls.push({ method: 'undo', body }); return undo(body, store); },
    redoPeakEdit: async (body) => { calls.push({ method: 'redo', body }); return redo(body, store); },
    peaks: async () => { calls.push({ method: 'read' }); return read(); },
  };
  const mocks = {
    '../api.js': { api }, '../store.js': { store }, '../i18n.js': { t: (key) => key },
    '../components/llm-dialog.js': { showLlmDialog() {} },
    '../components/candidate-review-dialog.js': { showCandidateReviewDialog(options) {
      reviewCalls.push(options); return () => { reviewClosed = true; };
    } },
    '../components/ion-report-dialog.js': { showIonReportDialog() {} },
    '../components/cube-tuner-dialog.js': { showCubeTunerDialog() {} },
  };
  const view = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/views/peaks.js', import.meta.url), 'utf8'), { context });
  await view.link((specifier) => {
    const values = mocks[specifier]; assert.ok(values, specifier);
    return new vm.SyntheticModule(Object.keys(values), function () {
      for (const [key, value] of Object.entries(values)) this.setExport(key, value);
    }, { context });
  });
  await view.evaluate();
  view.namespace.mount(container);
  return { store, calls, messages, modal, reviewCalls, events, get reviewClosed() { return reviewClosed; },
    el: (selector) => container.querySelector(selector), field: (name) => modal.querySelector(`.peak-field-${name}`),
    submit: () => fire(modal.querySelector('.peak-edit-form'), 'submit'),
    unmount: () => view.namespace.unmount() };
}

test('manual form sends only changed fields with the captured revision and refreshes selected objects', async () => {
  const f = await fixture();
  const original = f.store.selectedPeak;
  await f.el('.peak-edit').fire('click');
  f.field('label').value = 'Reviewed carbon';
  await f.submit();
  assert.deepEqual(JSON.parse(JSON.stringify(f.calls[0])), { method: 'edit', body: {
    generation: 7, revision: 'first', action: 'update', peak_id: 1, ion_label: 'Reviewed carbon',
  } });
  assert.equal(f.store.selectedPeak.ion_label, 'Reviewed carbon');
  assert.notEqual(f.store.selectedPeak, original);
  assert.equal(f.store.selectedPeaks[0], f.store.selectedPeak);
  assert.equal(f.store.peakHistory[0], f.store.selectedPeak);
  assert.equal(f.store.report, null);
  assert.equal(f.store.volume, null);
  assert.equal(f.modal.children.length, 0);
  assert.equal(f.el('.peak-undo').disabled, false);
  f.unmount();
});

test('explicit undo and redo use the latest revision and replace the current rows', async () => {
  const f = await fixture({
    undo: (_, store) => ({ ...store.annotation, peaks: [peak(1, 12)], edit_state: editState('undone', { can_redo: true }) }),
    redo: (_, store) => ({ ...store.annotation, peaks: [{ ...peak(1, 12), ion_label: 'redo' }], edit_state: editState('redone', { can_undo: true }) }),
  });
  await f.el('.peak-flag').fire('click');
  await f.el('.peak-undo').fire('click');
  assert.equal(f.calls[1].body.revision, 'next');
  assert.equal(f.el('.peak-redo').disabled, false);
  await f.el('.peak-redo').fire('click');
  assert.equal(f.calls[2].body.revision, 'undone');
  assert.equal(f.store.selectedPeak.ion_label, 'redo');
  assert.equal(f.el('.peak-redo').disabled, true);
  f.unmount();
});

test('deleting all peaks clears selection but keeps Add and Undo available', async () => {
  const f = await fixture({ peaks: [peak(1, 12)], edit: (_, store) => ({ ...store.annotation,
    peaks: [], edit_state: editState('empty', { can_undo: true }) }) });
  await f.el('.peak-delete').fire('click');
  assert.equal(f.store.selectedPeak, null);
  assert.equal(f.store.selectedPeaks.length, 0);
  assert.equal(f.store.peakHistory.length, 0);
  assert.equal(f.el('.peak-add').disabled, false);
  assert.equal(f.el('.peak-undo').disabled, false);
  await f.el('.peak-add').fire('click');
  assert.equal(f.field('mass').value, '');
  f.unmount();
  assert.equal(f.modal.children.length, 0);
});

test('add form submits explicit mass and optional window without inventing measured intensity', async () => {
  const f = await fixture();
  await f.el('.peak-add').fire('click');
  f.field('mass').value = '40'; f.field('lo').value = '39.99'; f.field('hi').value = '40.02';
  await f.submit();
  const body = f.calls[0].body;
  assert.equal(body.action, 'add'); assert.equal(body.mass, 40);
  assert.equal(body.lo_mass, 39.99); assert.equal(body.hi_mass, 40.02);
  assert.equal(Object.hasOwn(body, 'intensity'), false);
  f.unmount();
});

test('validation failure preserves the editor and supports retry without mutating annotation', async () => {
  let fail = true;
  const f = await fixture({ edit: (body, store) => {
    if (fail) throw Object.assign(new Error('Invalid formula'), { status: 400 });
    return { ...store.annotation, peaks: [{ ...peak(1, 12), formula: body.formula }], edit_state: editState('valid') };
  } });
  const original = f.store.annotation;
  await f.el('.peak-edit').fire('click');
  f.field('formula').value = 'bad';
  await f.submit();
  assert.equal(f.store.annotation, original);
  assert.equal(f.modal.querySelector('.peak-edit-error').textContent, 'Invalid formula');
  assert.equal(f.modal.querySelector('.peak-edit-save').disabled, false);
  fail = false; f.field('formula').value = 'CH';
  await f.submit();
  assert.equal(f.store.selectedPeak.formula, 'CH');
  f.unmount();
});

test('an unchanged form stays open and makes no mutation request', async () => {
  const f = await fixture();
  await f.el('.peak-edit').fire('click');
  await f.submit();
  assert.equal(f.calls.length, 0);
  assert.equal(f.modal.querySelector('.peak-edit-error').textContent, 'peaks.edit.nochange');
  f.unmount();
});

test('pending edit disables duplicate submission and a dataset switch discards its response', async () => {
  const pending = deferred();
  const f = await fixture({ edit: () => pending.promise });
  const oldAnnotation = f.store.annotation;
  await f.el('.peak-edit').fire('click'); f.field('label').value = 'pending';
  const first = f.submit();
  assert.equal(f.el('.peak-delete').disabled, true);
  await f.submit();
  assert.equal(f.calls.length, 1);
  f.store.set({ dataset: { source_path: 'other.raw' } });
  pending.resolve({ ...oldAnnotation, edit_state: editState('stale') });
  await first;
  assert.equal(f.store.annotation, null);
  assert.equal(f.modal.children.length, 0);
  assert.equal(f.messages.length, 0);
  f.unmount();
});

test('same-generation conflict refreshes current rows without replaying the rejected edit', async () => {
  const f = await fixture({
    edit: () => { throw Object.assign(new Error('changed'), { status: 409 }); },
    read: () => ({ generation: 7, peaks: [{ ...peak(1, 12), ion_label: 'other tab' }], edit_state: editState('external') }),
  });
  await f.el('.peak-delete').fire('click');
  assert.deepEqual(f.calls.map((call) => call.method), ['edit', 'read']);
  assert.equal(f.store.selectedPeak.ion_label, 'other tab');
  assert.equal(f.messages.at(-1).message, 'peaks.edit.conflict');
  f.unmount();
});

test('cross-generation conflict asks the shell to refresh spectrum and dataset together', async () => {
  const f = await fixture({
    edit: () => { throw Object.assign(new Error('calibration changed'), { status: 409 }); },
    read: () => ({ generation: 8, peaks: [peak(1, 13)], edit_state: { ...editState('new-axis'), generation: 8 } }),
  });
  const previous = f.store.annotation;
  await f.el('.peak-delete').fire('click');
  assert.equal(f.store.annotation, previous);
  assert.deepEqual(f.events, ['tss:calibrationchange']);
  assert.equal(f.calls.filter((call) => call.method === 'edit').length, 1);
  f.unmount();
});

for (const topic of ['annotation', 'selectedPeak', 'loadingDataset', 'langchange']) {
  test(`editor disposes when ${topic} changes`, async () => {
    const f = await fixture();
    await f.el('.peak-edit').fire('click');
    f.store.emit(topic, true);
    assert.equal(f.modal.children.length, 0);
    f.unmount();
  });
}

test('candidate review opens the explicit manual editor without adopting advisory content', async () => {
  const f = await fixture();
  const before = JSON.stringify(f.store.annotation);
  await f.el('.candidate-review').fire('click');
  f.reviewCalls[0].onEditPeak(f.store.selectedPeak);
  assert.equal(f.field('formula').value, 'C');
  assert.equal(JSON.stringify(f.store.annotation), before);
  assert.equal(f.calls.length, 0);
  f.unmount();
  assert.equal(f.reviewClosed, true);
});
