import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import * as lifecycle from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
function observe() { let snapshot; const off = lifecycle.subscribeJobActivity((value) => { snapshot = value; }); return { get snapshot() { return snapshot; }, off }; }

test('activity is immediate, concurrent, bounded and immune to observer errors', () => {
  const observed = observe(), bad = lifecycle.subscribeJobActivity(() => { throw Error('presentation'); });
  const a = lifecycle.beginJobActivity('depth'), b = lifecycle.beginJobActivity('volume');
  assert.equal(observed.snapshot.find((r) => r.id === a.id).status, 'submitting');
  a.update({ progress: 1, message: 'Done' });
  assert.equal(observed.snapshot.find((r) => r.id === a.id).status, 'running');
  assert.equal(observed.snapshot.find((r) => r.id === b.id).progress, null);
  a.finish({ status: 'succeeded' }); a.update({ progress: .2 });
  assert.equal(observed.snapshot.find((r) => r.id === a.id).status, 'succeeded');
  for (let i = 0; i < 8; i++) lifecycle.beginJobActivity('image').finish('succeeded');
  assert.equal(observed.snapshot.filter((r) => r.finishedAt !== null).length, 4);
  assert.ok(observed.snapshot.find((r) => r.id === b.id));
  b.close(); observed.snapshot.forEach((r) => r.dismiss()); bad(); observed.off();
});

test('pending POST scope abort removes activity and cancels the eventual server id', async () => {
  const observed = observe(), scope = new lifecycle.RequestScope(), gate = deferred(), cancelled = [];
  const promise = lifecycle.scopedJob({ cancelJob: async (id) => cancelled.push(id) }, () => gate.promise, scope.capture());
  assert.equal(observed.snapshot.at(-1).status, 'submitting');
  const id = observed.snapshot.at(-1).id; scope.dispose();
  assert.ok(!observed.snapshot.some((r) => r.id === id));
  gate.resolve({ job_id: 'late' }); assert.equal(await promise, null);
  assert.deepEqual(cancelled, ['late']); observed.off();
});

test('payload owner stays running after 100% and finishes only after download/render', async () => {
  const observed = observe(), scope = new lifecycle.RequestScope(), payload = deferred();
  const promise = lifecycle.withJobActivity('volume', scope.capture(), async (activity) => {
    await lifecycle.scopedJob({ watchJob: async (id, { onProgress }) => {
      onProgress({ progress: 1 }); return { status: 'succeeded' };
    } }, async () => ({ job_id: 'volume' }), scope.capture(), null, { activity });
    await payload.promise;
  });
  await tick(); const id = observed.snapshot.at(-1).id;
  assert.equal(observed.snapshot.at(-1).status, 'running');
  payload.resolve(); await promise;
  assert.equal(observed.snapshot.find((r) => r.id === id).status, 'succeeded');
  observed.snapshot.forEach((r) => r.dismiss()); observed.off();
});

test('watch failure and payload failure remain failures, never a finally success', async () => {
  const observed = observe(), scope = new lifecycle.RequestScope();
  await lifecycle.withJobActivity('depth', scope.capture(), (activity) => lifecycle.scopedJob({
    watchJob: async () => ({ status: 'failed', error: 'bad count stream' }),
  }, async () => ({ job_id: 'depth' }), scope.capture(), null, { activity }));
  assert.equal(observed.snapshot.at(-1).status, 'failed');
  await assert.rejects(lifecycle.withJobActivity('image', scope.capture(), async () => { throw Error('download failed'); }));
  assert.equal(observed.snapshot.at(-1).error, 'download failed');
  observed.snapshot.forEach((r) => r.dismiss()); observed.off();
});

test('cancellation action is idempotent and rejection becomes visible failure', async () => {
  const observed = observe(); let count = 0;
  const activity = lifecycle.beginJobActivity('open', { cancel: async () => { count++; throw Error('server unreachable'); } });
  const cancel = observed.snapshot.find((r) => r.id === activity.id).cancel;
  await Promise.all([cancel(), cancel()]);
  assert.equal(count, 1); assert.equal(observed.snapshot.at(-1).status, 'failed');
  activity.close(); observed.off();
});

test('server cancellation failure survives the local watcher abort, including a pending POST', async () => {
  for (const pendingPost of [false, true]) {
    const observed = observe(), post = deferred();
    const controller = new lifecycle.JobController({ store: { set() {} }, api: {
      cancelJob: async () => { throw Error('Cancellation did not reach server'); },
      watchJob: (id, { signal }) => new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
      }),
    } });
    const running = controller.run('report', () => post.promise);
    if (!pendingPost) { post.resolve({ job_id: 'report' }); await tick(); }
    const record = observed.snapshot.at(-1);
    await record.cancel();
    if (pendingPost) post.resolve({ job_id: 'report' });
    await running;
    const result = observed.snapshot.find((item) => item.id === record.id);
    assert.equal(result.status, 'failed');
    assert.match(result.error, /did not reach server/);
    assert.equal(controller.active, null);
    result.dismiss(); observed.off();
  }
});

