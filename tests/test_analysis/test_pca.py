"""Tests for PCA analysis."""
import numpy as np

from tof_sims_studio.core.analysis.pca import run_pca


np.random.seed(42)  # deterministic test fixtures

class TestPCA:
    def test_returns_correct_shapes(self):
        """PCA should return scores and loadings with correct shapes."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(10, 10), mass_range_amu=(2.0, 100.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.randint(0, 100, size=(1, 10, 10, 50), dtype=np.int64)
        mass_axis = np.linspace(2.0, 100.0, 50)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_pca(ds, n_components=3)
        assert result.scores.shape == (1, 10, 10, 3)
        assert result.loadings.shape == (3, 50)
        assert result.explained_variance_ratio.shape == (3,)

    def test_explained_variance_sums_to_less_than_one(self):
        """Explained variance ratios should be <= 1.0."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(8, 8), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 8, 8, 20) * 100
        mass_axis = np.linspace(2.0, 50.0, 20)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_pca(ds, n_components=3)
        assert result.explained_variance_ratio.sum() <= 1.0
        assert all(r > 0 for r in result.explained_variance_ratio)

    def test_scores_image_can_be_extracted(self):
        """Each PC score should be reshaped as an image."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(5, 5), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 5, 5, 20) * 100
        mass_axis = np.linspace(2.0, 50.0, 20)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_pca(ds, n_components=2)
        pc1_image = result.get_score_image(0)
        assert pc1_image.shape == (5, 5)

    def test_pca_with_real_data(self, sample_raw_small):
        """PCA should run on actual RAW data without error."""
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=100)
        result = run_pca(ds, n_components=3)
        assert result.scores.shape == (1, 256, 256, 3)
        assert result.loadings.shape == (3, 100)
