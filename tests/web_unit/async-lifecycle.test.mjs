import test from 'node:test';
import assert from 'node:assert/strict';
import { RequestScope, JobController, LatestIntent, scopedJob } from '../../tof_sims_studio/web/js/async-state.js';
import { watchJob } from '../../tof_sims_studio/web/js/job-watch.js';
import { readArray, safeRead, safeWrite } from '../../tof_sims_studio/web/js/storage.js';

const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const tick = () => new Promise((resolve) => setImmediate(resolve));
const waitUntil = async (predicate) => {
  for (let i = 0; i < 100 && !predicate(); i++) await new Promise((r) => setTimeout(r, 2));
  assert.ok(predicate(), 'condition must become true');
};

test('request ownership rejects replaced dataset, newer request, and unmount', () => {
  let dataset = { id: 1 };
  const scope = new RequestScope(() => dataset);
  const first = scope.capture();
  assert.ok(first.current());
  dataset = { id: 2 };
  assert.equal(first.current(), false);
  const second = scope.capture();
  const third = scope.renew();
  assert.equal(second.current(), false);
  assert.equal(second.signal.aborted, true);
  scope.dispose();
  assert.equal(third.current(), false);
});

function jobsFixture() {
  const created = deferred(), watched = deferred(), errors = [], busy = [], progress = [], cancellations = [];
  const store = { set(patch) { Object.assign(this, patch); } };
  const api = {
    watchJob: async (_id, opts) => { api.options = opts; return watched.promise; },
    cancelJob: async (id) => { cancellations.push(id); },
  };
  const controller = new JobController({ api, store, onError: (e) => errors.push(e), onBusy: (v) => busy.push(v), onProgress: (v) => progress.push(v) });
  return { created, watched, store, api, controller, busy, errors, progress, cancellations };
}

test('job reservation prevents concurrent POST before the first id is known', async () => {
  const f = jobsFixture(); let secondSubmitted = false;
  const one = f.controller.run('open', () => f.created.promise);
  assert.equal(f.store.activeJob.kind, 'open');
  assert.equal(f.store.activeJob.id, null);
  assert.equal(await f.controller.run('report', () => { secondSubmitted = true; }), null);
  assert.equal(secondSubmitted, false);
  f.created.resolve({ job_id: 'first' }); await tick();
  f.watched.resolve({ status: 'succeeded', result: 1 });
  assert.equal((await one).result, 1);
  assert.equal(f.store.activeJob, null);
  assert.deepEqual(f.busy, [true, false]);
});

test('create failure and watcher exception both release reservation and spinner', async () => {
  const f = jobsFixture();
  await f.controller.run('open', async () => { throw new Error('creation failed'); });
  assert.equal(f.controller.active, null);
  assert.equal(f.errors[0].message, 'creation failed');
  const second = f.controller.run('report', async () => ({ job_id: 'second' }));
  await tick(); f.watched.reject(new Error('offline'));
  assert.equal(await second, null);
  assert.equal(f.store.activeJob, null);
  assert.deepEqual(f.busy, [true, false, true, false]);
});

test('cancel during pending POST cancels returned id without watching/publishing it', async () => {
  const f = jobsFixture();
  const run = f.controller.run('open', () => f.created.promise);
  await f.controller.cancel();
  f.created.resolve({ job_id: 'late-id' });
  assert.equal(await run, null);
  assert.deepEqual(f.cancellations, ['late-id']);
  assert.equal(f.api.options, undefined);
  assert.equal(f.store.activeJob, null);
});

test('cancel while watching suppresses progress and late successful result', async () => {
  const f = jobsFixture();
  const run = f.controller.run('open', async () => ({ job_id: 'one' }));
  await tick(); await f.controller.cancel();
  f.api.options.onProgress({ progress: 1 });
  f.watched.resolve({ status: 'succeeded' });
  assert.equal(await run, null);
  assert.deepEqual(f.progress, []);
  assert.equal(f.api.options.signal.aborted, true);
});

test('latest open queue coalesces intermediate requests and sends latest last', async () => {
  const latest = new LatestIntent(); const gate = deferred(); const submitted = [], committed = [];
  const first = latest.run(async (current) => { submitted.push('A'); await gate.promise; if (current()) committed.push('A'); });
  await tick();
  const second = latest.run(async () => submitted.push('B'));
  const third = latest.run(async (current) => { submitted.push('C'); if (current()) committed.push('C'); });
  gate.resolve(); await Promise.all([first, second, third]);
  assert.deepEqual(submitted, ['A', 'C']);
  assert.deepEqual(committed, ['C']);
});

test('scoped job created after unmount is cancelled and never watched', async () => {
  const scope = new RequestScope(); const create = deferred(); const cancelled = [];
  const api = { cancelJob: async (id) => cancelled.push(id), watchJob: () => assert.fail('stale job watched') };
  const running = scopedJob(api, () => create.promise, scope.capture());
  scope.dispose(); create.resolve({ job_id: 'late' });
  assert.equal(await running, null);
  assert.deepEqual(cancelled, ['late']);
});

