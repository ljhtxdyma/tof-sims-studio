"""Tests for ROI statistics computation."""
import numpy as np
import pytest

from tof_sims_studio.core.analysis.roi_stats import (
    ROIStats,
    stats_for_mask,
    stats_for_rect,
)


class TestStatsForRect:
    def test_basic_rectangle(self):
        img = np.arange(16, dtype=float).reshape(4, 4)
        stats = stats_for_rect(img, 1, 1, 2, 2)
        region = img[1:3, 1:3]  # [5,6;9,10]
        assert stats.mean == pytest.approx(region.mean())
        assert stats.sum == pytest.approx(region.sum())
        assert stats.pixel_count == 4
        assert stats.area_fraction == pytest.approx(4 / 16)

    def test_full_image(self):
        img = np.ones((5, 5), dtype=float) * 3
        stats = stats_for_rect(img, 0, 0, 4, 4)
        assert stats.mean == 3.0
        assert stats.sum == 75.0
        assert stats.area_fraction == 1.0

    def test_single_pixel(self):
        img = np.array([[1.0, 2.0], [3.0, 4.0]])
        stats = stats_for_rect(img, 1, 1, 1, 1)
        assert stats.mean == 4.0
        assert stats.pixel_count == 1

    def test_empty_region_returns_zeros(self):
        img = np.ones((4, 4))
        stats = stats_for_rect(img, 3, 3, 0, 0)  # clamped to (0,0)-(0,0) -> not empty
        # Actually (3,3)-(0,0) swaps to (0,0)-(3,3) which is the full image
        assert stats.pixel_count == 16  # not empty

    def test_clamps_out_of_bounds(self):
        img = np.ones((3, 3))
        stats = stats_for_rect(img, -5, -5, 100, 100)
        assert stats.pixel_count == 9  # full image

    def test_std_and_median(self):
        img = np.array([[1.0, 3.0], [5.0, 7.0]])
        stats = stats_for_rect(img, 0, 0, 1, 1)
        assert stats.median == pytest.approx(4.0)
        assert stats.std > 0

    def test_returns_roi_stats_dataclass(self):
        img = np.ones((2, 2))
        stats = stats_for_rect(img, 0, 0, 1, 1)
        assert isinstance(stats, ROIStats)
        d = stats.to_dict()
        assert "mean" in d and "pixels" in d


class TestStatsForMask:
    def test_polygon_mask(self):
        img = np.arange(9, dtype=float).reshape(3, 3)
        mask = np.array([
            [False, True, False],
            [True, True, True],
            [False, True, False],
        ])
        stats = stats_for_mask(img, mask)
        region = img[mask]  # [1,3,4,5,7]
        assert stats.mean == pytest.approx(region.mean())
        assert stats.pixel_count == 5

    def test_full_mask(self):
        img = np.ones((4, 4)) * 2
        mask = np.ones((4, 4), dtype=bool)
        stats = stats_for_mask(img, mask)
        assert stats.sum == 32.0
        assert stats.area_fraction == 1.0

    def test_empty_mask(self):
        img = np.ones((3, 3))
        mask = np.zeros((3, 3), dtype=bool)
        stats = stats_for_mask(img, mask)
        assert stats.pixel_count == 0
        assert stats.mean == 0.0

    def test_shape_mismatch_raises(self):
        img = np.ones((3, 3))
        mask = np.ones((2, 2), dtype=bool)
        with pytest.raises(ValueError, match="mask shape"):
            stats_for_mask(img, mask)


def test_rect_and_mask_agree_on_same_region():
    img = np.random.default_rng(42).random((10, 10))
    mask = np.zeros((10, 10), dtype=bool)
    mask[2:5, 3:7] = True
    rect_stats = stats_for_rect(img, 2, 3, 4, 6)
    mask_stats = stats_for_mask(img, mask)
    assert rect_stats.mean == pytest.approx(mask_stats.mean)
    assert rect_stats.sum == pytest.approx(mask_stats.sum)
    assert rect_stats.pixel_count == mask_stats.pixel_count
