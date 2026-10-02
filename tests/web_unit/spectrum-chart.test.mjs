import assert from 'node:assert/strict';
import test from 'node:test';
import { axisTickLayout, formatAxisValue, niceTicks, SpectrumChart } from '../../tof_sims_studio/web/js/components/spectrum-chart.js';

function assertReadable(ticks, pixels, gap = 12) {
  assert.equal(new Set(ticks.map((tick) => tick.label)).size, ticks.length, 'Tick labels must be distinct');
  for (let i = 0; i < ticks.length; i++) {
    assert.ok(ticks[i].left >= -1e-8 && ticks[i].right <= pixels + 1e-8, 'Labels must fit within the plotting width');
    if (i) assert.ok(ticks[i].left - ticks[i - 1].right >= gap - 1e-8, 'Tick labels must leave a readable gap');
  }
}

test('small and large plots adapt mass tick density while retaining exact axis positions', () => {
  for (const [lo, hi] of [[0, 100], [0, 1850], [199.98, 200.04], [999.99, 1000.01], [-0.004, 0.006]]) {
    const small = axisTickLayout(lo, hi, 280);
    const large = axisTickLayout(lo, hi, 1100);
    assert.ok(small.length >= 2);
    assert.ok(large.length > small.length);
    for (const [ticks, pixels] of [[small, 280], [large, 1100]]) {
      assertReadable(ticks, pixels);
      for (const tick of ticks) {
        assert.ok(tick.value >= lo && tick.value <= hi);
        assert.equal(tick.position, (tick.value - lo) / (hi - lo) * pixels);
      }
    }
  }
});

test('actual text widths reduce density for long high-precision labels', () => {
  const narrowFont = axisTickLayout(199.98, 200.04, 280, { measureText: (label) => label.length * 6 });
  const wideFont = axisTickLayout(199.98, 200.04, 280, { measureText: (label) => label.length * 12 });
  assert.ok(wideFont.length < narrowFont.length);
  assertReadable(narrowFont, 280);
  assertReadable(wideFont, 280);
});

test('mass precision follows separation through 10, 100 and 1000 boundaries', () => {
  for (const value of [9.99, 10, 10.01, 99.99, 100, 100.01, 999.99, 1000, 1000.01]) {
    const label = formatAxisValue(value, 0.01);
    assert.equal(Number(label), value);
    assert.match(label, /\.\d{2}$/);
  }
  assert.equal(formatAxisValue(20, 20), '20');
  assert.equal(formatAxisValue(0, 20), '0');
  assert.equal(formatAxisValue(-1e-16, 0.01), '0');
  assert.equal(formatAxisValue(0.3, 0.09999999999999998), '0.3');
});

test('very small and large ranges retain distinct finite scientific labels', () => {
  for (const [lo, hi] of [[1e-10, 2e-10], [1e10, 1e10 + 1000], [1e12, 1e12 + 0.01]]) {
    const ticks = axisTickLayout(lo, hi, 1100);
    assert.ok(ticks.length >= 2);
    assertReadable(ticks, 1100);
    assert.ok(ticks.every((tick) => Number.isFinite(Number(tick.label))));
    assert.ok(ticks.every((tick) => tick.label.includes('e')));
  }
});

test('count labels retain differences at k and M suffix boundaries', () => {
  assert.equal(formatAxisValue(1200, 200, 'counts'), '1.2k');
  assert.equal(formatAxisValue(1400, 200, 'counts'), '1.4k');
  assert.equal(formatAxisValue(1000200, 200, 'counts'), '1.0002M');
  for (const [lo, hi] of [[950, 1050], [999000, 1001000]]) {
    const ticks = axisTickLayout(lo, hi, 300, { vertical: true, kind: 'counts' });
    assert.ok(ticks.length >= 2);
    assert.equal(new Set(ticks.map((tick) => tick.label)).size, ticks.length);
  }
});

