"""Tests for the iso-surface threshold helper."""
import numpy as np
import pytest

from tof_sims_studio.core.volume import default_iso_threshold


class TestDefaultIsoThreshold:
    def test_uses_percentile_of_nonzero_voxels(self):
        volume = np.array([0.0, 0.0, 1.0, 2.0, 3.0, 4.0])
        expected = float(np.percentile([1.0, 2.0, 3.0, 4.0], 60.0))
        assert default_iso_threshold(volume, percentile=60.0) == pytest.approx(expected)

    def test_all_zero_volume_returns_zero(self):
        assert default_iso_threshold(np.zeros((3, 3, 3))) == 0.0

    def test_threshold_lies_within_data_range(self):
        rng = np.random.default_rng(0)
        volume = rng.random((4, 4, 4)) * 10.0
        thr = default_iso_threshold(volume)
        assert volume.min() <= thr <= volume.max()
