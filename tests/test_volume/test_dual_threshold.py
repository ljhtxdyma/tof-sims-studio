"""Tests for the dual-threshold iso-surface model helper."""
import numpy as np
import pytest

from tof_sims_studio.core.volume import dual_threshold_iso_model


class TestDualThresholdIsoModel:
    def test_maps_percentages_onto_display_range(self):
        volume = np.linspace(0.0, 10.0, 27, dtype=np.float32).reshape(3, 3, 3)
        _model, threshold, ceiling = dual_threshold_iso_model(volume, 20.0, 80.0)
        assert threshold == pytest.approx(2.0)
        assert ceiling == pytest.approx(8.0)

    def test_upper_threshold_clips_saturated_voxels(self):
        volume = np.linspace(0.0, 10.0, 27, dtype=np.float32).reshape(3, 3, 3)
        model, _threshold, ceiling = dual_threshold_iso_model(volume, 20.0, 80.0)
        assert model.max() == pytest.approx(ceiling)
        assert model.min() == pytest.approx(0.0)

    def test_full_upper_threshold_returns_unclipped_copy(self):
        volume = np.linspace(0.0, 10.0, 8, dtype=np.float32).reshape(2, 2, 2)
        model, _threshold, ceiling = dual_threshold_iso_model(volume, 10.0, 100.0)
        np.testing.assert_array_equal(model, volume)
        assert ceiling == pytest.approx(10.0)

    def test_lower_must_be_below_upper(self):
        volume = np.ones((2, 2, 2), dtype=np.float32)
        with pytest.raises(ValueError, match="below the upper"):
            dual_threshold_iso_model(volume, 80.0, 20.0)

    def test_empty_volume_rejected(self):
        with pytest.raises(ValueError, match="empty"):
            dual_threshold_iso_model(np.array([]), 20.0, 80.0)

    def test_thresholds_are_clamped_to_percent_range(self):
        volume = np.linspace(0.0, 10.0, 8, dtype=np.float32).reshape(2, 2, 2)
        _model, threshold, ceiling = dual_threshold_iso_model(volume, -5.0, 150.0)
        assert threshold == pytest.approx(0.0)
        assert ceiling == pytest.approx(10.0)
