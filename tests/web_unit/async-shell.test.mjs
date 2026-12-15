import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { stageLabel } from '../../tof_sims_studio/web/js/components/job-feedback.js';
import { Element } from './async-test-dom.mjs';

const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const tick = () => new Promise((r) => setImmediate(r));
const activitySnapshot = () => { let records; lifecycle.subscribeJobActivity((value) => { records = value; })(); return records; };

test('footer stays busy for a scoped analysis even after a simultaneous report finishes', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  const activity = lifecycle.beginJobActivity('depth');
  try {
    f.events.get('pagehide')({ persisted: true });
    activity.update({ progress: .4 });
    assert.equal(f.node('status-spinner').hidden, false);
    assert.equal(f.node('status-message').textContent, 'activity.kind.depth');
    f.api.report = async () => ({ job_id: 'report' });
    await f.node('btn-report').fire('click'); await tick();
    f.watchers[0].resolve({ status: 'succeeded', result: { report_url: '/reports/session/report.html' } }); await tick();
    assert.equal(f.node('status-spinner').hidden, false);
    assert.equal(f.node('status-message').textContent, 'activity.kind.depth');
    activity.finish('succeeded');
    assert.equal(f.node('status-spinner').hidden, true);
    assert.equal(f.node('status-message').textContent, 'status.ready');
  } finally { activity.close(); f.events.get('pagehide')(); }
});

test('calibration chip never converts absent residuals to zero or hides fit warnings', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  for (const rms of [null, undefined, NaN, Infinity, -1, '0']) {
    f.store.set({ annotation: { calibration: { status: 'applied', rms_residual_ppm: rms } } });
    assert.match(f.node('chip-cal').textContent, /—/);
    assert.equal(f.node('chip-cal').className, 'chip chip-warn');
    assert.equal(f.node('quality-notice').hidden, false);
  }
  f.store.set({ annotation: { calibration: { status: 'applied', rms_residual_ppm: 0, warnings: ['two_point_fit'] } } });
  assert.equal(f.node('chip-cal').className, 'chip chip-warn');
  assert.match(f.node('chip-cal').textContent, /0.0 ppm/);
  f.store.set({ annotation: { calibration: { status: 'applied', rms_residual_ppm: 2.32, warnings: [] } } });
  assert.equal(f.node('chip-cal').className, 'chip chip-ok');
  assert.equal(f.node('quality-notice').hidden, true);
  await f.node('chip-cal').fire('click'); assert.equal(f.store.view, 'qc');
});

test('report action stays available after success and clears on data or analysis changes', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  f.api.report = async () => ({ job_id: 'report' });
  await f.node('btn-report').fire('click'); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: { report_url: '/reports/session/report.html' } }); await tick();
  assert.equal(f.node('report-ready').hidden, false);
  assert.equal(f.node('report-ready').href, '/reports/session/report.html');
  f.store.set({ view: 'qc' }); assert.equal(f.node('report-ready').hidden, false);
  f.store.set({ loadingDataset: true }); assert.equal(f.node('report-ready').hidden, true);
  f.store.set({ loadingDataset: false, report: null }); assert.equal(f.node('report-ready').hidden, true);
  f.store.set({ report: { report_url: '/reports/session/report.html' } });
  f.store.set({ dataset: { name: 'next', polarity: 'positive' } });
  assert.equal(f.node('report-ready').hidden, true);
});

test('report link rejects external schemes and parent paths', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  for (const report_url of ['javascript:alert(1)', '//example.org/report.html', '/reports/../report.html', '/reports/x/other.html']) {
    f.store.set({ report: { report_url } });
    assert.equal(f.node('report-ready').hidden, true); assert.equal(f.node('report-ready').href, '');
  }
});

test('report footer translates retained stages on language changes without resetting progress or submitting again', async () => {
  let language = 'zh';
  const labels = {
    zh: { 'report.annotation': '校准与候选峰分析', 'report.analysis': '正在执行自动分析…', 'report.packaging': '整理报告文件…' },
    en: { 'report.annotation': 'Calibration and peak candidate analysis', 'report.analysis': 'Running auto analysis…', 'report.packaging': 'Packaging report files…' },
  };
  const f = await fixture({ translate: (key) => labels[language][key] ?? key });
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  let submissions = 0;
  f.api.report = async () => { submissions++; return { job_id: 'report' }; };
  try {
    await f.node('btn-report').fire('click'); await tick();
    for (const [message, progress, key] of [
      ['report.annotation', .3, 'report.annotation'],
      ['Running auto analysis...', .03, 'report.analysis'],
      ['Packaging report...', .97, 'report.packaging'],
    ]) {
      language = 'zh'; f.watchers[0].onProgress({ status: 'running', progress, message });
      assert.equal(f.node('status-message').textContent, `${labels.zh[key]} · ${Math.round(progress * 100)}%`);
      language = 'en'; f.events.get('tss:langchange')();
      assert.equal(f.node('status-message').textContent, `${labels.en[key]} · ${Math.round(progress * 100)}%`);
      assert.equal(f.node('progress-fill').style.width, `${Math.round(progress * 100)}%`);
      assert.equal(f.node('status-spinner').hidden, false);
      assert.equal(submissions, 1);
    }
    f.watchers[0].onProgress({ status: 'running', progress: .98, message: 'Packaging report... diagnostic: disk warning' });
    assert.equal(f.node('status-message').textContent, 'Packaging report... diagnostic: disk warning · 98%');
    f.watchers[0].resolve({ status: 'succeeded', result: { report_url: '/reports/session/report.html' } }); await tick();
    assert.equal(f.node('report-ready').hidden, false);
    assert.equal(f.node('progress-wrap').hidden, true);
    assert.equal(f.node('status-spinner').hidden, true);
  } finally {
    f.watchers[0]?.resolve({ status: 'cancelled', result: null }); await tick();
    f.events.get('pagehide')();
  }
});
test('report cancellation and language refresh cannot revive the previous working-stage footer', async () => {
  const f = await fixture(), cancellation = deferred();
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  f.api.report = async () => ({ job_id: 'report' });
  f.api.cancelJob = () => cancellation.promise;
  try {
    await f.node('btn-report').fire('click'); await tick();
    f.watchers[0].onProgress({ status: 'running', progress: .73, message: 'report.pdf' });
    assert.equal(f.node('status-message').textContent, 'report.pdf · 73%');
    const cancel = f.node('btn-cancel-job').fire('click');
    assert.equal(f.node('status-message').textContent, 'activity.kind.report');
    f.events.get('tss:langchange')();
    assert.equal(f.node('status-message').textContent, 'activity.kind.report');
    cancellation.resolve(); await cancel; await tick();
    assert.equal(f.node('status-message').textContent, 'job.cancelled');
    assert.equal(f.node('progress-wrap').hidden, true);
  } finally {
    cancellation.resolve(); f.watchers[0]?.resolve({ status: 'cancelled', result: null }); await tick();
    f.events.get('pagehide')();
  }
});

