"""Tests for dimensionality reduction (t-SNE and UMAP)."""
import numpy as np
import pytest

from tof_sims_studio.core.analysis.reduction import run_tsne


np.random.seed(42)  # deterministic test fixtures

class TestTSNE:
    def test_returns_2d_embedding(self):
        """t-SNE should return a 2D embedding."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(10, 10), mass_range_amu=(2.0, 100.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 10, 10, 50) * 100
        mass_axis = np.linspace(2.0, 100.0, 50)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_tsne(ds, n_components=2, random_state=42)
        assert result.embedding.shape == (100, 2)

    def test_embedding_values_are_finite(self):
        """All embedding values should be finite."""
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(5, 5), mass_range_amu=(2.0, 50.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 5, 5, 10) * 100
        mass_axis = np.linspace(2.0, 50.0, 10)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_tsne(ds, n_components=2, random_state=42)
        assert np.all(np.isfinite(result.embedding))


class TestUMAP:
    def test_returns_2d_embedding(self):
        """UMAP should return a 2D embedding."""
        pytest.importorskip("umap")
        from tof_sims_studio.core.analysis.reduction import run_umap
        from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

        meta = DatasetMetadata(
            source_path="/tmp/test.raw", instrument="test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(8, 8), mass_range_amu=(2.0, 100.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        )
        cube = np.random.rand(1, 8, 8, 20) * 100
        mass_axis = np.linspace(2.0, 100.0, 20)
        ds = SpectrumDataset(metadata=meta, mass_axis=mass_axis, spectra_cube=cube)

        result = run_umap(ds, n_components=2, random_state=42)
        assert result.embedding.shape == (64, 2)


def test_tsne_tic_normalization_is_applied():
    """TIC normalization (default) changes the embedding vs raw counts and stays
    finite -- the embedding then reflects composition, not total dose."""
    import numpy as np
    from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset

    rng = np.random.default_rng(0)
    h = w = 10
    nb = 6
    cube = np.zeros((1, h, w, nb), dtype=np.int64)
    for i in range(h):
        for j in range(w):
            dose = 30.0 + 200.0 * (i / (h - 1))
            comp = np.array([0.6, 0.4, 0, 0, 0, 0]) if j < w // 2 else np.array([0.4, 0.6, 0, 0, 0, 0])
            cube[0, i, j] = rng.poisson(dose * comp)
    meta = DatasetMetadata(
        source_path="/t.raw", instrument="t", polarity="Positive", pixel_size_um=1.0,
        image_shape=(h, w), mass_range_amu=(0.0, 1.0), n_cycles=1,
        is_depth_profile=False, raw_metadata={},
    )
    ds = SpectrumDataset(metadata=meta, mass_axis=np.arange(nb).astype(float), spectra_cube=cube)
    raw = run_tsne(ds, n_components=2, random_state=0, normalize=False)
    norm = run_tsne(ds, n_components=2, random_state=0, normalize=True)
    assert norm.embedding.shape == (h * w, 2)
    assert np.all(np.isfinite(norm.embedding))
    assert not np.allclose(raw.embedding, norm.embedding)
