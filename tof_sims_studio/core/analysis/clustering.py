"""K-means clustering for TOF-SIMS spectral data."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.cluster import KMeans

from tof_sims_studio.core.data_model import SpectrumDataset
from tof_sims_studio.core.analysis.xpu_backend import is_xpu_available, xpu_kmeans


@dataclass
class KMeansResult:
    """Results of k-means clustering."""

    labels: np.ndarray           # (n_cycles, H, W), cluster label per pixel
    cluster_centers: np.ndarray  # (n_clusters, n_mass_bins)
    inertia: float
    n_clusters: int


def run_kmeans(
    dataset: SpectrumDataset,
    n_clusters: int = 5,
    cycle: int = 0,
    max_iter: int = 300,
    random_state: int = 42,
    return_elbow: bool = False,
    elbow_range: tuple[int, int] = (2, 10),
    normalize: bool = True,
) -> KMeansResult | tuple[np.ndarray, np.ndarray]:
    """Run k-means clustering on the spectra cube.

    ``normalize`` (default) TIC-normalizes each pixel (divide by its total counts)
    so pixels cluster by *relative composition* rather than by total dose -- the
    standard preprocessing for TOF-SIMS image segmentation. Without it the
    dominant split is bright-vs-dim, not chemistry.
    """
    if dataset.spectra_cube is None:
        raise ValueError("Dataset has no spectra data")

    n_cycles, h, w, n_bins = dataset.spectra_cube.shape
    data_2d = dataset.spectra_cube[cycle].reshape(-1, n_bins).astype(np.float64)

    if normalize:
        tic = data_2d.sum(axis=1, keepdims=True)
        data_2d = data_2d / np.where(tic == 0, 1.0, tic)

    if return_elbow:
        k_min, k_max = elbow_range
        ks = list(range(k_min, k_max + 1))
        inertias = []
        for k in ks:
            if is_xpu_available():
                _, _, inertia = xpu_kmeans(data_2d, k, max_iter=max_iter, random_state=random_state)
            else:
                km = KMeans(n_clusters=k, max_iter=max_iter, random_state=random_state, n_init=10)
                km.fit(data_2d)
                inertia = km.inertia_
            inertias.append(inertia)
        return np.array(ks), np.array(inertias)

    if is_xpu_available():
        labels_1d, cluster_centers, inertia = xpu_kmeans(
            data_2d, n_clusters, max_iter=max_iter, random_state=random_state
        )
    else:
        km = KMeans(n_clusters=n_clusters, max_iter=max_iter, random_state=random_state, n_init=10)
        labels_1d = km.fit_predict(data_2d)
        cluster_centers = km.cluster_centers_
        inertia = float(km.inertia_)

    labels_img = labels_1d.reshape(h, w)

    return KMeansResult(
        labels=labels_img[np.newaxis, ...],
        cluster_centers=cluster_centers,
        inertia=float(inertia),
        n_clusters=n_clusters,
    )
