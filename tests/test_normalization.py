import numpy as np
import pytest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.preprocessing.normalization import (
    normalize_tic,
    normalize_roi,
)


@pytest.fixture
def dataset_with_counts():
    meta = DatasetMetadata(
        source_path="/tmp/test.raw",
        instrument="nanoTOF3+",
        polarity="Positive",
        pixel_size_um=2.34,
        image_shape=(4, 4),
        mass_range_amu=(0.0, 100.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    mass_axis = np.linspace(10.0, 50.0, 5)
    cube = np.zeros((1, 4, 4, 5), dtype=np.int64)
    cube[0, 0, 0, :] = 10
    cube[0, 1, 1, :] = 20
    return SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)


class TestNormalizeTIC:
    def test_each_pixel_sums_to_one(self, dataset_with_counts):
        result = normalize_tic(dataset_with_counts)
        for y in range(4):
            for x in range(4):
                pixel_sum = result.spectra_cube[0, y, x, :].sum()
                original_tic = dataset_with_counts.spectra_cube[0, y, x, :].sum()
                if original_tic > 0:
                    assert pixel_sum == pytest.approx(1.0)
                else:
                    assert pixel_sum == 0.0

    def test_returns_float_cube(self, dataset_with_counts):
        result = normalize_tic(dataset_with_counts)
        assert result.spectra_cube.dtype in (np.float64, np.float32)

    def test_preserves_relative_ratios(self, dataset_with_counts):
        result = normalize_tic(dataset_with_counts)
        pixel = result.spectra_cube[0, 0, 0, :]
        for v in pixel:
            assert v == pytest.approx(0.2)


class TestNormalizeROI:
    def test_roi_normalization(self, dataset_with_counts):
        roi_mask = np.zeros((4, 4), dtype=bool)
        roi_mask[0, 0] = True
        roi_mask[1, 1] = True
        result = normalize_roi(dataset_with_counts, roi_mask=roi_mask)
        roi_total = dataset_with_counts.spectra_cube[0][roi_mask, :].sum()
        expected = dataset_with_counts.spectra_cube[0, 0, 0, :].sum() / roi_total
        assert result.spectra_cube[0, 0, 0, :].sum() == pytest.approx(expected)

    def test_original_unchanged(self, dataset_with_counts):
        original_sum = dataset_with_counts.spectra_cube.sum()
        normalize_tic(dataset_with_counts)
        assert dataset_with_counts.spectra_cube.sum() == original_sum

    def test_multi_cycle_per_cycle_normalization(self):
        """ROI normalization should normalize each cycle independently."""
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(0.0, 100.0),
            n_cycles=2, is_depth_profile=True, raw_metadata={},
        )
        cube = np.zeros((2, 4, 4, 5), dtype=np.int64)
        # Cycle 0: ROI has total 30
        cube[0, 0, 0, :] = 10
        cube[0, 1, 1, :] = 20
        # Cycle 1: ROI has total 60
        cube[1, 0, 0, :] = 20
        cube[1, 1, 1, :] = 40

        ds = SpectrumDataset(metadata=meta, spectra_cube=cube)
        roi_mask = np.zeros((4, 4), dtype=bool)
        roi_mask[0, 0] = True
        roi_mask[1, 1] = True

        result = normalize_roi(ds, roi_mask=roi_mask)
        # Cycle 0: ROI total = 5 bins * (10 + 20) = 150
        # pixel (0,0) bin 0: 10 / 150 ≈ 0.0667
        assert result.spectra_cube[0, 0, 0, 0] == pytest.approx(10.0 / 150)
        # Cycle 1: ROI total = 5 bins * (20 + 40) = 300
        # pixel (0,0) bin 0: 20 / 300 ≈ 0.0667
        assert result.spectra_cube[1, 0, 0, 0] == pytest.approx(20.0 / 300)

    def test_zero_roi_does_not_crash(self):
        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(4, 4), mass_range_amu=(0.0, 100.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.ones((1, 4, 4, 5), dtype=np.int64)
        ds = SpectrumDataset(metadata=meta, spectra_cube=cube)
        # ROI with all zeros in the cube region
        zero_mask = np.zeros((4, 4), dtype=bool)
        zero_mask[0, 0] = True
        cube[0, 0, 0, :] = 0  # this pixel is zero
        result = normalize_roi(ds, roi_mask=zero_mask)
        assert not np.isnan(result.spectra_cube).any()