let fixtureId = 0;

test('empty scientific views retain the welcome workflow after tab navigation', async () => {
  const f = await fixture();
  f.reads[0].resolve(null); await tick();
  for (const view of ['peaks', 'images', 'profiles', '3d', 'qc', 'compare', 'system', 'spectrum']) {
    f.store.set({ view });
    if (view === 'system' || view === 'compare') continue;
    assert.match(f.node('view-host').children.at(-1).innerHTML, /intro-step/);
  }
});

async function fixture({ missingAnnotation = false, translate = (key) => key } = {}) {
  const { store } = await import(`../../tof_sims_studio/web/js/store.js?shell=${++fixtureId}`);
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) {
      const element = new Element(); element.classList = { toggle() {}, add() {}, remove() {} };
      element.setAttribute = (key, value) => { element.attrs[key] = String(value); }; element.append = (...children) => children.forEach((child) => element.appendChild(child));
      nodes.set(id, element);
    }
    return nodes.get(id);
  };
  const document = {
    getElementById: (id) => id === 'boot-empty' ? null : node(id),
    createElement: () => { const element = new Element(); element.setAttribute = (key, value) => { element.attrs[key] = String(value); }; element.classList = { add() {} }; return element; },
    body: node('body'),
  };
  const events = new Map(); let onOpen; let toolOpens = 0;
  const reads = [], posts = [], watchers = [], cancellations = [];
  const api = {
    session: () => {
      const gate = deferred(); reads.push(gate);
      return gate.promise.then(async (value) => {
        // Tests can provide an exact atomic payload, or use a metadata shorthand
        // assembled by the fake server before its one session response resolves.
        if (value && Object.hasOwn(value, 'dataset')) return value;
        const dataset = value ? { session_id: 'fixture-session', generation: 1, ...value } : null;
        let spectrum = null, annotation = null;
        if (dataset && dataset.analysis_supported !== false) {
          spectrum = await api.spectrum();
          try { annotation = await api.peaks(); }
          catch (error) { if (error.status !== 404) throw error; }
        }
        return { session_id: dataset?.session_id || 'fixture-session', generation: dataset?.generation ?? 0,
          dataset, spectrum, annotation };
      });
    },
    dataset: () => { throw new Error('The shell must read one atomic session, not legacy metadata'); },
    spectrum: async () => ({ intensity: [4, 5] }),
    peaks: async () => {
      if (missingAnnotation && !api.annotated) throw Object.assign(new Error('No annotation yet'), { status: 404 });
      return { peaks: [], calibration: { status: 'applied', rms_residual_ppm: 2 } };
    },
    open: (path) => { const gate = deferred(); posts.push({ ...gate, path }); return gate.promise; },
    annotate: async (expected) => { api.annotated++; api.annotationRequests.push(expected); return { job_id: 'annotate' }; },
    annotated: 0, annotationRequests: [],
    cancelJob: async (id) => cancellations.push(id),
    watchJob: (id, { signal, onProgress }) => {
      const gate = deferred(); watchers.push({ id, onProgress, ...gate });
      signal.addEventListener('abort', () => gate.reject(new DOMException('Aborted', 'AbortError')), { once: true });
      return gate.promise;
    },
  };
  const window = { addEventListener(event, callback) {
    const previous = events.get(event);
    events.set(event, previous ? (...args) => { previous(...args); callback(...args); } : callback);
  }, confirm: () => false };
  const context = vm.createContext({
    document, window, AbortController, Event, console,
    // Do not keep toast animation timers alive. The actual queue's short wait
    // still runs so its reservation ordering is exercised.
    setTimeout: (fn, delay) => delay < 200 ? setTimeout(fn, delay) : 0,
  });
  const mocks = {
    './components/job-feedback.js': { mountJobFeedback: () => ({ refresh() {}, dispose() {} }), activityLabel: (record) => `activity.kind.${record.kind}`, stageLabel },
    './components/table-overflow.js': { mountTableOverflow: () => ({ refresh() {}, dispose() {} }) },
    './api.js': { api }, './store.js': { store }, './async-state.js': lifecycle,
    './i18n.js': { t: translate, applyToDocument() {}, lang: () => 'en', setLang() {} },
    './components/open-dialog.js': { showOpenDialog: (options) => { onOpen = options.onOpen; } },
    './components/spectral-tools-dialog.js': { showSpectralToolsDialog: () => { toolOpens++; return () => {}; } },
  };
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/main.js', import.meta.url), 'utf8'), { context });
  await module.link((path) => {
    const exports = path.startsWith('./views/') ? { mount() {}, unmount() {} } : mocks[path];
    assert.ok(exports, path);
    return new vm.SyntheticModule(Object.keys(exports), function () { for (const [key, value] of Object.entries(exports)) this.setExport(key, value); }, { context });
  });
  await module.evaluate();
  await node('btn-open').fire('click');
  return { store, api, reads, posts, watchers, cancellations, node, events, open: (...args) => onOpen(...args), get toolOpens() { return toolOpens; } };
}

async function openRawForAnnotation(f) {
  const dataset = { name: 'RAW', source_path: 'A.raw', polarity: 'positive', generation: 1, session_id: 'fixture-session' };
  f.reads[0].resolve(null); await tick();
  const opening = f.open(dataset.source_path); await tick();
  f.posts[0].resolve({ job_id: 'open' }); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: dataset }); await tick();
  f.reads[1].resolve(dataset); await opening; await tick();
  return dataset;
}

