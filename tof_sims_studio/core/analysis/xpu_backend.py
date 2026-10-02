"""XPU-accelerated analysis backend using PyTorch.

Provides drop-in replacements for sklearn operations that run on Intel XPU
when available, with automatic fallback to CPU/sklearn.
"""
from __future__ import annotations

# Fixed Python probe argv with shell disabled and no user-provided command text.
import subprocess  # nosec B404
import sys

import numpy as np

_xpu_available: bool | None = None


def is_xpu_available() -> bool:
    """Check whether Intel XPU is usable (cached after first call).

    Uses a subprocess probe to avoid crashing the main process if the
    GPU driver fails to initialize in the current environment.
    """
    global _xpu_available
    if _xpu_available is not None:
        return _xpu_available
    try:
        result = subprocess.run(  # nosec B603
            [sys.executable, "-c", "import torch; print(torch.xpu.is_available())"],
            capture_output=True,
            shell=False,
            text=True,
            timeout=15,
        )
        _xpu_available = result.returncode == 0 and "True" in result.stdout
    except Exception:
        _xpu_available = False
    return _xpu_available


def _to_xpu(data: np.ndarray):
    """Move numpy array to XPU as float32 torch tensor."""
    import torch
    return torch.from_numpy(data).float().to("xpu")


def _to_numpy(tensor) -> np.ndarray:
    """Move torch tensor back to numpy float64 array."""
    return tensor.detach().cpu().numpy().astype(np.float64)


def xpu_pca(data: np.ndarray, n_components: int):
    """PCA via truncated SVD on XPU.

    Returns (scores, loadings, explained_variance_ratio) matching sklearn.
    """
    import torch

    X = _to_xpu(data)
    n_samples, n_features = X.shape

    # Center
    mean = X.mean(dim=0)
    X_centered = X - mean

    # Economy SVD
    U, S, Vh = torch.linalg.svd(X_centered, full_matrices=False)
    total_var = (S ** 2).sum()
    U = U[:, :n_components]
    S = S[:n_components]
    Vh = Vh[:n_components, :]

    # Scores = U * S
    scores = U * S.unsqueeze(0)

    # Explained variance ratio
    explained_variance_ratio = torch.where(
        total_var > 0, S ** 2 / total_var, torch.zeros_like(S)
    ).cpu().numpy()

    return _to_numpy(scores), _to_numpy(Vh), explained_variance_ratio


def xpu_kmeans(
    data: np.ndarray,
    n_clusters: int,
    max_iter: int = 300,
    n_init: int = 10,
    random_state: int = 42,
):
    """K-Means clustering on XPU via Lloyd's algorithm.

    Returns (labels, cluster_centers, inertia).
    """
    import torch

    X = _to_xpu(data)
    n_samples, n_features = X.shape
    device = X.device
    generator = torch.Generator(device=device).manual_seed(random_state)
    if not 1 <= n_clusters <= n_samples or n_init < 1 or max_iter < 1:
        raise ValueError("k-means requires valid cluster, initialization and iteration counts")

    best_inertia = float("inf")
    best_labels = None
    best_centroids = None

    for init_idx in range(n_init):
        # K-means++ initialization
        centroids = torch.zeros(n_clusters, n_features, device=device)
        idx = torch.randint(n_samples, (1,), device=device, generator=generator)
        centroids[0] = X[idx[0]]

        for k in range(1, n_clusters):
            dists = torch.cdist(X, centroids[:k])  # (n, k)
            min_dists = dists.min(dim=1).values  # (n,)
            # K-means++ samples in proportion to squared nearest distances.
            # Once all distinct points are represented, repeated centers are
            # legitimate; dividing their zero distances would create NaN.
            weights = min_dists.square()
            weight_sum = weights.sum()
            if bool(weight_sum > 0):
                idx = torch.multinomial(weights / weight_sum, 1, generator=generator)
            else:
                idx = torch.randint(n_samples, (1,), device=device, generator=generator)
            centroids[k] = X[idx[0]]

        # Lloyd iterations
        for _ in range(max_iter):
            dists = torch.cdist(X, centroids)
            labels = dists.argmin(dim=1)

            new_centroids = torch.zeros_like(centroids)
            for k in range(n_clusters):
                mask = labels == k
                if mask.any():
                    new_centroids[k] = X[mask].mean(dim=0)
                else:
                    new_centroids[k] = centroids[k]

            if torch.allclose(centroids, new_centroids, atol=1e-6):
                centroids = new_centroids
                break
            centroids = new_centroids

        # Inertia
        dists = torch.cdist(X, centroids)
        labels = dists.argmin(dim=1)
        inertia = dists.gather(1, labels.unsqueeze(1)).square().sum().item()

        if inertia < best_inertia:
            best_inertia = inertia
            best_labels = labels.clone()
            best_centroids = centroids.clone()

    return _to_numpy(best_labels).astype(np.int64), _to_numpy(best_centroids), best_inertia


def xpu_svd(data: np.ndarray, n_components: int):
    """Truncated SVD on XPU for MCR initialization.

    Returns (U, S, Vh) truncated to n_components.
    """
    import torch

    X = _to_xpu(data)
    U, S, Vh = torch.linalg.svd(X, full_matrices=False)
    return (
        _to_numpy(U[:, :n_components]),
        _to_numpy(S[:n_components]),
        _to_numpy(Vh[:n_components, :]),
    )


def xpu_nmf(
    data: np.ndarray,
    n_components: int,
    W_init: np.ndarray,
    H_init: np.ndarray,
    max_iter: int = 50,
    tol: float = 1e-4,
):
    """NMF via multiplicative updates on XPU.

    Returns (W, H, n_iterations).
    """
    import torch

    W = torch.from_numpy(W_init).float().to("xpu")
    H = torch.from_numpy(H_init).float().to("xpu")
    X = torch.from_numpy(data).float().to("xpu")

    eps = 1e-10
    prev_cost = float("inf")
    n_iter = 0

    for i in range(max_iter):
        # Update H: H *= (W^T X) / (W^T W H + eps)
        numerator_H = W.T @ X
        denominator_H = W.T @ W @ H + eps
        H = H * (numerator_H / denominator_H)

        # Update W: W *= (X H^T) / (W H H^T + eps)
        numerator_W = X @ H.T
        denominator_W = W @ H @ H.T + eps
        W = W * (numerator_W / denominator_W)

        # Check convergence
        cost = torch.norm(X - W @ H).item()
        if abs(prev_cost - cost) / max(prev_cost, eps) < tol:
            n_iter = i + 1
            break
        prev_cost = cost
        n_iter = i + 1

    return _to_numpy(W), _to_numpy(H), n_iter
