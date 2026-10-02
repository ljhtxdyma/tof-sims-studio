"""Tests for MCR-ALS analysis."""
import numpy as np

from tof_sims_studio.core.analysis.mcr import run_mcr


np.random.seed(42)  # deterministic test fixtures

class TestMCR:
    def test_returns_components_and_spectra(self):
        """MCR should return concentration maps and pure spectra."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(10, 10), mass_range_amu=(2.0, 100.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 10, 10, 50) * 100
        mass_axis = np.linspace(2.0, 100.0, 50)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_mcr(ds, n_components=2)
        assert result.concentrations.shape == (1, 10, 10, 2)
        assert result.spectra.shape == (2, 50)

    def test_concentrations_are_non_negative(self):
        """ALS with non-negativity constraint should produce non-negative results."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(8, 8), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 8, 8, 20) * 100
        mass_axis = np.linspace(2.0, 50.0, 20)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_mcr(ds, n_components=3)
        assert result.concentrations.min() >= -1e-10  # numerical tolerance
        assert result.spectra.min() >= -1e-10