test('the no-data welcome screen offers the source-independent formula tools', async () => {
  const f = await fixture();
  f.reads[0].resolve(null); await tick();
  const intro = f.node('view-host').children.at(-1);
  assert.equal(intro.id, 'boot-empty');
  await intro.querySelector('.ctl-spectral-tools').fire('click');
  assert.equal(f.toolOpens, 1);
  assert.equal(f.store.dataset, null);
});

test('shell rapid opens submit only latest queued path and late boot read cannot overwrite it', async () => {
  const f = await fixture();
  const a = f.open('A.imzML'); await tick();
  assert.equal(f.posts[0].path, 'A.imzML');
  const b = f.open('B.imzML'); const c = f.open('C.imzML');
  f.posts[0].resolve({ job_id: 'A' }); await tick(); await tick();
  assert.deepEqual(f.cancellations, ['A']);
  assert.deepEqual(f.posts.map((p) => p.path), ['A.imzML', 'C.imzML']);
  f.posts[1].resolve({ job_id: 'C' }); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: {} }); await tick();
  f.reads[1].resolve({ name: 'C', source_path: 'C.imzML', polarity: 'positive' });
  await Promise.all([a, b, c]);
  f.reads[0].resolve({ name: 'stale boot', polarity: 'positive' }); await tick();
  assert.equal(f.store.dataset.name, 'C');
  assert.deepEqual(f.store.recent, ['C.imzML']);
  assert.equal(f.store.activeJob, null); assert.equal(f.store.loadingDataset, false);
  assert.equal(f.node('status-spinner').hidden, true);
});

test('calibration change reloads annotation without launching automatic annotation', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'initial', source_path: 'A.imzML', polarity: 'positive' }); await tick();
  f.store.set({ report: { old: true }, volume: { old: true }, llmWindows: [{ label: 'old' }] });
  f.events.get('tss:calibrationchange')();
  f.reads[1].resolve({ name: 'calibrated', source_path: 'A.raw', polarity: 'positive' }); await tick();
  assert.equal(f.api.annotated, 0);
  assert.equal(f.store.annotation.calibration.rms_residual_ppm, 2);
  assert.equal(f.store.report, null); assert.equal(f.store.volume, null); assert.deepEqual(f.store.llmWindows, []);
});

test('unsupported dataset never triggers automatic scientific analysis', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'legacy', source_path: 'legacy.raw', polarity: 'positive', analysis_supported: false }); await tick();
  assert.equal(f.api.annotated, 0);
  assert.equal(f.store.spectrum, null);
  assert.equal(f.node('btn-report').disabled, true);
});

test('imzML spectra remain available while RAW-only report actions are disabled', async () => {
  const f = await fixture({ missingAnnotation: true });
  f.reads[0].resolve({ name: 'image', source_path: 'image.imzML', polarity: 'positive', analysis_supported: true, raw_analysis_supported: false });
  await tick();
  assert.equal(f.api.annotated, 0);
  assert.ok(f.store.spectrum);
  assert.equal(f.node('btn-report').disabled, true);
  assert.equal(f.node('btn-report').title, 'notice.raw.only');
  await f.node('btn-report').fire('click');
  assert.equal(f.node('status-message').textContent, 'notice.raw.only');
});

test('automatic annotation reloads the changed generation and mass axis exactly once', async () => {
  const f = await fixture({ missingAnnotation: true });
  await openRawForAnnotation(f);
  assert.equal(f.api.annotated, 1);
  f.store.set({ volume: { old: true }, report: { old: true } });
  f.watchers[1].resolve({ status: 'succeeded', result: { generation: 2 } }); await tick();
  f.reads[2].resolve({ name: 'RAW', source_path: 'A.raw', polarity: 'positive', generation: 2 }); await tick();
  assert.equal(f.api.annotated, 1); assert.equal(f.store.dataset.generation, 2);
  assert.equal(f.store.volume, null); assert.equal(f.store.report, null);
  assert.equal(f.store.annotation.calibration.rms_residual_ppm, 2);
  assert.ok(activitySnapshot().some((record) => record.kind === 'annotate' && record.status === 'succeeded'));
});

test('failed open releases loading state and keeps the previous server dataset usable', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'original', source_path: 'original.imzML', polarity: 'positive' }); await tick();
  const opening = f.open('missing.raw'); await tick();
  f.posts[0].reject(new Error('File not found')); await tick();
  f.reads[1].resolve({ name: 'original', source_path: 'original.imzML', polarity: 'positive' });
  await opening;
  assert.equal(f.store.dataset.name, 'original');
  assert.equal(f.store.activeJob, null); assert.equal(f.store.loadingDataset, false);
  assert.deepEqual(f.store.recent, []); assert.equal(f.node('btn-report').disabled, true);
});

test('explicit job cancellation replaces old progress with cancelled feedback', async () => {
  const f = await fixture({ missingAnnotation: true });
  await openRawForAnnotation(f);
  assert.equal(f.store.activeJob.kind, 'annotate');
  f.node('status-message').textContent = 'Previous progress 20%';
  await f.node('btn-cancel-job').fire('click'); await tick();
  assert.equal(f.node('status-message').textContent, 'job.cancelled');
  assert.equal(f.store.activeJob, null);
  assert.equal(f.node('status-spinner').hidden, true);
});

test('late explicit cancellation acknowledgement cannot replace a newer open status', async () => {
  const f = await fixture({ missingAnnotation: true });
  await openRawForAnnotation(f);
  const ack = deferred();
  f.api.cancelJob = () => ack.promise;
  const cancellation = f.node('btn-cancel-job').fire('click');
  const opening = f.open('B.imzML'); await tick();
  ack.resolve(); await cancellation; await tick();
  assert.notEqual(f.node('status-message').textContent, 'job.cancelled');
  f.posts[1].resolve({ job_id: 'B' }); await tick();
  f.watchers[2].resolve({ status: 'succeeded', result: {} }); await tick();
  f.reads[2].resolve({ name: 'B', source_path: 'B.imzML', polarity: 'positive' }); await opening;
  assert.equal(f.store.dataset.name, 'B');
});

