import numpy as np
import pytest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.preprocessing.mass_filter import (
    filter_mass_range,
    filter_mass_windows,
)


@pytest.fixture
def spectrum_dataset():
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
    mass_axis = np.array([10.0, 20.0, 30.0, 50.0, 80.0, 99.0])
    cube = np.ones((1, 4, 4, 6), dtype=np.int64) * 5
    return SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)


class TestFilterMassRange:
    def test_keep_narrow_range(self, spectrum_dataset):
        result = filter_mass_range(spectrum_dataset, low=15.0, high=55.0)
        assert result.spectra_cube.shape == (1, 4, 4, 3)
        assert result.mass_axis is not None
        np.testing.assert_array_almost_equal(result.mass_axis, [20.0, 30.0, 50.0])

    def test_keep_full_range(self, spectrum_dataset):
        result = filter_mass_range(spectrum_dataset, low=0.0, high=100.0)
        assert result.spectra_cube.shape[3] == 6

    def test_total_counts_reduced(self, spectrum_dataset):
        original_sum = spectrum_dataset.spectra_cube.sum()
        result = filter_mass_range(spectrum_dataset, low=15.0, high=55.0)
        assert result.spectra_cube.sum() < original_sum


class TestFilterMassWindows:
    def test_keep_two_windows(self, spectrum_dataset):
        windows = [(8.0, 12.0), (78.0, 82.0)]
        result = filter_mass_windows(spectrum_dataset, windows=windows)
        assert result.spectra_cube.shape[3] == 2
        np.testing.assert_array_almost_equal(result.mass_axis, [10.0, 80.0])

    def test_overlapping_windows_merge(self, spectrum_dataset):
        windows = [(15.0, 25.0), (25.0, 35.0)]
        result = filter_mass_windows(spectrum_dataset, windows=windows)
        assert result.spectra_cube.shape[3] == 2
