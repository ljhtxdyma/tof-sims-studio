"""Tests for dead-time correction."""
import numpy as np

from tof_sims_studio.core.analysis.dead_time import (
    dead_time_correct,
    dead_time_correction_factor,
)


class TestDeadTimeCorrect:
    def test_no_correction_when_dead_time_zero(self):
        counts = np.array([100, 500, 1000])
        result = dead_time_correct(counts, dead_time_ns=0, live_time_s=1.0)
        np.testing.assert_array_equal(result, counts.astype(float))

    def test_no_correction_when_live_time_zero(self):
        counts = np.array([100, 500])
        result = dead_time_correct(counts, dead_time_ns=20, live_time_s=0)
        np.testing.assert_array_equal(result, counts.astype(float))

    def test_low_counts_almost_unchanged(self):
        # At low count rate, correction is negligible.
        counts = 100  # 100 counts in 1 s = 100 Hz
        result = dead_time_correct(counts, dead_time_ns=20, live_time_s=1.0)
        # Occupancy = 20e-9 * 100 = 2e-6, correction ~ 1.000002
        assert abs(result - 100.002) < 0.01

    def test_high_counts_corrected_upward(self):
        # At high count rate, correction is significant.
        counts = 1_000_000  # 1M counts in 1 s = 1 MHz
        result = dead_time_correct(counts, dead_time_ns=20, live_time_s=1.0)
        # Occupancy = 20e-9 * 1e6 = 0.02, correction = 1/(1-0.02) = 1.0204
        assert result > 1_000_000
        assert abs(result - 1_020_408) < 100

    def test_very_high_counts_clipped(self):
        # Near saturation (occupancy → 1), correction is clipped.
        counts = 1e9  # impossible but tests clipping
        result = dead_time_correct(counts, dead_time_ns=20, live_time_s=1.0)
        # Should not exceed MAX_CORRECTION_FACTOR * counts
        assert result <= 20.0 * 1e9

    def test_array_input(self):
        counts = np.array([0, 100, 1_000_000])
        result = dead_time_correct(counts, dead_time_ns=20, live_time_s=1.0)
        assert result[0] == 0  # zero counts stay zero
        assert result[1] > 100  # slight correction
        assert result[2] > 1_000_000  # significant correction

    def test_scalar_returns_scalar(self):
        result = dead_time_correct(500, dead_time_ns=15, live_time_s=2.0)
        assert isinstance(result, float)

    def test_correction_increases_with_count_rate(self):
        counts_low = 100
        counts_high = 500_000
        factor_low = dead_time_correction_factor(counts_low, 20, 1.0)
        factor_high = dead_time_correction_factor(counts_high, 20, 1.0)
        assert factor_low < factor_high
        assert factor_low > 1.0
        assert factor_high > 1.0
