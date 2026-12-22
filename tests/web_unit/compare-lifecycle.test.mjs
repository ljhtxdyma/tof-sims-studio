import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';

import { Element } from './async-test-dom.mjs';

const flush = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
};
const CONTEXT = {
  ions: [{ label: 'PO2', mass: 78.96, dlo: 0.05, dhi: 0.05 }],
  default_ions: ['PO2'],
};
const resultPayload = (tag) => ({
  result_id: `res-${tag}`,
  ions: [{ label: 'PO2', mass: 78.96 }],
  samples: [{
    name: `sample-${tag}`, path: 'a.raw', n_cycles: 3, totals: { PO2: 6 },
    calibration: { rms_residual_ppm: 80, n_fit_peaks: 9, slope: 1, intercept: 2 },
    series: { PO2: [1, 2, 3] }, fractions: { PO2: [1 / 6, 2 / 6, 3 / 6] },
  }],
  warnings: [],
  method: { calibration: 'self' },
});

// The real view module runs; only transport and translation are replaced.
// watchJob mirrors job-watch.js: caller abort rejects the wait, it does not
// reach the server job, which keeps running exactly as in the browser.
async function fixture() {
  const contexts = [], submissions = [], watches = [], results = [], cancelled = [];
  // Translations a test may switch while the view is unmounted, as the shell
  // does on a language change.
  const strings = {};
  let cancelFailure = null;
  const api = {
    comparisonContext() { const gate = deferred(); contexts.push(gate); return gate.promise; },
    compareSamples(body) { const gate = deferred(); submissions.push({ body, ...gate }); return gate.promise; },
    watchJob(id, { signal, onProgress }) {
      return new Promise((resolve, reject) => {
        const fail = () => reject(new DOMException('Aborted', 'AbortError'));
        if (signal.aborted) { fail(); return; }
        watches.push({ id, onProgress, signal, resolve, reject });
        signal.addEventListener('abort', fail, { once: true });
      });
    },
    comparisonResult(id) { const gate = deferred(); results.push({ id, ...gate }); return gate.promise; },
    comparisonCsvUrl: (id) => `/api/comparison/export.csv?result_id=${id}`,
    async cancelJob(id) { cancelled.push(id); if (cancelFailure) throw cancelFailure; },
  };
  const context = vm.createContext({
    AbortController, console, window: {}, document: { createElement: (tag) => new Element(tag) },
  });
  const mocks = { '../api.js': { api }, '../i18n.js': { t: (key) => strings[key] ?? key } };
  const module = new vm.SourceTextModule(
    await readFile(new URL('../../tof_sims_studio/web/js/views/compare.js', import.meta.url), 'utf8'),
    { context },
  );
  await module.link((specifier) => {
    const exports = mocks[specifier]; assert.ok(exports, `Unexpected import: ${specifier}`);
    return new vm.SyntheticModule(Object.keys(exports), function () {
      for (const [key, value] of Object.entries(exports)) this.setExport(key, value);
    }, { context });
  });
  await module.evaluate();
  const container = new Element();
  module.namespace.mount(container);
  contexts[0].resolve(CONTEXT); await flush();
  return {
    submissions, watches, results, cancelled, container, view: module.namespace, strings,
    failCancel(error) { cancelFailure = error; },
    el: (selector) => container.querySelector(selector),
    // Same unmount + host clear + mount sequence the shell runs for a tab switch.
    remount() { this.view.unmount(); container.innerHTML = ''; this.view.mount(container); },
    // Returns the click's own promise, which settles when this run ends.
    start(paths = ['a.raw', 'b.raw']) {
      this.el('#compare-paths').value = paths.join('\n');
      return this.el('#compare-run').fire('click');
    },
    async answer(index, job, result = `res-${job}`) {
      submissions[index].resolve({ job_id: job, result_id: result }); await flush();
      return watches.at(-1);
    },
    async complete(tag) {
      watches.at(-1).resolve({ status: 'succeeded' }); await flush();
      results.at(-1).resolve(resultPayload(tag)); await flush();
    },
  };
}