test('explicit cancellation during file loading also shows cancelled feedback', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'A', source_path: 'A.imzML', polarity: 'positive' }); await tick();
  const opening = f.open('B.imzML'); await tick();
  f.posts[0].resolve({ job_id: 'loading' }); await tick();
  assert.equal(f.store.loadingDataset, true);
  await f.node('btn-cancel-job').fire('click'); await tick();
  assert.equal(f.node('status-message').textContent, 'job.cancelled');
  f.reads[1].resolve({ name: 'A', source_path: 'A.imzML', polarity: 'positive' }); await opening;
  assert.equal(f.store.dataset.name, 'A'); assert.equal(f.store.loadingDataset, false);
  assert.equal(f.node('status-message').textContent, 'job.cancelled');
});

test('status total uses server full-spectrum evidence independent of zoom and decimation', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'A', source_path: 'A.imzML', polarity: 'positive' }); await tick();
  f.store.set({ spectrum: {
    intensity: [4, 5], total_counts: 1_400_000, window_counts: 1_400_000,
    full_range: [0, 1000], decimated: true,
  } });
  assert.equal(f.node('status-total').textContent, 'Σ 1.40E6 cts');
  assert.equal(f.node('status-total').hidden, false);
  f.store.set({ spectrum: {
    intensity: [3], total_counts: 1_400_000, window_counts: 56_800,
    full_range: [20, 21], decimated: false,
  } });
  assert.equal(f.node('status-total').textContent, 'Σ 1.40E6 cts');
  f.store.set({ spectrum: {
    intensity: [], total_counts: 1_400_000, window_counts: 0,
    full_range: [2000, 2001], decimated: false,
  } });
  assert.equal(f.node('status-total').textContent, 'Σ 1.40E6 cts');
});

test('status total never estimates missing or invalid server totals from display bins', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'A', source_path: 'A.imzML', polarity: 'positive' }); await tick();
  for (const value of [undefined, null, NaN, Infinity, -1, '1400000']) {
    f.store.set({ annotation: { total_counts: value }, spectrum: { intensity: [800, 900], total_counts: value } });
    assert.equal(f.node('status-total').hidden, true);
    assert.equal(f.node('status-total').textContent, '');
  }
  f.store.set({ annotation: { total_counts: 0 } });
  assert.equal(f.node('status-total').hidden, false);
  assert.equal(f.node('status-total').textContent, 'Σ 0 cts');
});

test('finite annotation count is authoritative and dataset replacement removes the prior total', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'A', source_path: 'A.imzML', polarity: 'positive' }); await tick();
  f.store.set({ annotation: { total_counts: 2_000_000 }, spectrum: { total_counts: 1_400_000, intensity: [9] } });
  assert.equal(f.node('status-total').textContent, 'Σ 2.00E6 cts');
  f.store.set({ dataset: { name: 'B', polarity: 'positive' } });
  assert.equal(f.node('status-total').hidden, true);
  assert.equal(f.node('status-total').textContent, '');
});

test('boot preserves published manual calibration and its server generation', async () => {
  const f = await fixture();
  const manual = { peaks: [{ mass: 12.001 }], calibration: { source: 'manual', status: 'applied', rms_residual_ppm: 1.5 } };
  f.api.peaks = async () => manual;
  f.reads[0].resolve({ name: 'RAW', source_path: 'A.raw', polarity: 'positive', generation: 19 }); await tick();
  assert.equal(f.api.annotated, 0);
  assert.equal(f.store.annotation, manual);
  assert.equal(f.store.dataset.generation, 19);
  assert.equal(f.store.activeJob, null);
});

test('boot also preserves published automatic annotation without redundant recomputation', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'RAW', source_path: 'A.raw', polarity: 'positive', generation: 4 }); await tick();
  assert.equal(f.api.annotated, 0);
  assert.equal(f.store.annotation.calibration.status, 'applied');
  assert.equal(f.store.dataset.generation, 4);
});

for (const status of [undefined, 500]) {
  test(`atomic session ${status ?? 'transport'} failure publishes no partial metadata and never starts annotation`, async () => {
    const f = await fixture();
    f.api.peaks = async () => { throw Object.assign(new Error('peaks unavailable'), { status }); };
    f.reads[0].resolve({ name: 'RAW', source_path: 'A.raw', polarity: 'positive', generation: 7 }); await tick();
    assert.equal(f.api.annotated, 0);
    assert.equal(f.store.annotation, null);
    assert.equal(f.store.dataset, null);
    assert.match(f.node('status-message').textContent, /peaks unavailable/);
  });
}

test('tabs retain their nodes and keyboard focus while exposing one tab stop and named panel', async () => {
  const f = await fixture();
  f.reads[0].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await tick();
  const tabs = f.node('view-tabs').children.slice();
  assert.equal(tabs.length, 8);
  assert.equal(tabs.filter((tab) => tab.tabIndex === 0).length, 1);
  assert.equal(f.node('view-host').attrs['aria-labelledby'], 'view-tab-spectrum');
  let prevented = false;
  const key = (tab, key) => tab.listeners.get('keydown')[0]({ key, preventDefault() { prevented = true; } });
  key(tabs[0], 'ArrowRight');
  assert.ok(prevented);
  assert.equal(f.store.view, 'peaks');
  assert.equal(tabs[1].focused, true);
  assert.deepEqual(f.node('view-tabs').children, tabs);
  assert.equal(tabs[0].tabIndex, -1); assert.equal(tabs[1].tabIndex, 0);
  assert.equal(f.node('view-host').attrs['aria-labelledby'], 'view-tab-peaks');
  key(tabs[1], 'End'); assert.equal(f.store.view, 'system');
  key(tabs[7], 'ArrowRight'); assert.equal(f.store.view, 'spectrum');
  key(tabs[0], 'ArrowLeft'); assert.equal(f.store.view, 'system');
  key(tabs[7], 'Home'); assert.equal(f.store.view, 'spectrum');
  assert.equal(tabs[0].listeners.get('click').length, 1);
});

