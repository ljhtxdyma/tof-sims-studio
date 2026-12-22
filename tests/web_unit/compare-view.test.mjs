import assert from 'node:assert/strict';
import test from 'node:test';

import {
  parseSamplePaths,
  sampleColor,
  validateComparisonInput,
} from '../../tof_sims_studio/web/js/views/compare.js';

// The chart is drawn on --bg2 (web/css/app.css); a line must stay legible on it.
const CHART_BACKGROUND = '#f3f7fc';

function linear(channel) {
  const value = channel / 255;
  return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

function luminance(hex) {
  const [red, green, blue] = [1, 3, 5].map((index) => linear(parseInt(hex.slice(index, index + 2), 16)));
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrast(first, second) {
  const [high, low] = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (high + 0.05) / (low + 0.05);
}

// OKLab: a perceptual space in which the Euclidean distance is the colour difference.
function oklab(hex) {
  const [red, green, blue] = [1, 3, 5].map((index) => linear(parseInt(hex.slice(index, index + 2), 16)));
  const l = 0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue;
  const m = 0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue;
  const s = 0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue;
  const [l_, m_, s_] = [l, m, s].map((value) => Math.cbrt(value));
  return [
    0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
    1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
    0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
  ];
}

const distance = (first, second) => Math.hypot(first[0] - second[0], first[1] - second[1], first[2] - second[2]);

test('every accepted sample slot has its own line colour', () => {
  const colours = Array.from({ length: 16 }, (_, index) => sampleColor(index));
  assert.equal(new Set(colours).size, 16);
  assert.equal(sampleColor(16), sampleColor(0), 'colours repeat only beyond the sample limit');
});

test('every line colour is legible on the chart, and the added eight stay apart', () => {
  const colours = Array.from({ length: 16 }, (_, index) => sampleColor(index));
  for (const colour of colours) {
    assert.ok(contrast(colour, CHART_BACKGROUND) >= 3, `${colour} is too faint on the chart`);
  }
  for (const added of colours.slice(8)) {
    for (const other of colours) {
      if (other !== added) {
        assert.ok(distance(oklab(added), oklab(other)) >= 0.09, `${added} and ${other} are too alike`);
      }
    }
  }
});

test('sample path parsing trims blank lines and removes duplicates', () => {
  assert.deepEqual(
    parseSamplePaths(' E:\\data\\a.raw \r\n\r\nE:\\data\\b.raw\nE:\\data\\a.raw\n'),
    ['E:\\data\\a.raw', 'E:\\data\\b.raw'],
  );
  assert.deepEqual(parseSamplePaths(''), []);
  assert.deepEqual(parseSamplePaths(null), []);
});

test('comparison input validation explains count limits', () => {
  assert.equal(validateComparisonInput(['a.raw'], ['PO2']), 'compare.need.two');
  assert.equal(validateComparisonInput(['a.raw', 'b.raw'], []), 'compare.need.ion');
  assert.equal(validateComparisonInput(['a.raw', 'b.raw'], ['PO2']), '');
  assert.equal(
    validateComparisonInput(Array.from({ length: 17 }, (_, i) => `${i}.raw`), ['PO2']),
    'compare.too.many',
  );
  assert.equal(
    validateComparisonInput(['a.raw', 'b.raw'], Array.from({ length: 11 }, (_, i) => `I${i}`)),
    'compare.too.many.ions',
  );
});