test('a running comparison survives a tab switch: adopted again, cancellable, never resubmitted', async () => {
  const f = await fixture();
  const running = f.start(); await flush();
  await f.answer(0, 'job-1');
  const firstWatch = f.watches[0];
  assert.equal(firstWatch.id, 'job-1');

  f.remount(); await flush();
  assert.equal(f.submissions.length, 1, 'returning to the tab must not start a second server job');
  assert.equal(firstWatch.signal.aborted, true);
  assert.equal(f.watches.length, 2, 'the same server job is watched again');
  assert.equal(f.watches[1].id, 'job-1');
  assert.equal(f.el('#compare-run').disabled, true);
  assert.equal(f.el('#compare-cancel').hidden, false);

  f.watches[1].onProgress({ progress: 0.4 });
  assert.equal(f.el('#compare-status').textContent, 'compare.running 40%');
  await f.el('#compare-cancel').fire('click');
  assert.deepEqual(f.cancelled, ['job-1']);
  f.watches[1].resolve({ status: 'cancelled' }); await running; await flush();
  assert.equal(f.el('#compare-status').textContent, 'compare.cancelled');
  assert.equal(f.el('#compare-run').disabled, false);
  assert.equal(f.el('#compare-cancel').hidden, true);
  f.view.unmount();
});

test('a comparison finishing while the tab is hidden replaces the older result on return', async () => {
  const f = await fixture();
  const first = f.start(); await flush(); await f.answer(0, 'job-1', 'res-old'); await f.complete('old'); await first;
  assert.match(f.el('#compare-table').textContent, /sample-old/);

  const second = f.start(); await flush();
  await f.answer(1, 'job-2', 'res-new');
  f.remount(); await flush();
  await f.complete('new'); await second;
  assert.equal(f.results.at(-1).id, 'res-new', 'the result is read by its own id, not as "latest"');
  assert.match(f.el('#compare-table').textContent, /sample-new/);
  assert.doesNotMatch(f.el('#compare-table').textContent, /sample-old/);
  assert.equal(f.el('#compare-export').href, '/api/comparison/export.csv?result_id=res-new');
  assert.equal(f.el('#compare-run').disabled, false);
  f.view.unmount();
});

test('repeated tab switches keep one server job and abort every stale wait', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1');
  for (let index = 0; index < 3; index++) { f.remount(); await flush(); }
  assert.equal(f.submissions.length, 1);
  assert.equal(f.watches.length, 4);
  assert.deepEqual([...new Set(f.watches.map((watch) => watch.id))], ['job-1']);
  assert.deepEqual(f.watches.slice(0, 3).map((watch) => watch.signal.aborted), [true, true, true]);
  assert.equal(f.watches[3].signal.aborted, false);

  f.view.unmount();
  assert.equal(f.watches[3].signal.aborted, true);
  f.remount(); await flush();
  assert.equal(f.watches[4].id, 'job-1', 'coming back still adopts the running job');
  await f.complete('late'); await running;
  assert.match(f.el('#compare-table').textContent, /sample-late/);
  f.view.unmount();
});

test('leaving while the submission is still in flight adopts the server job as soon as its id arrives', async () => {
  const f = await fixture();
  const running = f.start(); await flush();
  f.remount(); await flush();
  assert.equal(f.el('#compare-run').disabled, true, 'the view is mounted while its submission is still pending');
  await f.answer(0, 'job-1');
  assert.equal(f.submissions.length, 1);
  assert.equal(f.watches.length, 1, 'the mounted view adopts the job without another tab switch');
  assert.equal(f.watches[0].id, 'job-1');
  assert.equal(f.el('#compare-cancel').hidden, false);
  await f.complete('adopted'); await running;
  assert.match(f.el('#compare-table').textContent, /sample-adopted/);
  assert.equal(f.el('#compare-run').disabled, false);
  f.view.unmount();
});

test('a submission that fails while the tab is hidden releases the form for the next run', async () => {
  const f = await fixture();
  const running = f.start(); await flush();
  f.remount(); await flush();
  f.submissions[0].reject(new Error('File not found: b.raw')); await running; await flush();
  assert.equal(f.el('#compare-run').disabled, false);
  const retry = f.start(); await flush();
  assert.equal(f.submissions.length, 2, 'Run must not be silently ignored after the failed submission');
  await f.answer(1, 'job-2');
  assert.equal(f.watches.at(-1).id, 'job-2');
  f.watches.at(-1).resolve({ status: 'cancelled' }); await retry; await flush();
  f.view.unmount();
});