test('connection failure persists and retry reads current state without triggering annotation', async () => {
  const f = await fixture();
  f.reads[0].reject(Object.assign(new Error('offline'), { code: 'network_unavailable' })); await tick();
  assert.equal(f.node('connection-notice').hidden, false);
  const retry = f.node('btn-reconnect').fire('click'); await tick();
  assert.equal(f.node('btn-reconnect').disabled, true);
  assert.equal(f.node('btn-reconnect').textContent, 'connection.retrying');
  f.reads[1].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await retry; await tick();
  assert.equal(f.node('status-message').textContent, 'connection.restored');
  assert.equal(f.node('connection-notice').hidden, true);
  assert.equal(f.api.annotated, 0);
  assert.equal(f.node('btn-reconnect').disabled, false);
  assert.equal(f.node('status-message').textContent, 'connection.restored');
});

test('a partial reconnect failure preserves retry guidance and never claims synchronization', async () => {
  const f = await fixture();
  f.reads[0].reject(Object.assign(new Error('offline'), { code: 'network_unavailable' })); await tick();
  f.api.peaks = async () => { throw Object.assign(new Error('still offline'), { code: 'network_unavailable' }); };
  const retry = f.node('btn-reconnect').fire('click'); await tick();
  f.reads[1].resolve({ name: 'sample', source_path: 'A.raw', polarity: 'positive' }); await retry;
  assert.equal(f.node('connection-notice').hidden, false);
  assert.notEqual(f.node('status-message').textContent, 'connection.restored');
  assert.equal(f.api.annotated, 0);
  assert.equal(f.node('btn-reconnect').disabled, false);
});

test('welcome recent files are native keyboard-operable buttons', async () => {
  const f = await fixture();
  f.store.recent = ['A.raw']; f.reads[0].resolve(null); await tick();
  const recent = f.node('view-host').children.at(-1).querySelector('.fs-row');
  assert.equal(recent.tag, 'button'); assert.equal(recent.attrs.type, 'button');
  assert.equal(recent.dataset.open, 'A.raw');
});

function sessionPayload({ session = 'session-a', generation = 2, path = 'A.raw', annotation = null,
  spectrum = { mass: [10, 20], intensity: [4, 5], total_counts: 9 } } = {}) {
  return { session_id: session, generation,
    dataset: { session_id: session, generation, source_path: path, name: path,
      polarity: 'positive', analysis_supported: true, raw_analysis_supported: true },
    spectrum, annotation };
}

test('boot of a valid unannotated RAW is strictly read-only', async () => {
  const f = await fixture({ missingAnnotation: true });
  f.reads[0].resolve(sessionPayload()); await tick();
  assert.equal(f.api.annotated, 0); assert.equal(f.posts.length, 0); assert.equal(f.watchers.length, 0);
  assert.ok(f.store.spectrum); assert.equal(f.store.annotation, null);
  assert.equal(f.store.sessionSynchronized, true);
});

test('session publishes metadata, spectrum and annotation atomically to every observer', async () => {
  const f = await fixture();
  const payload = sessionPayload({ annotation: { generation: 2, peaks: [{ mass: 12 }], total_counts: 9 } });
  const observations = [];
  for (const key of ['dataset', 'spectrum', 'annotation']) f.store.on(key, () => observations.push({
    dataset: f.store.dataset, spectrum: f.store.spectrum, annotation: f.store.annotation,
  }));
  const revision = f.store.datasetRevision;
  f.reads[0].resolve(payload); await tick();
  assert.equal(observations.length, 3);
  for (const observed of observations) {
    assert.equal(observed.dataset, payload.dataset);
    assert.equal(observed.spectrum, payload.spectrum);
    assert.equal(observed.annotation, payload.annotation);
  }
  assert.equal(f.store.datasetRevision, revision + 1);
});

test('unchanged focus and restored-page snapshots preserve selection, zoom and completed views', async () => {
  const f = await fixture();
  const payload = sessionPayload({ annotation: { generation: 2, peaks: [], edit_state: { revision: 'peaks-1' } } });
  f.reads[0].resolve(payload); await tick();
  const selected = [{ mass: 12 }], profile = { curves: [1] }, volume = { values: [2] }, report = { report_url: '/reports/A/report.html' };
  const zoomed = { intensity: [7], total_counts: 9 };
  f.store.set({ selectedPeaks: selected, selectedPeak: selected[0], peakHistory: selected,
    depthSummary: profile, volume, report, spectrum: zoomed });
  const originalDataset = f.store.dataset, originalAnnotation = f.store.annotation, revision = f.store.datasetRevision;
  let invalidations = 0;
  for (const key of ['dataset', 'annotation', 'datasetRevision']) f.store.on(key, () => invalidations++);
  for (const event of ['focus', 'pageshow']) {
    const refreshing = f.events.get(event)({ persisted: true }); await tick();
    f.reads.at(-1).resolve(structuredClone(payload)); await refreshing; await tick();
    assert.equal(f.store.dataset, originalDataset); assert.equal(f.store.annotation, originalAnnotation);
    assert.equal(f.store.spectrum, zoomed); assert.equal(f.store.selectedPeaks, selected);
    assert.equal(f.store.peakHistory, selected); assert.equal(f.store.depthSummary, profile);
    assert.equal(f.store.volume, volume); assert.equal(f.store.report, report);
    assert.equal(f.store.datasetRevision, revision);
  }
  assert.equal(invalidations, 0); assert.equal(f.api.annotated, 0);
});

for (const changed of [{ session: 'restarted' }, { generation: 3 }, { path: 'B.raw' }]) {
  test(`passive change of ${Object.keys(changed)[0]} replaces the whole scientific snapshot`, async () => {
    const f = await fixture();
    f.reads[0].resolve(sessionPayload()); await tick();
    f.store.set({ selectedPeaks: [{ mass: 12 }], volume: { old: true }, depthSummary: { old: true }, report: { old: true } });
    const revision = f.store.datasetRevision;
    const refresh = f.events.get('focus')(); await tick();
    const next = sessionPayload(changed); f.reads[1].resolve(next); await refresh;
    assert.equal(f.store.dataset, next.dataset); assert.equal(f.store.spectrum, next.spectrum);
    assert.deepEqual(f.store.selectedPeaks, []); assert.equal(f.store.volume, null);
    assert.equal(f.store.depthSummary, null); assert.equal(f.store.report, null);
    assert.equal(f.store.datasetRevision, revision + 1); assert.equal(f.api.annotated, 0);
  });
}

