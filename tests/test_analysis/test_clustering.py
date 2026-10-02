"""Tests for k-means clustering."""
import numpy as np

from tof_sims_studio.core.analysis.clustering import run_kmeans


np.random.seed(42)  # deterministic test fixtures

class TestKMeans:
    def test_returns_labels_with_correct_shape(self):
        """Labels should have shape matching image dimensions."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(10, 10), mass_range_amu=(2.0, 100.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 10, 10, 50) * 100
        mass_axis = np.linspace(2.0, 100.0, 50)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_kmeans(ds, n_clusters=3)
        assert result.labels.shape == (1, 10, 10)
        assert result.cluster_centers.shape == (3, 50)

    def test_labels_are_integers_in_range(self):
        """All labels should be integers 0..n_clusters-1."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(8, 8), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 8, 8, 20) * 100
        mass_axis = np.linspace(2.0, 50.0, 20)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_kmeans(ds, n_clusters=4)
        unique = np.unique(result.labels)
        assert all(0 <= label < 4 for label in unique)

    def test_elbow_data_has_correct_length(self):
        """Elbow analysis should return inertia for each k."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(5, 5), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 5, 5, 10) * 100
        mass_axis = np.linspace(2.0, 50.0, 10)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        ks, inertias = run_kmeans(ds, n_clusters=3, return_elbow=True)
        assert len(ks) == len(inertias)
        # Inertia should decrease with more clusters
        for i in range(len(inertias) - 1):
            assert inertias[i] >= inertias[i + 1]
