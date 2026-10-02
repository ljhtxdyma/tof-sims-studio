"""Integration tests for analysis module with real data."""
import numpy as np

from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.analysis.peak_search import find_peaks
from tof_sims_studio.core.analysis.pca import run_pca
from tof_sims_studio.core.analysis.clustering import run_kmeans


class TestAnalysisIntegration:
    def test_full_analysis_pipeline(self, sample_raw_small):
        """Run peak search → PCA → k-means on real data."""
        reader = PhiRawReader()
        ds = reader.read(sample_raw_small, n_mass_bins=100)

        # Peak search
        peaks = find_peaks(ds, min_height_fraction=0.01)
        assert len(peaks) > 0
        print(f"Found {len(peaks)} peaks")

        # PCA
        pca_result = run_pca(ds, n_components=3)
        assert pca_result.scores.shape == (1, 256, 256, 3)
        print(f"PCA explained variance: {pca_result.explained_variance_ratio}")

        # K-means
        km_result = run_kmeans(ds, n_clusters=3)
        assert km_result.labels.shape == (1, 256, 256)
        unique_labels = np.unique(km_result.labels)
        assert len(unique_labels) <= 3
        print(f"K-means labels: {unique_labels}")
