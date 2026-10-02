"""Characterize the CAS zero-run expansion so it can be vectorized safely."""
import numpy as np

from tof_sims_studio.core.annotation.tofdr_reference import _expand_cas_zero_runs


def _reference_expand(values, point_count):
    expanded = np.zeros(point_count, dtype=np.float64)
    cursor = 0
    for value in values:
        if cursor >= point_count:
            break
        if value < 0:
            cursor += -value
        else:
            expanded[cursor] = value
            cursor += 1
    return expanded


def test_vectorized_expand_matches_reference_loop():
    cases = [
        [3, 5, -2, 7, 1],
        [-3, 4, 5, -10, 2, 2],
        [1, 2, 3],
        [-5, -5, 9],
        [10, -1, 20, -3, 30],
        [],
    ]
    for vals in cases:
        for point_count in (0, 1, 3, 5, 10, 25):
            got = _expand_cas_zero_runs(np.array(vals, dtype=np.int64), point_count)
            exp = _reference_expand(vals, point_count)
            assert np.array_equal(got, exp), (vals, point_count, got, exp)
