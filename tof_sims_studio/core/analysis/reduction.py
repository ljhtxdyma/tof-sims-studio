"""Dimensionality reduction for TOF-SIMS spectral data (t-SNE and UMAP)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.manifold import TSNE
from sklearn.decomposition import PCA

from tof_sims_studio.core.data_model import SpectrumDataset


@dataclass
class ReductionResult:
    """Results of dimensionality reduction."""

    embedding: np.ndarray  # (n_pixels, n_components)
    method: str


_PCA_PRE_REDUCTION_DIMS = 50


def _tic_normalize(data_2d: np.ndarray) -> np.ndarray:
    """Per-pixel TIC normalization so the embedding reflects relative composition
    rather than total dose (the standard TOF-SIMS preprocessing for pixel
    embeddings, matching k-means)."""
    tic = data_2d.sum(axis=1, keepdims=True)
    return data_2d / np.where(tic == 0, 1.0, tic)


def _validate_embedding_data(data: np.ndarray, method: str) -> None:
    if data.shape[0] < 3 or data.shape[1] < 1:
        raise ValueError(f"{method} requires at least 3 data points and one mass channel")
    if not np.isfinite(data).all():
        raise ValueError(f"{method} requires finite spectral values")
    # TIC normalization of proportional spectra can differ by a few ULPs.
    # Compare per-channel relative spread, without an absolute floor that
    # would erase meaningful variation in low-abundance mass channels.
    scale = np.max(np.abs(data), axis=0)
    if not np.any(np.ptp(data, axis=0) > 8 * np.finfo(np.float64).eps * scale):
        raise ValueError(f"{method} requires variation in spectral composition between pixels")


def run_tsne(
    dataset: SpectrumDataset,
    n_components: int = 2,
    cycle: int = 0,
    perplexity: float = 30.0,
    random_state: int = 42,
    normalize: bool = True,
) -> ReductionResult:
    """Run t-SNE on the spectra cube.

    Automatically applies PCA pre-reduction to 50 dimensions when
    n_mass_bins > 50, as recommended by sklearn's t-SNE documentation.
    ``normalize`` (default) TIC-normalizes each pixel first so the embedding
    groups by chemistry, not by total dose.
    """
    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    n_cycles, h, w, n_bins = dataset.spectra_cube.shape
    data_2d = dataset.spectra_cube[cycle].reshape(-1, n_bins).astype(np.float64)
    _validate_embedding_data(data_2d, "t-SNE")
    if normalize:
        data_2d = _tic_normalize(data_2d)
        _validate_embedding_data(data_2d, "t-SNE")

    # PCA pre-reduction for high-dimensional data (standard practice)
    if n_bins > _PCA_PRE_REDUCTION_DIMS:
        pca_dims = min(_PCA_PRE_REDUCTION_DIMS, data_2d.shape[1], data_2d.shape[0])
        pca = PCA(n_components=pca_dims, random_state=random_state)
        data_2d = pca.fit_transform(data_2d)

    actual_perplexity = min(perplexity, max(1.0, (data_2d.shape[0] - 1) / 3))

    tsne = TSNE(
        n_components=n_components,
        perplexity=actual_perplexity,
        random_state=random_state,
        metric="euclidean",
    )
    embedding = tsne.fit_transform(data_2d)

    return ReductionResult(embedding=embedding, method="t-SNE")


def run_umap(
    dataset: SpectrumDataset,
    n_components: int = 2,
    cycle: int = 0,
    n_neighbors: int = 15,
    min_dist: float = 0.1,
    random_state: int = 42,
    normalize: bool = True,
) -> ReductionResult:
    """Run UMAP on the spectra cube.

    Requires the `umap-learn` package. ``normalize`` (default) TIC-normalizes each
    pixel first so the embedding groups by chemistry, not by total dose.
    """
    try:
        from umap import UMAP
    except ImportError:
        raise ImportError(
            "umap-learn is required for UMAP reduction. "
            "Install with: pip install umap-learn"
        )

    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    n_cycles, h, w, n_bins = dataset.spectra_cube.shape
    data_2d = dataset.spectra_cube[cycle].reshape(-1, n_bins).astype(np.float64)
    _validate_embedding_data(data_2d, "UMAP")
    if normalize:
        data_2d = _tic_normalize(data_2d)
        _validate_embedding_data(data_2d, "UMAP")

    reducer = UMAP(
        n_components=n_components,
        n_neighbors=n_neighbors,
        min_dist=min_dist,
        random_state=random_state,
    )
    embedding = reducer.fit_transform(data_2d)

    return ReductionResult(embedding=embedding, method="UMAP")
