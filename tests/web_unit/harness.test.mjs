import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseConfig } from '../../scripts/web_e2e/config.mjs';
import { buildRaw } from '../../scripts/web_e2e/fixtures.mjs';
import { loadDataset, waitForApi } from '../../scripts/web_e2e/helpers.mjs';

test('harness accepts configurable origin, paths and a selected suite', () => {
  const config = parseConfig(['--base-url', 'http://localhost:9988/', '--raw', 'custom sample.raw', '--cases', 'surface,report'], {});
  assert.equal(config.baseURL, 'http://localhost:9988');
  assert.match(config.raw, /custom sample\.raw$/);
  assert.deepEqual(config.cases, ['surface', 'report']);
  assert.equal(config.channel, 'msedge');
});

test('explicit CLI settings override environment and invalid arguments fail closed', () => {
  assert.equal(parseConfig(['--timeout', '12345'], { TOF_WEB_TIMEOUT: '9000' }).timeout, 12345);
  for (const args of [['--raw'], ['--bogus'], ['--cases', 'unknown'], ['--timeout', 'NaN'],
    ['--base-url', 'file:///tmp'], ['--base-url', 'http://user:secret@localhost'], ['--base-url', 'http://localhost/path']]) {
    assert.throws(() => parseConfig(args, {}));
  }
});

test('synthetic PHI depth fixture has deterministic records and exact cycle evidence', () => {
  const raw = buildRaw({ cycles: 3, size: 16 });
  assert.deepEqual(raw.bytes, buildRaw({ cycles: 3, size: 16 }).bytes);
  const counts = [0];
  for (let offset = 20000; offset < raw.bytes.length; offset += 8) {
    const status = raw.bytes.readUInt32LE(offset) >>> 26;
    const pixel = raw.bytes.readUInt32LE(offset + 4);
    if (pixel === 0x40000000) {
      offset += 16; // skip the two aligned ASCII frame-end marker records
      if (offset + 8 < raw.bytes.length) counts.push(0);
    } else {
      assert.equal(status, 0x20);
      counts[counts.length - 1] += 1;
      assert.ok((pixel & 0x7ff) < 16);
      assert.ok((pixel >>> 11) < 16);
    }
  }
  assert.deepEqual(counts, raw.countsPerCycle);
  assert.ok(counts.every((count) => count > 1000));
  assert.equal((raw.bytes.length - 20000) % 8, 0);
});

test('failed open handles its abandoned annotation response waiter', async () => {
  const page = {
    request: { get: async () => ({ ok: () => true, text: async () => '', json: async () => null }) },
    waitForResponse: () => new Promise((_resolve, reject) => setTimeout(() => reject(new Error('response timeout')), 10)),
    getByRole: () => ({ click: async () => {} }),
    locator: () => ({ click: async () => { throw new Error('open dialog unavailable'); } }),
  };
  await assert.rejects(loadDataset({ page, config: { timeout: 1000 } }, 'fixture.raw'), /open dialog unavailable/);
  // The node:test runner reports an unhandled rejection if the response wait
  // lacks a handler after the earlier click failure.
  await new Promise((resolve) => setTimeout(resolve, 30));
});

test('API state wait awaits asynchronous predicates and transient absence', async () => {
  let requests = 0;
  const page = { request: { get: async () => {
    const current = ++requests;
    return { ok: () => current > 1, status: () => 404, text: async () => 'not ready', json: async () => ({ revision: current }) };
  } } };
  const result = await waitForApi(page, '/api/example', async (value) => value.revision >= 3, 1000, 1);
  assert.deepEqual(result, { revision: 3 });
  assert.equal(requests, 3);
});

test('API state wait fails on server faults rather than retrying them as missing state', async () => {
  const page = { request: { get: async () => ({ ok: () => false, status: () => 500 }) } };
  await assert.rejects(waitForApi(page, '/api/example', () => true, 1000), /unexpected HTTP 500/);
});
