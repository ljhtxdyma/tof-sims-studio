import assert from 'node:assert/strict';
import test from 'node:test';

import {
  parseSamplePaths,
  validateComparisonInput,
} from '../../tof_sims_studio/web/js/views/compare.js';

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