test('job polling retries transient failure then resolves terminal record directly', async () => {
  let calls = 0; const progress = [];
  const result = await watchJob('id', {
    EventSourceImpl: null, pollMs: 1, retryMs: 1,
    readJob: async () => {
      calls++;
      if (calls === 1) throw new Error('network');
      if (calls === 2) return { status: 'queued', progress: 0.1 };
      return { status: 'succeeded', result: { value: 7 } };
    }, onProgress: (p) => progress.push(p),
  });
  assert.equal(calls, 3); assert.equal(result.result.value, 7); assert.equal(progress.length, 1);
});

test('job polling is bounded after repeated errors and stops all timers', async () => {
  let calls = 0;
  await assert.rejects(watchJob('id', {
    EventSourceImpl: null, retryMs: 1, maxFailures: 3,
    readJob: async () => { calls++; throw new Error('offline'); },
  }), /offline/);
  assert.equal(calls, 3);
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(calls, 3);
});

test('hung status request times out even if the transport ignores abort', async () => {
  let calls = 0;
  await assert.rejects(watchJob('id', {
    EventSourceImpl: null, retryMs: 1, requestTimeoutMs: 2, maxFailures: 2,
    readJob: () => { calls++; return new Promise(() => {}); },
  }), { code: 'job_timeout' });
  assert.equal(calls, 2);
});

test('silent SSE falls back to polling and closes its source', async () => {
  const sources = [];
  class Source { constructor() { sources.push(this); } close() { this.closed = true; } }
  const result = await watchJob('id', {
    EventSourceImpl: Source, streamTimeoutMs: 2,
    readJob: async () => ({ status: 'succeeded' }),
  });
  assert.equal(result.status, 'succeeded'); assert.ok(sources[0].closed);
});

test('SSE terminal event retries terminal-record HTTP errors instead of losing the result', async () => {
  let source, calls = 0;
  class Source { constructor() { source = this; } close() { this.closed = true; } }
  const result = watchJob('id', {
    EventSourceImpl: Source, retryMs: 1,
    readJob: async () => { if (++calls === 1) throw new Error('temporary'); return { status: 'succeeded', result: 9 }; },
  });
  source.onmessage({ data: JSON.stringify({ event: 'succeeded' }) });
  assert.equal((await result).result, 9); assert.equal(calls, 2);
});

test('watch abort closes SSE and rejects exactly once; no late events update progress', async () => {
  let source; const progress = []; const controller = new AbortController();
  class Source { constructor() { source = this; } close() { this.closed = true; } }
  const run = watchJob('id', { EventSourceImpl: Source, signal: controller.signal, readJob: () => assert.fail(), onProgress: (p) => progress.push(p) });
  controller.abort(); await assert.rejects(run, { name: 'AbortError' });
  source.onmessage({ data: '{"event":"progress","progress":1}' });
  source.onerror();
  assert.ok(source.closed); assert.deepEqual(progress, []);
});

test('watch abort cancels an active polling transport', async () => {
  let transportSignal; const controller = new AbortController();
  const run = watchJob('id', {
    EventSourceImpl: null, signal: controller.signal,
    readJob: (_id, { signal }) => { transportSignal = signal; return new Promise(() => {}); },
  });
  await waitUntil(() => transportSignal); controller.abort();
  await assert.rejects(run, { name: 'AbortError' }); assert.ok(transportSignal.aborted);
});

test('storage validates arrays and tolerates malformed, blocked, and missing storage', () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  try {
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => '{bad', setItem: () => { throw new Error('quota'); } } });
    assert.deepEqual(readArray('recent'), []); assert.doesNotThrow(() => safeWrite('recent', '[]'));
    globalThis.localStorage.getItem = () => '{"unexpected":true}'; assert.deepEqual(readArray('recent'), []);
    globalThis.localStorage.getItem = () => '["A",null,2,"B"]';
    assert.deepEqual(readArray('recent', (v) => typeof v === 'string'), ['A', 'B']);
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('SecurityError'); } });
    assert.equal(safeRead('recent', 'fallback'), 'fallback'); assert.doesNotThrow(() => safeWrite('k', 'v'));
  } finally {
    if (original) Object.defineProperty(globalThis, 'localStorage', original); else delete globalThis.localStorage;
  }
});

test('dataset transition atomically clears report, commands, selection and history before listeners run', async () => {
  const { store } = await import('../../tof_sims_studio/web/js/store.js');
  const previous = store.datasetRevision;
  store.set({ report: { path: 'old' }, gotoMass: 50, llmWindows: [{ lo: 1, hi: 2 }], peakHistory: [{ mass: 1 }], selectedPeak: { mass: 1 } });
  let seen;
  const off = store.on('dataset', () => { seen = { report: store.report, gotoMass: store.gotoMass, windows: store.llmWindows, history: store.peakHistory, peak: store.selectedPeak }; });
  store.set({ dataset: { name: 'B' } }); off();
  assert.deepEqual(seen, { report: null, gotoMass: null, windows: [], history: [], peak: null });
  assert.equal(store.datasetRevision, previous + 1);
});
