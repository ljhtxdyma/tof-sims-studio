"""Multivariate Curve Resolution via Alternating Least Squares (MCR-ALS)."""
from __future__ import annotations

from dataclasses import dataclass
import warnings

import numpy as np
from sklearn.decomposition import NMF
from sklearn.exceptions import ConvergenceWarning

from tof_sims_studio.core.data_model import SpectrumDataset
from tof_sims_studio.core.analysis.xpu_backend import is_xpu_available, xpu_svd, xpu_nmf


@dataclass
class MCRResult:
    """Results of MCR-ALS analysis."""

    concentrations: np.ndarray  # (n_cycles, H, W, n_components)
    spectra: np.ndarray         # (n_components, n_mass_bins)
    n_components: int
    n_iterations: int


def run_mcr(
    dataset: SpectrumDataset,
    n_components: int = 3,
    cycle: int = 0,
    max_iter: int = 300,
    tol: float = 1e-4,
) -> MCRResult:
    """Run MCR-ALS on the spectra cube.

    Decomposes D ~= C @ S^T where:
    - D is (n_pixels, n_mass_bins) data matrix
    - C is (n_pixels, n_components) concentration matrix (non-negative)
    - S is (n_mass_bins, n_components) spectra matrix (non-negative)
    """
    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    n_cycles, h, w, n_bins = dataset.spectra_cube.shape
    data = dataset.spectra_cube[cycle].reshape(-1, n_bins).astype(np.float64)

    if data.max() == 0:
        raise ValueError("Cannot run MCR on empty dataset (all zero counts)")

    n_components = min(n_components, *data.shape)

    # Initialize via truncated SVD (positive shift)
    if is_xpu_available():
        u, s, vt = xpu_svd(data, n_components)
    else:
        u, s, vt = np.linalg.svd(data, full_matrices=False)
        u = u[:, :n_components]
        s = s[:n_components]
        vt = vt[:n_components, :]

    W_init = np.abs(u * s[np.newaxis, :])
    H_init = np.abs(vt)

    # NMF iteration
    if is_xpu_available():
        C, St, n_iter = xpu_nmf(data, n_components, W_init, H_init, max_iter, tol)
    else:
        model = NMF(
            n_components=n_components,
            init="custom",
            max_iter=max_iter,
            tol=tol,
            random_state=42,
            l1_ratio=0,
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ConvergenceWarning)
            C = model.fit_transform(data, W=W_init, H=H_init)
        St = model.components_
        n_iter = model.n_iter_

    C_img = C.reshape(h, w, n_components)

    return MCRResult(
        concentrations=C_img[np.newaxis, ...],
        spectra=St,
        n_components=n_components,
        n_iterations=n_iter,
    )