async function feedbackFixture() {
  Element.prototype.setAttribute = function (key, value) { this.attrs[key] = value; };
  Element.prototype.removeAttribute = function (key) { delete this.attrs[key]; };
  let notify, removed = false, clock = 2000; const timers = new Map(); let sequence = 0;
  const context = vm.createContext({ document: { createElement: (tag) => new Element(tag) }, Date,
    setInterval: (fn) => { timers.set(++sequence, fn); return sequence; }, clearInterval: (id) => timers.delete(id) });
  const mod = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/job-feedback.js', import.meta.url), 'utf8'), { context });
  const mocks = { '../async-state.js': lifecycle, '../i18n.js': { t: (key) => key } };
  await mod.link((path) => new vm.SyntheticModule(Object.keys(mocks[path]), function () {
    for (const [key, value] of Object.entries(mocks[path])) this.setExport(key, value);
  }, { context })); await mod.evaluate();
  const host = new Element();
  const mounted = mod.namespace.mountJobFeedback(host, { subscribe: (fn) => { notify = fn; fn([]); return () => { removed = true; }; }, now: () => clock });
  return { host, mounted, timers, notify: (records) => notify(records), get removed() { return removed; }, advance() { clock += 1000; timers.forEach((fn) => fn()); } };
}

test('banner keeps unknown percentage indeterminate, 100% finalizing, elapsed timer quiet and disposed', async () => {
  const f = await feedbackFixture();
  const record = { id: 'x', kind: 'volume', status: 'submitting', progress: null, startedAt: 0, finishedAt: null };
  f.notify([record]);
  assert.match(f.host.textContent, /activity.submitting/);
  assert.equal(f.host.querySelector('.activity-track').attrs['aria-valuenow'], undefined);
  assert.equal(f.timers.size, 1);
  f.advance(); assert.match(f.host.querySelector('.activity-time').textContent, /0:03/);
  f.notify([{ ...record, status: 'running', progress: 1 }]);
  assert.match(f.host.textContent, /activity.finalizing/);
  assert.match(f.host.querySelector('.activity-time').textContent, /100%/);
  f.notify([{ ...record, status: 'succeeded', progress: 1, finishedAt: 4000 }]);
  assert.equal(f.timers.size, 0); assert.equal(f.host.querySelector('.activity-track').hidden, true);
  f.mounted.dispose(); assert.equal(f.removed, true); assert.equal(f.host.hidden, true);
});

test('banner shows every active task without raw HTML, and dismisses completed history together', async () => {
  const f = await feedbackFixture(); let dismissed = 0;
  const records = ['a', 'b'].map((id) => ({ id, kind: 'image', status: 'running', message: '<script>bad</script>', startedAt: 0, finishedAt: null, dismiss: () => dismissed++ }));
  f.notify(records); assert.equal(f.host.children.length, 2);
  assert.equal(f.host.querySelector('.activity-detail').textContent, '<script>bad</script>');
  assert.equal(f.host.querySelector('script'), null);
  f.notify(records.map((r) => ({ ...r, status: 'succeeded', finishedAt: 2000 })));
  assert.equal(f.host.children.length, 1);
  f.host.querySelector('.activity-action').onclick(); assert.equal(dismissed, 2);
  f.mounted.dispose();
});

test('failed activity without a server error shows a failure fallback instead of a returned-result note', async () => {
  const f = await feedbackFixture();
  for (const error of ['', undefined]) {
    f.notify([{ id: 'failed', kind: 'volume', status: 'failed', error, progress: 1, startedAt: 0, finishedAt: 2000 }]);
    assert.match(f.host.querySelector('.activity-title').textContent, /activity.failed/);
    assert.equal(f.host.querySelector('.activity-detail').textContent, 'job.failed');
    assert.equal(f.host.querySelector('.activity-track').hidden, true);
    assert.equal(f.timers.size, 0);
  }
  f.notify([{ id: 'failed', kind: 'volume', status: 'failed', error: 'payload unavailable', startedAt: 0, finishedAt: 2000 }]);
  assert.equal(f.host.querySelector('.activity-detail').textContent, 'payload unavailable');
  f.mounted.dispose();
});

test('successful volume activity describes prepared data while other success and cancellation notes retain their meaning', async () => {
  const f = await feedbackFixture();
  const record = { id: 'prepared', kind: 'volume', status: 'succeeded', progress: 1, startedAt: 0, finishedAt: 2000 };
  f.notify([record]);
  assert.equal(f.host.querySelector('.activity-detail').textContent, 'activity.volume.ready.note');
  f.notify([{ ...record, kind: 'image' }]);
  assert.equal(f.host.querySelector('.activity-detail').textContent, 'activity.result.note');
  f.notify([{ ...record, status: 'cancelled' }]);
  assert.equal(f.host.querySelector('.activity-detail').textContent, 'activity.cancel.note');
  f.mounted.dispose();
});
