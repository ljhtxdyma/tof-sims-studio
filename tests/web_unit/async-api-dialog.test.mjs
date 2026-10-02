import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFile } from 'node:fs/promises';
import { RequestScope } from '../../tof_sims_studio/web/js/async-state.js';
import { Element } from './async-test-dom.mjs';

const tick = () => new Promise((r) => setImmediate(r));
async function moduleFrom(file, context, mocks) {
  const module = new vm.SourceTextModule(await readFile(new URL(`../../tof_sims_studio/web/js/${file}`, import.meta.url), 'utf8'), { context });
  await module.link((specifier) => {
    const exports = mocks[specifier]; assert.ok(exports, specifier);
    return new vm.SyntheticModule(Object.keys(exports), function () { for (const [k, v] of Object.entries(exports)) this.setExport(k, v); }, { context });
  });
  await module.evaluate(); return module.namespace;
}

async function apiFixture(fetch) {
  const timers = new Map(); let id = 0;
  const context = vm.createContext({
    fetch, AbortController, URLSearchParams,
    setTimeout: (fn) => { timers.set(++id, fn); return id; }, clearTimeout: (id) => timers.delete(id),
  });
  const { api } = await moduleFrom('api.js', context, {
    './job-watch.js': { watchJob() {} }, './i18n.js': { t: (key) => key },
  });
  return { api, timers };
}

test('API preserves request parameters, calibration payload and cancellation signal', async () => {
  const requests = [];
  const f = await apiFixture(async (url, options) => {
    requests.push({ url, options }); return { ok: true, text: async () => '{"ok":true}' };
  });
  const controller = new AbortController();
  await f.api.spectrum({ x0: 10, x1: 11, max_points: 50 }, { signal: controller.signal });
  assert.equal(requests[0].url, '/api/spectrum?x0=10&x1=11&max_points=50');
  const body = { generation: 2, references: [{ label: 'C+', observed_mass: 12.01, exact_mass: 12 }] };
  await f.api.applyCalibration(body, { signal: controller.signal });
  assert.equal(requests[1].url, '/api/calibration/apply');
  assert.equal(requests[1].options.method, 'POST');
  assert.deepEqual(JSON.parse(requests[1].options.body), body);
  assert.equal(f.timers.size, 0);
});

test('live session reads and result downloads never reuse the HTTP cache', async () => {
  const requests = [];
  const payload = { text: async () => 'mass,intensity\n12,3\n' };
  const f = await apiFixture(async (url, options) => {
    requests.push({ url, options });
    return { ok: true, text: async () => '{}', blob: async () => payload };
  });
  await f.api.dataset();
  await f.api.session();
  await f.api.peaks({ cache: 'force-cache' });
  await f.api.job('completed-job');
  assert.equal(await f.api.subspectrumDownload('2:7', 'csv'), payload);
  await f.api.annotate();
  assert.deepEqual(requests.map(({ options }) => options.cache), Array(6).fill('no-store'));
  assert.equal(requests.at(-1).options.method, 'POST');
  assert.equal(requests.at(-1).options.body, '{}');
  assert.equal(f.timers.size, 0);
});

test('annotation and report submissions retain the intended server and dataset identity', async () => {
  const requests = [];
  const f = await apiFixture(async (url, options) => {
    requests.push({ url, options });
    return { ok: true, text: async () => '{"job_id":"created"}' };
  });
  const expected = { expected_session_id: 'instance-a', expected_generation: 12,
    expected_source_path: 'E:\\Samples\\sample #1.raw', expected_peak_revision: null };
  await f.api.annotate(expected);
  await f.api.report(expected);
  assert.deepEqual(requests.map(({ url }) => url), ['/api/annotate', '/api/report']);
  for (const { options } of requests) {
    assert.deepEqual(JSON.parse(options.body), expected);
    assert.equal(options.method, 'POST');
    assert.equal(options.cache, 'no-store');
  }
  assert.equal(f.timers.size, 0);
});

test('API caller abort and transport timeout are distinct, and timers are cleaned up', async () => {
  const f = await apiFixture((_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
  }));
  const controller = new AbortController();
  const aborted = f.api.dataset({ signal: controller.signal }); controller.abort();
  await assert.rejects(aborted, { name: 'AbortError' }); assert.equal(f.timers.size, 0);
  const timedOut = f.api.dataset(); [...f.timers.values()][0]();
  await assert.rejects(timedOut, { code: 'request_timeout' }); assert.equal(f.timers.size, 0);
});

test('API timeout covers stalled response body, not just response headers', async () => {
  const f = await apiFixture(async (_url, { signal }) => ({
    ok: true, text: () => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
    }),
  }));
  const reading = f.api.dataset(); await tick(); [...f.timers.values()][0]();
  await assert.rejects(reading, { code: 'request_timeout' }); assert.equal(f.timers.size, 0);
});

