import assert from 'node:assert/strict';
import test from 'node:test';

import {
  parseSamplePaths,
  sampleColor,
  validateComparisonInput,
} from '../../tof_sims_studio/web/js/views/compare.js';

test('every accepted sample slot has its own line colour', () => {
  const colours = Array.from({ length: 16 }, (_, index) => sampleColor(index));
  assert.equal(new Set(colours).size, 16);
  assert.equal(sampleColor(16), sampleColor(0), 'colours repeat only beyond the sample limit');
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
