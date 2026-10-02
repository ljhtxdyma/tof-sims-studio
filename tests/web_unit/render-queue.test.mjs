import test from 'node:test';
import assert from 'node:assert/strict';
import { RenderQueue } from '../../tof_sims_studio/web/js/components/render-queue.js';

function fixture({ timeoutMs, onError } = {}) {
  let time = 0, id = 0, value = 0;
  const frames = new Map(), drawn = [], fences = [], states = [], errors = [];
  const queue = new RenderQueue({
    timeoutMs,
    requestFrame: (fn) => { frames.set(++id, fn); return id; },
    cancelFrame: (key) => frames.delete(key), now: () => time,
    draw: () => { drawn.push(value); const fence = { done: false, disposed: false,
      ready() { return this.done; }, dispose() { this.disposed = true; } }; fences.push(fence); return fence; },
    onState: (state) => states.push(state), onError: (error) => { errors.push(error); onError?.(error); },
  });
  return { queue, drawn, fences, states, errors, frames,
    input(v) { value = v; queue.request(); },
    frame(ms = 16) { time += ms; const pending = [...frames.values()]; frames.clear(); pending.forEach((fn) => fn()); } };
}
test('rendering coalesces controls and waits for GPU completion before drawing the newest state', () => {
  const f = fixture(); f.input(1); f.input(2); f.frame();
  assert.deepEqual(f.drawn, [2]); assert.equal(f.states.at(-1).pending, true);
  f.input(3); f.frame(400); f.input(4); f.frame();
  assert.deepEqual(f.drawn, [2]); assert.ok(f.states.at(-1).elapsed >= 400);
  f.fences[0].done = true; f.frame();
  assert.deepEqual(f.drawn, [2, 4]); assert.equal(f.fences[0].disposed, true);
  f.fences[1].done = true; f.frame();
  assert.equal(f.states.at(-1).pending, false); assert.equal(f.states.at(-1).completed, 2);
  assert.equal(f.frames.size, 0);
});
test('unmount cancels pending frames and releases the outstanding GPU fence', () => {
  const f = fixture(); f.input(1); f.frame(); f.queue.dispose(); f.input(2); f.frame();
  assert.equal(f.fences[0].disposed, true); assert.deepEqual(f.drawn, [1]);
  assert.equal(f.frames.size, 0); assert.equal(f.states.at(-1).pending, false);
});
test('GPU failures end waiting, release the fence and report an actionable error', () => {
  const f = fixture(); f.input(1); f.frame();
  f.fences[0].ready = () => { throw new Error('GPU wait failed'); }; f.frame();
  assert.equal(f.errors[0].message, 'GPU wait failed'); assert.equal(f.fences[0].disposed, true);
  assert.equal(f.states.at(-1).pending, false); assert.equal(f.frames.size, 0);
});

test('a stalled GPU fence times out despite newer controls and releases all pending work before reporting', () => {
  const f = fixture({ timeoutMs: 100, onError(error) {
    assert.equal(error.code, 'RENDER_TIMEOUT');
    assert.equal(f.queue.pending, false); assert.equal(f.queue.dirty, false);
    assert.equal(f.queue.fence, null); assert.equal(f.queue.frame, null);
    assert.equal(f.frames.size, 0); assert.equal(f.fences[0].disposed, true);
  } });
  f.input(1); f.frame();
  f.input(2); f.frame(60);
  assert.equal(f.errors.length, 0);
  f.input(3); f.frame(41);
  assert.equal(f.errors.length, 1); assert.deepEqual(f.drawn, [1]);
  assert.equal(f.states.at(-1).pending, false); assert.equal(f.states.at(-1).completed, 0);
  f.frame(1000);
  assert.deepEqual(f.drawn, [1], 'a timeout must not retry queued controls automatically');
  assert.equal(f.errors.length, 1); assert.equal(f.frames.size, 0);
  f.queue.dispose();
});

test('a completed GPU fence is accepted after a long browser animation pause', () => {
  const f = fixture({ timeoutMs: 100 }); f.input(1); f.frame();
  f.fences[0].done = true; f.frame(10_000);
  assert.equal(f.errors.length, 0); assert.equal(f.fences[0].disposed, true);
  assert.equal(f.states.at(-1).pending, false); assert.equal(f.states.at(-1).completed, 1);
  assert.equal(f.frames.size, 0);
  f.queue.dispose();
});

test('an explicit request after a timeout can draw and complete a new GPU fence', () => {
  const f = fixture({ timeoutMs: 100 }); f.input(1); f.frame(); f.frame(101);
  assert.equal(f.errors.length, 1); assert.equal(f.errors[0].code, 'RENDER_TIMEOUT');
  f.input(2); f.frame(); f.frame(90);
  assert.deepEqual(f.drawn, [1, 2]); assert.equal(f.errors.length, 1);
  assert.equal(f.states.at(-1).pending, true);
  f.fences[1].done = true; f.frame();
  assert.equal(f.errors.length, 1); assert.ok(f.fences.every((fence) => fence.disposed));
  assert.equal(f.states.at(-1).completed, 1); assert.equal(f.states.at(-1).pending, false);
  assert.equal(f.frames.size, 0);
  f.queue.dispose();
});

test('each GPU fence deadline starts at its draw rather than the initial request or previous fence', () => {
  const f = fixture({ timeoutMs: 100 }); f.input(1); f.frame(500);
  f.input(2); f.frame(90);
  assert.equal(f.errors.length, 0, 'waiting for the first animation callback is not GPU fence latency');
  f.fences[0].done = true; f.frame(1);
  assert.deepEqual(f.drawn, [1, 2]); assert.equal(f.fences[0].disposed, true);
  f.frame(99);
  assert.equal(f.errors.length, 0, 'the second fence receives its own full deadline');
  assert.equal(f.states.at(-1).pending, true); assert.equal(f.states.at(-1).completed, 1);
  f.frame(2);
  assert.equal(f.errors.length, 1); assert.equal(f.errors[0].code, 'RENDER_TIMEOUT');
  assert.equal(f.fences[1].disposed, true); assert.equal(f.states.at(-1).pending, false);
  assert.equal(f.frames.size, 0);
  f.queue.dispose();
});

test('healthy continuous interaction is not reported as a stalled GPU', () => {
  const f = fixture(); f.input(0); f.frame();
  for (let value = 1; value <= 100; value++) {
    f.input(value); f.fences.at(-1).done = true; f.frame();
  }
  assert.equal(f.drawn.length, 101);
  assert.ok(f.states.every((state) => state.elapsed < 250),
    'continuous input duration is not outstanding-frame latency');
  f.queue.dispose();
});

test('browser animation functions are invoked without a RenderQueue receiver', () => {
  const originalRequest = globalThis.requestAnimationFrame, originalCancel = globalThis.cancelAnimationFrame;
  globalThis.requestAnimationFrame = function () { assert.equal(this, globalThis); return 42; };
  globalThis.cancelAnimationFrame = function (id) { assert.equal(this, globalThis); assert.equal(id, 42); };
  try {
    const queue = new RenderQueue({ draw() {}, onState() {}, onError(error) { throw error; } });
    queue.request(); queue.dispose();
  } finally {
    if (originalRequest === undefined) delete globalThis.requestAnimationFrame; else globalThis.requestAnimationFrame = originalRequest;
    if (originalCancel === undefined) delete globalThis.cancelAnimationFrame; else globalThis.cancelAnimationFrame = originalCancel;
  }
});
