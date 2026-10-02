"""Principal Component Analysis for TOF-SIMS spectral data."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.decomposition import PCA

from tof_sims_studio.core.data_model import SpectrumDataset
from tof_sims_studio.core.analysis.xpu_backend import is_xpu_available, xpu_pca


@dataclass
class PCAResult:
    """Results of PCA analysis on a TOF-SIMS dataset."""

    scores: np.ndarray       # (1, H, W, n_components)
    loadings: np.ndarray     # (n_components, n_mass_bins)
    explained_variance_ratio: np.ndarray  # (n_components,)
    mass_axis: np.ndarray    # (n_mass_bins,)

    def get_score_image(self, component: int, cycle: int = 0) -> np.ndarray:
        """Get the score map for a specific component as a 2D image."""
        return self.scores[cycle, :, :, component]


def run_pca(
    dataset: SpectrumDataset,
    n_components: int = 5,
    cycle: int = 0,
    standardize: bool = False,
    poisson_scale: bool = True,
) -> PCAResult:
    """Run PCA on the spectra cube of a dataset.

    ``poisson_scale`` (default, the established TOF-SIMS preprocessing of Keenan &
    Kotula 2004) weights the data matrix by ``1/sqrt(row_mean * col_mean)`` before
    PCA so the count noise has roughly uniform variance -- otherwise PCA is driven
    by the most intense peaks and the Poisson noise floor, burying weak chemistry.
    Scores and loadings are returned un-weighted so they read as concentration
    maps and spectra.
    """
    if dataset.spectra_cube is None or dataset.mass_axis is None:
        raise ValueError("Dataset has no spectra data")

    n_cycles, h, w, n_bins = dataset.spectra_cube.shape

    # Flatten to (n_pixels, n_mass_bins)
    data_2d = dataset.spectra_cube[cycle].reshape(-1, n_bins).astype(np.float64)
    if data_2d.shape[0] < 2 or n_bins < 1:
        raise ValueError("PCA requires at least two pixel spectra and one mass channel")
    if not np.isfinite(data_2d).all():
        raise ValueError("PCA requires finite spectral values")
    if poisson_scale and np.any(data_2d < 0):
        raise ValueError("Poisson-scaled PCA requires nonnegative counts")

    row_w = col_w = None
    if poisson_scale:
        row_w = np.sqrt(np.maximum(data_2d.mean(axis=1), 1e-12))   # per-pixel
        col_w = np.sqrt(np.maximum(data_2d.mean(axis=0), 1e-12))   # per-mass-channel
        work = data_2d / (row_w[:, np.newaxis] * col_w[np.newaxis, :])
    elif standardize:
        std = data_2d.std(axis=1, keepdims=True)
        std = np.where(std == 0, 1.0, std)
        work = data_2d / std
    else:
        work = data_2d

    if not np.isfinite(work).all() or not np.any(work != work[0]):
        raise ValueError("PCA requires finite variation between pixel spectra")

    # Use XPU if available, otherwise sklearn
    if is_xpu_available():
        scores_2d, loadings, evr = xpu_pca(work, n_components)
    else:
        pca = PCA(n_components=n_components)
        scores_2d = pca.fit_transform(work)
        loadings = pca.components_
        evr = pca.explained_variance_ratio_

    if poisson_scale:
        # Un-weight back to count space so scores ~ concentrations, loadings ~ spectra.
        scores_2d = scores_2d * row_w[:, np.newaxis]
        loadings = loadings * col_w[np.newaxis, :]

    # Reshape scores back to (H, W, n_components)
    scores_img = scores_2d.reshape(h, w, n_components)

    return PCAResult(
        scores=scores_img[np.newaxis, ...],
        loadings=loadings,
        explained_variance_ratio=evr,
        mass_axis=dataset.mass_axis,
    )