test('restored page with an empty new service clears old scientific state and shows the welcome workflow', async () => {
  const f = await fixture();
  f.reads[0].resolve(sessionPayload()); await tick();
  f.store.set({ report: { old: true }, volume: { old: true }, selectedPeak: { mass: 12 } });
  const refresh = f.events.get('pageshow')({ persisted: true }); await tick();
  f.reads[1].resolve({ session_id: 'restarted', generation: 0, dataset: null, spectrum: null, annotation: null }); await refresh;
  assert.equal(f.store.dataset, null); assert.equal(f.store.spectrum, null); assert.equal(f.store.annotation, null);
  assert.equal(f.store.report, null); assert.equal(f.store.volume, null); assert.equal(f.store.selectedPeak, null);
  assert.equal(f.store.sessionSynchronized, true);
  assert.match(f.node('view-host').children.at(-1).innerHTML, /intro-step/);
  assert.equal(f.node('file-title').hidden, true); assert.equal(f.api.annotated, 0);
});

test('passive identity replacement clears old completions while preserving local calibration, live work and failure details', async () => {
  const f = await fixture(); f.reads[0].resolve(sessionPayload()); await tick();
  const calibration = lifecycle.beginJobActivity('calibration'); calibration.finish('succeeded');
  const image = lifecycle.beginJobActivity('image');
  const failure = lifecycle.beginJobActivity('report');
  let live;
  const offDataset = f.store.on('dataset', (dataset) => { if (dataset === null) live = lifecycle.beginJobActivity('depth'); });
  try {
    // A same-page calibration refresh may legitimately publish a new generation.
    f.events.get('tss:calibrationchange')(); image.finish('succeeded'); failure.finish('failed', new Error('report storage unavailable'));
    await tick(); const calibrated = sessionPayload({ generation: 3, annotation: { generation: 3, peaks: [] } });
    f.reads[1].resolve(calibrated); await tick();
    assert.ok(activitySnapshot().some((record) => record.id === calibration.id));
    const completed = lifecycle.beginJobActivity('image'); completed.finish('succeeded');
    const same = f.events.get('focus')(); await tick(); f.reads[2].resolve(calibrated); await same;
    assert.ok(activitySnapshot().some((record) => record.id === completed.id));
    f.node('status-message').textContent = 'job.failed: report storage unavailable';
    const refresh = f.events.get('focus')(); await tick();
    f.reads[3].resolve({ session_id: 'restarted', generation: 0, dataset: null, spectrum: null, annotation: null }); await refresh;
    const records = activitySnapshot();
    assert.equal(f.store.dataset, null);
    assert.equal(records.some((record) => [calibration.id, image.id, completed.id].includes(record.id)), false);
    assert.ok(records.some((record) => record.id === live.id && record.finishedAt === null));
    assert.ok(records.some((record) => record.id === failure.id && record.error === 'report storage unavailable'));
    live.close(); live = null;
    failure.close(); completed.close();
  } finally { live?.close(); calibration.close(); image.close(); failure.close(); offDataset(); f.events.get('pagehide')(); }
});

test('an Open whose result mismatches the unchanged current session retracts its success activity and keeps the warning', async () => {
  const f = await fixture(); const current = sessionPayload({ annotation: { generation: 2, peaks: [] } });
  f.reads[0].resolve(current); await tick();
  try {
    const ordinary = f.open('A.raw'); await tick(); f.posts[0].resolve({ job_id: 'ordinary' }); await tick();
    f.watchers[0].resolve({ status: 'succeeded', result: current.dataset }); await tick();
    f.reads[1].resolve(current); await ordinary;
    assert.ok(activitySnapshot().some((record) => record.kind === 'open' && record.status === 'succeeded'));
    const mismatch = f.open('B.raw'); await tick(); f.posts[1].resolve({ job_id: 'mismatch' }); await tick();
    f.watchers[1].resolve({ status: 'succeeded', result: sessionPayload({ path: 'B.raw', generation: 3 }).dataset }); await tick();
    const completedIds = activitySnapshot().filter((record) => record.kind === 'open' && record.status === 'succeeded').map((record) => record.id);
    assert.ok(completedIds.length > 0);
    f.reads[2].resolve(current); await mismatch;
    assert.equal(activitySnapshot().some((record) => completedIds.includes(record.id)), false);
    assert.equal(f.node('status-message').textContent, 'connection.open.changed');
    assert.equal(f.store.dataset, current.dataset); assert.equal(f.api.annotated, 0);
  } finally { f.events.get('pagehide')(); }
});

test('a mismatched or incomplete atomic snapshot is rejected without publishing partial data', async () => {
  const f = await fixture();
  const original = sessionPayload(); f.reads[0].resolve(original); await tick();
  for (const broken of [sessionPayload({ annotation: { generation: 99 } }),
    { ...sessionPayload(), dataset: { ...sessionPayload().dataset, session_id: 'different' } },
    { session_id: 'restarted', generation: 0, dataset: null, spectrum: { intensity: [3] }, annotation: null }]) {
    const refresh = f.events.get('focus')(); await tick();
    f.reads.at(-1).resolve(broken); await refresh;
    assert.equal(f.store.dataset, original.dataset); assert.equal(f.store.spectrum, original.spectrum);
    assert.equal(f.store.sessionSynchronized, false); assert.equal(f.node('connection-notice').hidden, false);
    assert.equal(f.node('btn-report').disabled, true);
    assert.match(f.node('status-message').textContent, /connection.snapshot.invalid/);
  }
  assert.equal(f.api.annotated, 0);
});

for (const mismatch of [{ session_id: 'other' }, { generation: 8 }, { source_path: 'B.raw' }, { session_id: undefined }]) {
  test(`Open result ${Object.values(mismatch)[0] === undefined ? 'missing ' : ''}${Object.keys(mismatch)[0]} mismatch cannot authorize annotation or announce success`, async () => {
    const f = await fixture({ missingAnnotation: true });
    f.reads[0].resolve(null); await tick();
    const payload = sessionPayload(); const opening = f.open('A.raw'); await tick();
    f.posts[0].resolve({ job_id: 'open' }); await tick();
    f.watchers[0].resolve({ status: 'succeeded', result: { ...payload.dataset, ...mismatch } }); await tick();
    assert.equal(f.node('toast-root').children.filter((el) => el.className === 'toast ok').length, 0);
    f.reads[1].resolve(payload); await opening;
    assert.equal(f.api.annotated, 0); assert.equal(f.node('status-message').textContent, 'connection.open.changed');
    assert.equal(f.node('toast-root').children.filter((el) => el.className === 'toast ok').length, 0);
  });
}