test('short y axes reduce tick density and log labels use unique integer exponents', () => {
  const short = axisTickLayout(0, 1000, 100, { vertical: true, kind: 'counts' });
  const tall = axisTickLayout(0, 1000, 500, { vertical: true, kind: 'counts' });
  assert.ok(short.length < tall.length);
  for (const ticks of [short, tall]) {
    for (let i = 1; i < ticks.length; i++) assert.ok(ticks[i].position - ticks[i - 1].position >= 28);
  }
  for (const [lo, hi] of [[0, 1], [0.2, 1.5], [0, 8]]) {
    const ticks = axisTickLayout(lo, hi, 300, { vertical: true, kind: 'log' });
    assert.ok(ticks.length >= 1);
    assert.equal(new Set(ticks.map((tick) => tick.label)).size, ticks.length);
    assert.ok(ticks.every((tick) => /^1e-?\d+$/.test(tick.label)));
    assert.ok(ticks.every((tick) => Math.abs(tick.value - Math.round(tick.value)) < 1e-7));
  }
});

test('invalid and precision-limited intervals cannot create unbounded tick loops', () => {
  for (const args of [[0, 0, 300], [1, 0, 300], [0, Infinity, 300], [NaN, 1, 300], [0, 1, 0]]) {
    assert.deepEqual(axisTickLayout(...args), []);
  }
  for (const count of [0, -1, NaN, Infinity, 1e300]) {
    const ticks = niceTicks(0, 1, count);
    assert.ok(ticks.length <= 256);
    assert.ok(ticks.every(Number.isFinite));
  }
  assert.ok(niceTicks(1e12, 1e12 + 0.001, 100).length <= 256);
});

test('real spectrum draw uses responsive labels without modifying range or spectrum samples', () => {
  const previousWindow = globalThis.window;
  globalThis.window = { devicePixelRatio: 1 };
  try {
    const labels = [];
    const ctx = new Proxy({
      measureText: (label) => ({ width: label.length * 7 }),
      fillText(label, x, y) { labels.push({ label, x, y }); },
    }, { get: (target, name) => name in target ? target[name] : () => {} });
    const chart = Object.create(SpectrumChart.prototype);
    const data = Object.freeze({ mass: Object.freeze([199.98, 200, 200.04]), intensity: Object.freeze([1, 10, 1]) });
    Object.assign(chart, {
      ctx, canvas: {}, container: { clientWidth: 438, clientHeight: 420 },
      readout: {}, data, xMin: 199.98, xMax: 200.04, logY: false, marks: [],
    });
    chart.draw();
    const xLabels = labels.filter((label) => label.y === 402);
    assert.ok(xLabels.length >= 2 && xLabels.length <= 6);
    for (let i = 1; i < xLabels.length; i++) {
      const available = xLabels[i].x - xLabels[i - 1].x;
      const occupied = (xLabels[i].label.length + xLabels[i - 1].label.length) * 7 / 2;
      assert.ok(available - occupied >= 12 - 1e-8);
    }
    assert.equal(chart.data, data);
    assert.deepEqual([chart.xMin, chart.xMax], [199.98, 200.04]);
  } finally { globalThis.window = previousWindow; }
});

test('derived mean spectra retain fractional hover values and their actual unit', () => {
  const previousWindow = globalThis.window;
  globalThis.window = { devicePixelRatio: 1 };
  try {
    const labels = [];
    const ctx = new Proxy({ measureText: label => ({ width: label.length * 6 }),
      fillText: label => labels.push(label) }, { get: (object, key) => object[key] || (() => {}) });
    const chart = Object.create(SpectrumChart.prototype);
    const data = Object.freeze({ mass: Object.freeze([12, 13]), intensity: Object.freeze([.125, .25]) });
    Object.assign(chart, { ctx, canvas: {}, container: { clientWidth: 438, clientHeight: 420 }, readout: {},
      data, xMin: 12, xMax: 13, logY: false, marks: [], hover: { px: 100, mass: 12, value: .125 } });
    chart.setOptions({ yLabel: 'Counts / pixel-cycle', valueFormatter: value => `${value} counts/pixel-cycle` });
    assert.ok(labels.includes('Counts / pixel-cycle'));
    assert.match(chart.readout.textContent, /0\.125 counts\/pixel-cycle/);
    assert.equal(chart.data, data);
    chart.setOptions({ valueFormatter: null });
    assert.match(chart.readout.textContent, /0 cts/);
  } finally { globalThis.window = previousWindow; }
});