test('a job the server no longer knows releases the form and reports the error', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1');
  f.remount(); await flush();
  f.watches[1].reject(new Error('Unknown job')); await running; await flush();
  assert.equal(f.el('#compare-run').disabled, false);
  assert.equal(f.el('#compare-cancel').hidden, true);
  assert.equal(f.el('#compare-error').hidden, false);
  assert.equal(f.el('#compare-error').textContent, 'Unknown job');

  const retry = f.start(); await flush();
  assert.equal(f.submissions.length, 2, 'Run starts a fresh job instead of re-attaching to the dead one');
  await f.answer(1, 'job-2');
  assert.equal(f.watches.at(-1).id, 'job-2');
  assert.equal(f.el('#compare-error').hidden, true);
  f.watches.at(-1).resolve({ status: 'cancelled' }); await retry; await flush();
  f.view.unmount();
});

test('a failed comparison after a tab switch shows the server error and allows a new run', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1');
  f.remount(); await flush();
  f.watches[1].resolve({ status: 'failed', error: 'calibration failed' }); await running; await flush();
  assert.equal(f.el('#compare-error').textContent, 'calibration failed');
  assert.equal(f.el('#compare-run').disabled, false);
  f.view.unmount();
});

test('a result read that answers after unmount does not strip the ids the next adoption needs', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1', 'res-1');
  f.watches[0].resolve({ status: 'succeeded' }); await flush();
  const firstRead = f.results.at(-1);
  assert.equal(firstRead.id, 'res-1');
  f.remount(); await flush();
  // The old read finishes although its view is gone: a transport may answer
  // before it sees the abort. The stale run must not touch the shared state.
  firstRead.resolve(resultPayload('stale')); await flush();
  f.watches[1].resolve({ status: 'succeeded' }); await flush();
  assert.equal(f.results.at(-1).id, 'res-1', 'the adoption reads by its own id, never as "latest"');
  f.results.at(-1).resolve(resultPayload('adopted')); await running; await flush();
  assert.match(f.el('#compare-table').textContent, /sample-adopted/);
  assert.equal(f.el('#compare-run').disabled, false);
  f.view.unmount();
});

test('a submission that fails while the tab is hidden reports the error on return', async () => {
  const f = await fixture();
  const running = f.start(); await flush();
  f.view.unmount(); // gone when the submission fails
  f.submissions[0].reject(new Error('File not found: b.raw')); await running; await flush();
  f.view.mount(f.container); await flush();
  assert.equal(f.el('#compare-run').disabled, false);
  assert.equal(f.el('#compare-error').hidden, false);
  assert.equal(f.el('#compare-error').textContent, 'File not found: b.raw');
  assert.equal(f.el('#compare-status').textContent, '', 'a failed run is no longer "running"');
  f.view.unmount();
});

test('returning while the submission is still in flight shows it as running, with no job to cancel yet', async () => {
  const f = await fixture();
  const running = f.start(); await flush();
  f.remount(); await flush();
  assert.equal(f.el('#compare-status').textContent, 'compare.running');
  assert.equal(f.el('#compare-cancel').hidden, true, 'there is no job id to cancel yet');
  await f.answer(0, 'job-1');
  assert.equal(f.el('#compare-cancel').hidden, false, 'the job can be cancelled as soon as its id is known');
  f.watches.at(-1).resolve({ status: 'cancelled' }); await running; await flush();
  f.view.unmount();
});

test('a completed run keeps its status across a tab switch', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1'); await f.complete('done'); await running;
  assert.equal(f.el('#compare-status').textContent, 'compare.done');
  f.remount(); await flush();
  assert.equal(f.el('#compare-status').textContent, 'compare.done');
  assert.equal(f.el('#compare-run').disabled, false);
  f.view.unmount();
});

test('Cancel stays hidden until the server has accepted the job', async () => {
  const f = await fixture();
  const running = f.start(); await flush();
  assert.equal(f.el('#compare-run').disabled, true);
  assert.equal(f.el('#compare-cancel').hidden, true, 'the submission has no job to cancel yet');
  await f.answer(0, 'job-1');
  assert.equal(f.el('#compare-cancel').hidden, false, 'the job can be cancelled as soon as its id is known');
  f.watches.at(-1).resolve({ status: 'cancelled' }); await running; await flush();
  assert.equal(f.el('#compare-cancel').hidden, true);
  f.view.unmount();
});

