import assert from 'node:assert/strict';
import test from 'node:test';
import {
  profileBounds, profileScale, validProfileRange, zoomProfileRange, panProfileRange,
} from '../../tof_sims_studio/web/js/components/profile-axes.js';

const input = (cycles, intensity) => [{ payload: { cycles, intensity } }];
const logRange = { xMin: 0, xMax: 100, yMin: 1, yMax: 1000 };

test('automatic bounds include zero in linear mode and positive fractional counts in log mode', () => {
  assert.deepEqual(profileBounds(input([1, 2], [0, 10]), false), { xMin: 1, xMax: 2, yMin: 0, yMax: 10.8 });
  const values = input([1, 2], [0, 0.02]);
  const before = JSON.stringify(values);
  assert.deepEqual(profileBounds(values, true), { xMin: 1, xMax: 2, yMin: 0.02, yMax: 0.2 });
  assert.equal(JSON.stringify(values), before);
});

test('empty, single-cycle and zero-only curves have finite distinct axis bounds', () => {
  for (const curves of [[], input([5], [0]), input([0, 1], [0, 0])]) {
    for (const log of [true, false]) assert.equal(validProfileRange(profileBounds(curves, log), log), true);
  }
});

test('invalid, reversed, overflowing and nonpositive log ranges are rejected', () => {
  for (const patch of [{ xMin: NaN }, { xMax: Infinity }, { xMin: 100 }, { yMin: 1000 },
    { yMin: 0 }, { yMin: -1 }, { xMin: -1e308, xMax: 1e308 },
    { yMin: 9999999999999998, yMax: 10000000000000000 }]) {
    assert.equal(validProfileRange({ ...logRange, ...patch }, true), false);
  }
  assert.equal(validProfileRange({ ...logRange, yMin: 0 }, false), true);
});

test('zoom preserves the cursor anchor independently for horizontal and logarithmic vertical axes', () => {
  const after = zoomProfileRange(logRange, 0.25, 0.75, 0.5, true);
  assert.equal(after.xMin, 12.5);
  assert.equal(after.xMax, 62.5);
  assert.equal(after.xMin + (after.xMax - after.xMin) * 0.25, 25);
  const logAnchor = Math.log10(after.yMin) + (Math.log10(after.yMax) - Math.log10(after.yMin)) * 0.75;
  assert.ok(Math.abs(logAnchor - 2.25) < 1e-12);
  assert.deepEqual(zoomProfileRange(logRange, 0.25, 0.75, 0.5, true, 'x'), { ...logRange, xMin: 12.5, xMax: 62.5 });
  assert.equal(zoomProfileRange(logRange, 0.25, 0.75, 0.5, true, 'y').xMin, 0);
});

test('dragging right moves displayed values right while dragging down shifts log values down', () => {
  const after = panProfileRange(logRange, 0.1, 0.1, true);
  assert.equal(after.xMin, -10);
  assert.equal(after.xMax, 90);
  assert.ok(Math.abs(Math.log10(after.yMin) - 0.3) < 1e-12);
  assert.ok(Math.abs(Math.log10(after.yMax) - 3.3) < 1e-12);
});

test('linear pan clamps at zero without shrinking its range', () => {
  assert.deepEqual(panProfileRange({ ...logRange, yMin: 0, yMax: 10 }, 0, -0.5, false),
    { ...logRange, yMin: 0, yMax: 10 });
});

test('nonfinite gestures and floating-point collapse cannot corrupt the viewport', () => {
  assert.equal(zoomProfileRange(logRange, 0.5, 0.5, Infinity, true), null);
  assert.equal(zoomProfileRange(logRange, 0.5, 0.5, 1e-300, true), null);
  assert.equal(panProfileRange(logRange, NaN, 0, true), null);
  assert.equal(panProfileRange(logRange, 0, 1e308, true), null);
});

test('time and depth display scales only use finite positive calibration values', () => {
  assert.equal(profileScale('cycle', 2, 1.5), 1);
  assert.equal(profileScale('time', 2, 1.5), 2);
  assert.equal(profileScale('depth', 2, 1.5), 3);
  assert.equal(profileScale('depth', 2, 0), 1);
  assert.equal(profileScale('depth', 1e308, 1e308), 1);
  assert.equal(profileScale('time', NaN, 1), 1);
});