test('isotope stems include satellites above the base intensity without mutating observations', () => {
  const previousWindow = globalThis.window;
  globalThis.window = { devicePixelRatio: 1 };
  try {
    const labels = [];
    const ctx = new Proxy({ measureText: label => ({ width: label.length * 6 }),
      fillText: label => labels.push(label) }, { get: (object, key) => object[key] || (() => {}) });
    const chart = Object.create(SpectrumChart.prototype);
    const data = Object.freeze({ mass: Object.freeze([12, 13, 14]), intensity: Object.freeze([1, 8, 2]) });
    const references = Object.freeze([Object.freeze({ mass: 12, relative_intensity: 1, label: 'base' }),
      Object.freeze({ mass: 13, relative_intensity: 1.8, label: 'satellite' })]);
    Object.assign(chart, { ctx, canvas: {}, container: { clientWidth: 700, clientHeight: 420 }, readout: {},
      data, xMin: 11, xMax: 15, logY: false, marks: [] });
    chart.setOverlays({ references });
    assert.ok(labels.includes('base') && labels.includes('satellite'));
    assert.equal(chart.data, data);
    assert.equal(chart.references, references);
  } finally { globalThis.window = previousWindow; }
});

test('fractional log spectra separate positive sub-count values and preserve the default count floor', () => {
  const chart = Object.create(SpectrumChart.prototype);
  chart.data = { intensity: [0, .125, .25, .5] };
  chart.logY = true;
  chart.w = 600; chart.h = 300;
  const defaultAxis = chart._yTransform();
  assert.equal(defaultAxis.floor, 1);
  assert.equal(chart._toPxY(.125, defaultAxis), chart._toPxY(.5, defaultAxis));
  chart.fractionalLogY = true;
  const fractionalAxis = chart._yTransform();
  assert.equal(fractionalAxis.floor, .0125);
  const pixels = chart.data.intensity.map(value => chart._toPxY(value, fractionalAxis));
  assert.ok(pixels.every(Number.isFinite));
  assert.ok(pixels.every((value, index) => index === 0 || value < pixels[index - 1]));
  assert.deepEqual(chart.data.intensity, [0, .125, .25, .5]);
  chart.data = { intensity: [0, 0, 0] };
  assert.ok(Number.isFinite(chart._toPxY(0, chart._yTransform())));
});

test('weak theoretical markers below a nonzero axis floor cannot draw into the axis labels', () => {
  const previousWindow = globalThis.window;
  globalThis.window = { devicePixelRatio: 1 };
  try {
    const labels = []; let clips = 0;
    const ctx = new Proxy({ measureText: label => ({ width: label.length * 6 }),
      fillText: label => labels.push(label), clip: () => { clips++; } },
    { get: (object, key) => object[key] || (() => {}) });
    const chart = Object.create(SpectrumChart.prototype);
    Object.assign(chart, { ctx, canvas: {}, container: { clientWidth: 600, clientHeight: 300 }, readout: {},
      data: { mass: [12, 13], intensity: [10, 20] }, xMin: 11, xMax: 14, logY: false, marks: [] });
    chart.setOverlays({ references: [{ mass: 12, relative_intensity: 1, label: 'strong' },
      { mass: 13, relative_intensity: .1, label: 'below floor' }] });
    assert.ok(labels.includes('strong'));
    assert.ok(!labels.includes('below floor'));
    assert.equal(clips, 1);
  } finally { globalThis.window = previousWindow; }
});

test('theory in an empty observation window normalizes for display and does not create measured counts', () => {
  const previousWindow = globalThis.window;
  globalThis.window = { devicePixelRatio: 1 };
  try {
    const labels = [];
    const ctx = new Proxy({ measureText: label => ({ width: label.length * 6 }),
      fillText: label => labels.push(label) }, { get: (object, key) => object[key] || (() => {}) });
    const chart = Object.create(SpectrumChart.prototype);
    const data = Object.freeze({ mass: Object.freeze([46, 47]), intensity: Object.freeze([0, 0]) });
    Object.assign(chart, { ctx, canvas: {}, container: { clientWidth: 600, clientHeight: 300 }, readout: {},
      data, xMin: 45, xMax: 48, logY: false, marks: [], hover: { px: 100, mass: 46, value: 0 } });
    chart.setOverlays({ references: [{ mass: 46, relative_intensity: 1, label: 'theoretical only' }] });
    assert.ok(labels.includes('theoretical only'));
    assert.match(chart.readout.textContent, /0 cts/);
    assert.equal(chart.data, data);
    assert.deepEqual(chart.data.intensity, [0, 0]);
  } finally { globalThis.window = previousWindow; }
});
