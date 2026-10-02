"""Poisson-scaled PCA for TOF-SIMS (Keenan & Kotula, Surf. Interface Anal. 2004).

TOF-SIMS pixel spectra are Poisson-distributed counts; without variance
stabilization PCA is dominated by the most intense peaks and the Poisson noise
floor, burying weak-but-real chemistry. Poisson scaling weights the data matrix
by 1/sqrt(row_mean * col_mean) before PCA, which is the established preprocessing
for TOF-SIMS multivariate analysis.
"""
import numpy as np

from tof_sims_studio.core.analysis.pca import run_pca
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset


def _dataset(cube):
    meta = DatasetMetadata(
        source_path="/tmp/t.raw", instrument="test", polarity="Positive",
        pixel_size_um=1.0, image_shape=cube.shape[1:3], mass_range_amu=(0.0, 1.0),
        n_cycles=1, is_depth_profile=False, raw_metadata={},
    )
    return SpectrumDataset(
        metadata=meta, mass_axis=np.arange(cube.shape[-1]).astype(float), spectra_cube=cube
    )


def _best_pattern_corr(result, pattern_flat):
    n = result.loadings.shape[0]
    return max(
        abs(np.corrcoef(result.scores[0, :, :, c].ravel(), pattern_flat)[0, 1])
        for c in range(n)
    )


def test_poisson_scaling_recovers_weak_component():
    rng = np.random.default_rng(0)
    h = w = 16
    n_bins = 24
    left = np.zeros((h, w))
    left[:, : w // 2] = 1.0  # weak component lives in the left half
    bg = np.zeros(n_bins)
    bg[0:4] = 250.0          # dominant high-intensity background channels
    weak = np.zeros(n_bins)
    weak[10:13] = 9.0        # weak structured component
    cube = np.zeros((1, h, w, n_bins), dtype=np.int64)
    for i in range(h):
        for j in range(w):
            cube[0, i, j] = rng.poisson(bg + left[i, j] * weak)
    ds = _dataset(cube)

    flat = left.ravel()
    raw = run_pca(ds, n_components=3, poisson_scale=False)
    poisson = run_pca(ds, n_components=3, poisson_scale=True)
    # Poisson scaling recovers the weak left-half pattern markedly better.
    assert _best_pattern_corr(poisson, flat) > _best_pattern_corr(raw, flat) + 0.15


def test_poisson_pca_shapes_and_variance_valid():
    cube = np.random.default_rng(1).integers(0, 80, size=(1, 10, 10, 40))
    res = run_pca(_dataset(cube), n_components=4, poisson_scale=True)
    assert res.scores.shape == (1, 10, 10, 4)
    assert res.loadings.shape == (4, 40)
    assert 0.0 < res.explained_variance_ratio.sum() <= 1.0 + 1e-9