test('a result read that answers after unmount is not left behind by an adoption that fails', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1', 'res-1');
  f.watches[0].resolve({ status: 'succeeded' }); await flush();
  const lateRead = f.results.at(-1);
  f.remount(); await flush();
  lateRead.resolve(resultPayload('stale')); await flush();
  // The server forgot the job meanwhile (e.g. it was restarted).
  f.watches[1].reject(new Error('Unknown job')); await running; await flush();
  assert.equal(f.el('#compare-error').textContent, 'Unknown job');
  assert.equal(f.el('#compare-run').disabled, false);
  f.remount(); await flush();
  assert.equal(f.el('#compare-error').textContent, 'Unknown job');
  assert.equal(f.el('#compare-table').textContent, '', 'the abandoned read left no result behind');
  f.view.unmount();
});

test('the status and the error are shown in the current language after a language switch', async () => {
  // The shell re-mounts the view when the language changes.
  const done = await fixture();
  const running = done.start(); await flush(); await done.answer(0, 'job-1'); await done.complete('done'); await running;
  done.strings['compare.done'] = 'Done';
  done.remount(); await flush();
  assert.equal(done.el('#compare-status').textContent, 'Done');
  done.view.unmount();

  const failed = await fixture();
  const failing = failed.start(); await flush(); await failed.answer(0, 'job-1');
  // The server named no reason: the text is the UI's own and has to translate.
  failed.watches.at(-1).resolve({ status: 'failed' }); await failing; await flush();
  assert.equal(failed.el('#compare-error').textContent, 'compare.failed');
  failed.strings['compare.failed'] = 'Comparison failed';
  failed.remount(); await flush();
  assert.equal(failed.el('#compare-error').textContent, 'Comparison failed');
  failed.view.unmount();

  const invalid = await fixture();
  invalid.el('#compare-paths').value = 'only-one.raw';
  await invalid.el('#compare-run').fire('click');
  const key = invalid.el('#compare-error').textContent;
  invalid.strings[key] = 'Two paths needed';
  invalid.remount(); await flush();
  assert.equal(invalid.el('#compare-error').textContent, 'Two paths needed');
  invalid.view.unmount();
});

test('a failed cancel request does not leave its error behind once the run ends', async () => {
  const f = await fixture();
  f.failCancel(new Error('job vanished'));
  const running = f.start(); await flush(); await f.answer(0, 'job-1');
  await f.el('#compare-cancel').fire('click');
  assert.equal(f.el('#compare-error').textContent, 'job vanished');
  await f.complete('done'); await running;
  assert.equal(f.el('#compare-status').textContent, 'compare.done');
  assert.equal(f.el('#compare-error').hidden, true, 'the cancel error no longer applies to a finished run');
  f.view.unmount();
});

test('a failure that is not an Error still ends the run with the generic message', async () => {
  // A rejection may carry anything. The run must not stay "running" because
  // the handler itself failed on a value that has no properties.
  const f = await fixture();
  const running = f.start(); await flush();
  f.submissions[0].reject(null);
  await running; await flush();
  assert.equal(f.el('#compare-run').disabled, false);
  assert.equal(f.el('#compare-status').textContent, '');
  assert.equal(f.el('#compare-error').textContent, 'compare.failed');
  f.view.unmount();
});

test('markup in the count fields of a result is rendered as text', async () => {
  const f = await fixture();
  const running = f.start(); await flush(); await f.answer(0, 'job-1');
  f.watches.at(-1).resolve({ status: 'succeeded' }); await flush();
  const payload = resultPayload('counts');
  payload.samples[0].n_cycles = '<b>3</b>';
  payload.samples[0].calibration.n_fit_peaks = '<i>9</i>';
  f.results.at(-1).resolve(payload); await running; await flush();
  assert.doesNotMatch(f.el('#compare-table').innerHTML, /<[bi]>/);
  assert.match(f.el('#compare-table').innerHTML, /&lt;b&gt;3&lt;\/b&gt;/);
  f.view.unmount();
});
