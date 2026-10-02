"""K-means on TOF-SIMS pixels should segment by chemistry, not by total dose.

Raw k-means on count spectra groups pixels mainly by total intensity (a bright
pixel vs a dim one). TIC normalization (each pixel divided by its total) makes
the clustering reflect relative composition -- the standard preprocessing for
TOF-SIMS image segmentation.
"""
import numpy as np

from tof_sims_studio.core.analysis.clustering import run_kmeans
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


def test_tic_normalization_segments_by_chemistry_under_brightness_gradient():
    # Two regions differ only in the *ratio* of two peaks (60:40 vs 40:60), while
    # a strong vertical dose gradient varies absolute counts. Raw k-means then
    # clusters by dose (top vs bottom); only TIC normalization recovers chemistry.
    rng = np.random.default_rng(0)
    h = w = 16
    n_bins = 2
    cube = np.zeros((1, h, w, n_bins), dtype=np.int64)
    for i in range(h):
        for j in range(w):
            dose = 40.0 + 240.0 * (i / (h - 1))
            comp = np.array([0.6, 0.4]) if j < w // 2 else np.array([0.4, 0.6])
            cube[0, i, j] = rng.poisson(dose * comp)
    ds = _dataset(cube)

    left = np.tile((np.arange(w) < w // 2).astype(float), (h, 1)).ravel()

    def chem_corr(result):
        return abs(np.corrcoef(result.labels[0].ravel(), left)[0, 1])

    raw = run_kmeans(ds, n_clusters=2, normalize=False)
    tic = run_kmeans(ds, n_clusters=2, normalize=True)
    assert chem_corr(tic) > chem_corr(raw) + 0.2
    assert chem_corr(tic) > 0.8  # cleanly recovers the left/right chemistry split