test('API errors preserve HTTP status so absent annotations remain distinct from server failures', async () => {
  for (const status of [404, 500]) {
    const f = await apiFixture(async () => ({ ok: false, status, text: async () => '{"detail":"No annotation yet"}' }));
    await assert.rejects(f.api.peaks(), { status, message: 'No annotation yet' });
  }
});

test('structured scientific errors preserve actionable codes and readable messages', async () => {
  const f = await apiFixture(async () => ({ ok: false, status: 409,
    text: async () => JSON.stringify({ detail: { code: 'stale_result', message: 'Dataset changed' } }) }));
  await assert.rejects(f.api.subspectrumDownload('1:7', 'csv'), { status: 409, code: 'stale_result', message: 'Dataset changed' });
  assert.equal(f.timers.size, 0);
});

test('full spectrum exports are blobs with bounded body reads and exact result ids', async () => {
  let request;
  const blob = { text: async () => 'mass,intensity\n12,0.125\n' };
  const f = await apiFixture(async (url, options) => { request = { url, options }; return { ok: true, blob: async () => blob }; });
  assert.equal(await f.api.subspectrumDownload('2:7', 'csv'), blob);
  assert.equal(request.url, '/api/subspectra/export.csv?result_id=2%3A7');
  assert.equal(f.timers.size, 0);
  const stalled = await apiFixture(async (_url, { signal }) => ({ ok: true,
    blob: () => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))) }));
  const reading = stalled.api.subspectrumDownload('2:7', 'csv');
  await tick(); [...stalled.timers.values()][0]();
  await assert.rejects(reading, { code: 'request_timeout' });
});

async function dialogFixture() {
  const root = new Element(), requests = [];
  const document = {
    getElementById: () => root,
    createElement(tag) { const el = new Element(tag); el.closest = () => null; Object.defineProperty(el, 'isConnected', { get: () => root.children.includes(el) }); return el; },
  };
  const api = { fs: (path) => new Promise((resolve, reject) => requests.push({ path, resolve, reject })) };
  const view = await moduleFrom('components/open-dialog.js', vm.createContext({ document }), {
    '../api.js': { api }, '../i18n.js': { t: (key) => key }, '../store.js': { store: { recent: [] } }, '../async-state.js': { RequestScope },
  });
  view.showOpenDialog();
  return { root, overlay: root.children[0], requests, el: (s) => root.querySelector(s) };
}
test('file browser late directory reply cannot replace latest navigation', async () => {
  const f = await dialogFixture();
  f.requests[0].resolve({ path: '/', dirs: [{ name: 'A', path: '/A' }, { name: 'B', path: '/B' }], files: [] }); await tick();
  const rows = f.el('.fs-list').children;
  const a = rows[0].fire('click'), b = rows[1].fire('click');
  f.requests[2].resolve({ path: '/B', dirs: [], files: [] }); await b;
  f.requests[1].resolve({ path: '/A', dirs: [], files: [] }); await a;
  assert.equal(f.el('.fs-crumb').textContent, '/B');
});

test('file browser closing rejects late error and success updates', async () => {
  const f = await dialogFixture(); const crumb = f.el('.fs-crumb');
  await f.overlay.fire('click');
  f.requests[0].reject(new Error('late error')); await tick();
  assert.equal(f.root.children.length, 0); assert.equal(crumb.textContent, '');
});

test('API explains a fetch network failure while preserving HTTP errors and caller cancellation', async () => {
  const offline = await apiFixture(async () => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(offline.api.dataset(), { code: 'network_unavailable', message: 'error.network.unavailable' });
  assert.equal(offline.timers.size, 0);
  const server = await apiFixture(async () => ({ ok: false, status: 500, text: async () => '{"detail":"calibration failed"}' }));
  await assert.rejects(server.api.dataset(), { status: 500, message: 'calibration failed' });
  const abort = new AbortController(); abort.abort();
  const stopped = await apiFixture(async () => { throw new DOMException('Aborted', 'AbortError'); });
  await assert.rejects(stopped.api.dataset({ signal: abort.signal }), { name: 'AbortError' });
  assert.equal(stopped.timers.size, 0);
});

test('API classifies a response-body network drop for JSON and downloadable files', async () => {
  const drop = async () => { throw new TypeError('Failed to fetch'); };
  const f = await apiFixture(async () => ({ ok: true, text: drop, blob: drop }));
  await assert.rejects(f.api.dataset(), { code: 'network_unavailable', message: 'error.network.unavailable' });
  await assert.rejects(f.api.subspectrumDownload('1:7', 'csv'), { code: 'network_unavailable' });
  assert.equal(f.timers.size, 0);
  const controller = new AbortController();
  const stopped = await apiFixture(async () => ({ ok: true, text: async () => {
    controller.abort(); throw new DOMException('Aborted', 'AbortError');
  } }));
  await assert.rejects(stopped.api.dataset({ signal: controller.signal }), { name: 'AbortError' });
  assert.equal(stopped.timers.size, 0);
});