test('matched explicit Open sends exactly its service, generation, source and null peak revision', async () => {
  const f = await fixture({ missingAnnotation: true }); await openRawForAnnotation(f);
  assert.deepEqual(JSON.parse(JSON.stringify(f.api.annotationRequests)), [{ expected_session_id: 'fixture-session',
    expected_generation: 1, expected_source_path: 'A.raw', expected_peak_revision: null }]);
  assert.equal(f.api.annotated, 1);
  f.watchers[1].resolve({ status: 'succeeded', result: { generation: 2 } }); await tick();
  f.reads[2].resolve({ name: 'RAW', source_path: 'A.raw', polarity: 'positive', generation: 2 }); await tick();
});

test('rejected annotation resynchronizes an empty service without losing the failure explanation', async () => {
  const f = await fixture({ missingAnnotation: true });
  f.api.annotate = async () => { f.api.annotated++; throw Object.assign(new Error('stale session'), { status: 409 }); };
  await openRawForAnnotation(f);
  assert.equal(f.reads.length, 3);
  f.reads[2].resolve({ session_id: 'restarted', generation: 0, dataset: null, spectrum: null, annotation: null }); await tick();
  assert.equal(f.store.dataset, null); assert.equal(f.store.sessionSynchronized, true);
  assert.match(f.node('status-message').textContent, /stale session/); assert.equal(f.api.annotated, 1);
});

test('report binds peak edit revision and a rejected request refreshes read-only without claiming completion', async () => {
  const f = await fixture();
  const payload = sessionPayload({ annotation: { generation: 2, edit_state: { revision: 'edited-7' } } });
  f.reads[0].resolve(payload); await tick(); let expected;
  f.api.report = async (value) => { expected = value; throw Object.assign(new Error('peak revision changed'), { status: 409 }); };
  await f.node('btn-report').fire('click'); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(expected)), { expected_session_id: 'session-a', expected_generation: 2,
    expected_source_path: 'A.raw', expected_peak_revision: 'edited-7' });
  f.reads[1].resolve(sessionPayload({ annotation: { generation: 2, edit_state: { revision: 'edited-8' } } })); await tick();
  assert.equal(f.store.annotation.edit_state.revision, 'edited-8'); assert.equal(f.store.report, null);
  assert.match(f.node('status-message').textContent, /peak revision changed/);
  assert.equal(f.api.annotated, 0);
  assert.equal(f.node('toast-root').children.filter((el) => el.className === 'toast ok').length, 0);
});

test('focus events while a scoped analysis is running coalesce into one later read', async () => {
  const f = await fixture(); const payload = sessionPayload();
  f.reads[0].resolve(payload); await tick();
  const activity = lifecycle.beginJobActivity('depth');
  try {
    f.events.get('focus')(); f.events.get('focus')(); f.events.get('pageshow')({ persisted: true }); await tick();
    assert.equal(f.reads.length, 1); assert.equal(f.cancellations.length, 0);
    activity.finish('succeeded'); await tick();
    assert.equal(f.reads.length, 2); f.reads[1].resolve(payload); await tick();
    assert.equal(f.reads.length, 2); assert.equal(f.api.annotated, 0);
  } finally { activity.close(); f.events.get('pagehide')(); }
});

test('passive response arriving during a new scoped analysis is discarded and reread after completion', async () => {
  const f = await fixture(); const original = sessionPayload();
  f.reads[0].resolve(original); await tick();
  const refreshing = f.events.get('focus')(); await tick();
  const activity = lifecycle.beginJobActivity('image');
  try {
    f.reads[1].resolve(sessionPayload({ path: 'B.raw' })); await refreshing;
    assert.equal(f.store.dataset, original.dataset); assert.equal(f.reads.length, 2);
    activity.finish('succeeded'); await tick();
    assert.equal(f.reads.length, 3); const latest = sessionPayload({ path: 'C.raw' });
    f.reads[2].resolve(latest); await tick(); assert.equal(f.store.dataset, latest.dataset);
  } finally { activity.close(); f.events.get('pagehide')(); }
});

test('focus cannot take ownership in the Open completion to annotation transition', async () => {
  const f = await fixture({ missingAnnotation: true }); f.reads[0].resolve(null); await tick();
  const payload = sessionPayload(); const opening = f.open('A.raw'); await tick();
  f.events.get('focus')(); f.posts[0].resolve({ job_id: 'open' }); await tick();
  f.watchers[0].resolve({ status: 'succeeded', result: payload.dataset }); f.events.get('focus')(); await tick();
  assert.equal(f.reads.length, 2);
  f.reads[1].resolve(payload); await opening; await tick();
  assert.equal(f.api.annotated, 1); assert.equal(f.reads.length, 2);
  f.watchers[1].resolve({ status: 'succeeded', result: { generation: 3 } }); await tick();
  const complete = sessionPayload({ generation: 3, annotation: { generation: 3, peaks: [] } });
  f.reads[2].resolve(complete); await tick();
  assert.equal(f.reads.length, 4); f.reads[3].resolve(complete); await tick();
  assert.equal(f.store.dataset, complete.dataset); assert.equal(f.api.annotated, 1);
});

test('an older focus response or error cannot overwrite a later explicit Open', async () => {
  for (const failure of [false, true]) {
    const f = await fixture(); f.reads[0].resolve(sessionPayload()); await tick();
    const passive = f.events.get('focus')(); await tick();
    const opened = sessionPayload({ path: 'B.raw', generation: 3 });
    const opening = f.open('B.raw'); await tick();
    f.posts[0].resolve({ job_id: 'open' }); await tick();
    f.watchers[0].resolve({ status: 'succeeded', result: opened.dataset }); await tick();
    f.reads[2].resolve({ ...opened, annotation: { generation: 3, peaks: [] } }); await opening;
    if (failure) f.reads[1].reject(new Error('old network failure')); else f.reads[1].resolve(sessionPayload());
    await passive;
    assert.equal(f.store.dataset, opened.dataset); assert.equal(f.store.sessionSynchronized, true);
    assert.equal(f.node('connection-notice').hidden, true);
    assert.doesNotMatch(f.node('status-message').textContent, /old network failure/);
    assert.equal(f.api.annotated, 0);
  }
});

test('a pending manual reconnect also defers a changed snapshot when a new analysis starts', async () => {
  const f = await fixture(); const original = sessionPayload();
  f.reads[0].resolve(original); await tick();
  f.node('connection-notice').hidden = false;
  const reconnecting = f.node('btn-reconnect').fire('click'); await tick();
  const activity = lifecycle.beginJobActivity('depth');
  try {
    f.reads[1].resolve(sessionPayload({ path: 'B.raw' })); await reconnecting;
    assert.equal(f.store.dataset, original.dataset); assert.equal(f.node('connection-notice').hidden, false);
    assert.notEqual(f.node('status-message').textContent, 'connection.restored');
    activity.finish('succeeded'); await tick();
    assert.equal(f.reads.length, 3);
    const latest = sessionPayload({ path: 'C.raw' }); f.reads[2].resolve(latest); await tick();
    assert.equal(f.store.dataset, latest.dataset); assert.equal(f.store.sessionSynchronized, true);
    assert.equal(f.api.annotated, 0);
  } finally { activity.close(); f.events.get('pagehide')(); }
});

test('the current local edit operation receipt does not invalidate an otherwise identical passive snapshot', async () => {
  const f = await fixture();
  const annotation = { generation: 2, peaks: [], edit_state: { revision: 'edited-3' } };
  const payload = sessionPayload({ annotation }); f.reads[0].resolve(payload); await tick();
  const local = { ...annotation, operation: { action: 'rename' } };
  f.store.set({ annotation: local, selectedPeaks: [{ mass: 12 }], volume: { complete: true } });
  const revision = f.store.datasetRevision, selected = f.store.selectedPeaks, volume = f.store.volume;
  const refresh = f.events.get('focus')(); await tick(); f.reads[1].resolve(payload); await refresh;
  assert.equal(f.store.annotation, local); assert.equal(f.store.selectedPeaks, selected); assert.equal(f.store.volume, volume);
  assert.equal(f.store.datasetRevision, revision);
});

test('same dataset identity with an actual new peak edit revision invalidates stale scientific selections', async () => {
  const f = await fixture();
  f.reads[0].resolve(sessionPayload({ annotation: { generation: 2, edit_state: { revision: 'edited-1' } } })); await tick();
  f.store.set({ selectedPeaks: [{ mass: 12 }], report: { old: true }, volume: { old: true } });
  const refresh = f.events.get('focus')(); await tick();
  f.reads[1].resolve(sessionPayload({ annotation: { generation: 2, edit_state: { revision: 'edited-2' } } })); await refresh;
  assert.equal(f.store.annotation.edit_state.revision, 'edited-2'); assert.deepEqual(f.store.selectedPeaks, []);
  assert.equal(f.store.report, null); assert.equal(f.store.volume, null); assert.equal(f.api.annotated, 0);
});

for (const trigger of ['focus', 'reconnect']) {
  for (const failure of [false, true]) {
    test(`a late ${trigger} ${failure ? 'failure' : 'snapshot'} cannot undo a completed peak edit`, async () => {
      const f = await fixture();
      const old = sessionPayload({ annotation: { generation: 2, peaks: [{ label: 'old' }],
        edit_state: { revision: 'before-edit' } } });
      f.reads[0].resolve(old); await tick();
      const pending = trigger === 'focus' ? f.events.get('focus')() : f.node('btn-reconnect').fire('click');
      await tick();
      const edited = { generation: 2, peaks: [{ label: 'user saved label' }],
        edit_state: { revision: 'after-edit' }, operation: { action: 'rename' } };
      const selected = edited.peaks;
      f.store.set({ annotation: edited, selectedPeaks: selected, selectedPeak: selected[0] });
      const revision = f.store.datasetRevision;
      if (failure) f.reads[1].reject(new Error('superseded connection failure'));
      else f.reads[1].resolve(old);
      await pending; await tick();
      assert.equal(f.store.annotation, edited); assert.equal(f.store.selectedPeaks, selected);
      assert.equal(f.store.selectedPeak, selected[0]); assert.equal(f.store.datasetRevision, revision);
      assert.equal(f.store.sessionSynchronized, true);
      assert.doesNotMatch(f.node('status-message').textContent, /superseded connection failure/);
      assert.notEqual(f.node('status-message').textContent, 'connection.restored');
      assert.equal(f.reads.length, 3, 'one fresh read follows the superseded snapshot');
      const { operation, ...published } = edited;
      f.reads[2].resolve(sessionPayload({ annotation: published })); await tick();
      assert.equal(f.store.annotation, edited); assert.equal(f.store.selectedPeaks, selected);
      assert.equal(f.store.selectedPeak, selected[0]); assert.equal(f.store.datasetRevision, revision);
      assert.equal(f.reads.length, 3); assert.equal(f.api.annotated, 0);
      f.events.get('pagehide')();
    });
  }
}

for (const terminal of [{ status: 'failed', error: 'file load failed' }, { status: 'succeeded', result: { stale: true } }]) {
  test(`an explicit Open ending ${terminal.error ? 'failed' : 'stale'} cannot analyze the previous unannotated RAW`, async () => {
    const f = await fixture(); const previous = sessionPayload();
    f.reads[0].resolve(previous); await tick();
    const opening = f.open('B.raw'); await tick(); f.posts[0].resolve({ job_id: 'open' }); await tick();
    f.watchers[0].resolve(terminal); await tick(); f.reads[1].resolve(previous); await opening;
    assert.equal(f.store.dataset, previous.dataset); assert.equal(f.api.annotated, 0);
    assert.equal(f.node('toast-root').children.filter((el) => el.className === 'toast ok').length, 0);
    assert.match(f.node('status-message').textContent, terminal.error ? /file load failed/ : /job.cancelled/);
  });
}
