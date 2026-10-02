"""Validated, UI-independent multivariate analysis of a loaded dense cube.

The shared core kernels own fitting and preprocessing. This layer describes the
selected input, checks resource bounds, and publishes quantitative evidence with
unscaled numerical images. Streaming spectra and pre-integrated volume channels
are not substitutes for a spatial spectral cube.
"""
from __future__ import annotations

from collections.abc import Callable
from numbers import Integral
from typing import Any

import numpy as np

from tof_sims_studio.core.analysis.clustering import run_kmeans
from tof_sims_studio.core.analysis.mcr import run_mcr
from tof_sims_studio.core.analysis.pca import run_pca
from tof_sims_studio.core.analysis.xpu_backend import is_xpu_available
from tof_sims_studio.core.cancellation import CancelCheck, raise_if_cancelled
from tof_sims_studio.core.data_model import SpectrumDataset


MAX_INPUT_VALUES = 64_000_000
MAX_IMAGE_VALUES = 2_000_000
MAX_FULL_SVD_DIMENSION = 2048
ProgressCallback = Callable[[float, str], None]


def validate_multivariate_input(
    dataset: SpectrumDataset,
    algorithm: str,
    count: int,
    cycle: int,
) -> None:
    """Check parameters, dense-array shape and budgets without scanning counts.

    The computational entry point separately checks finite, nonnegative values.
    The selected cycle, rather than every stored cycle, determines the budget.
    """
    if not isinstance(algorithm, str) or algorithm not in {"pca", "kmeans", "mcr"}:
        raise ValueError("algorithm must be pca, kmeans or mcr")
    if isinstance(count, bool) or not isinstance(count, Integral) or not 1 <= count <= 10:
        raise ValueError("count must be an integer from 1 to 10")
    if isinstance(cycle, bool) or not isinstance(cycle, Integral) or cycle < 0:
        raise ValueError("cycle must be a nonnegative integer")
    cube = dataset.spectra_cube
    axis = dataset.mass_axis
    if cube is None or axis is None:
        raise ValueError("Multivariate analysis requires a loaded dense spectra cube and mass axis")
    if not isinstance(cube, np.ndarray) or cube.ndim != 4 or min(cube.shape) < 1:
        raise ValueError("spectra cube must have nonempty (cycles, height, width, mass bins) dimensions")
    if not isinstance(axis, np.ndarray) or axis.ndim != 1 or axis.size != cube.shape[-1]:
        raise ValueError("mass axis must be one-dimensional and match the spectra cube mass bins")
    if cube.dtype.kind not in "iuf" or axis.dtype.kind not in "iuf":
        raise ValueError("spectra cube and mass axis must contain real numeric values")
    n_cycles, height, width, n_bins = cube.shape
    if cycle >= n_cycles:
        raise ValueError(f"cycle index must be less than {n_cycles}")
    n_pixels = height * width
    if algorithm == "pca" and n_pixels < 2:
        raise ValueError("PCA requires at least two pixel spectra")
    max_count = n_pixels if algorithm == "kmeans" else min(n_pixels, n_bins)
    if count > max_count:
        raise ValueError(f"count exceeds the supported input dimensions (maximum {max_count})")
    if n_pixels * n_bins > MAX_INPUT_VALUES:
        raise ValueError(f"selected cycle exceeds the {MAX_INPUT_VALUES:,} spectral-value limit")
    if n_pixels * count > MAX_IMAGE_VALUES:
        raise ValueError(f"requested images exceed the {MAX_IMAGE_VALUES:,} spatial-value limit")
    if algorithm == "mcr" and min(n_pixels, n_bins) > MAX_FULL_SVD_DIMENSION:
        raise ValueError(f"MCR full SVD requires its smaller matrix dimension to be at most {MAX_FULL_SVD_DIMENSION}")


def _image(label: str, kind: str, values: np.ndarray, component: int) -> dict[str, Any]:
    image = np.asarray(values)
    if not np.isfinite(image).all():
        raise ValueError("Multivariate analysis produced nonfinite image values")
    return {"label": label, "kind": kind, "image": image, "component": component,
            "min": float(image.min()), "max": float(image.max())}


def _reconstruction_error(data, concentrations, spectra, should_cancel):
    """Compute MCR residual evidence in bounded blocks, in original count units."""
    squared_error = 0.0
    squared_signal = 0.0
    scale = float(np.max(data))
    rows_per_block = max(1, 1_000_000 // data.shape[1])
    for start in range(0, data.shape[0], rows_per_block):
        raise_if_cancelled(should_cancel)
        block = np.asarray(data[start:start + rows_per_block], dtype=np.float64)
        residual = (concentrations[start:start + rows_per_block] @ spectra - block) / scale
        block = block / scale
        squared_error += float(np.sum(residual * residual))
        squared_signal += float(np.sum(block * block))
    rmse = float(np.sqrt(squared_error / data.size) * scale)
    relative_error = float(np.sqrt(squared_error / squared_signal))
    if not np.isfinite([rmse, relative_error]).all():
        raise ValueError("MCR reconstruction evidence is nonfinite; input counts exceed numerical range")
    return rmse, relative_error


def run_multivariate(
    dataset: SpectrumDataset,
    algorithm: str = "pca",
    count: int = 3,
    cycle: int = 0,
    should_cancel: CancelCheck | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Fit one selected cycle and return images, settings, evidence and provenance.

    Cancellation is checked before and after native fits, and while producing
    summaries. The shared kernels do not expose an interrupt inside their fit.
    Image component indices and the input cycle index are zero-based. Cluster
    images are binary membership masks, never interpolated numeric labels.
    """
    def progress(fraction: float, message: str) -> None:
        raise_if_cancelled(should_cancel)
        if progress_cb is not None:
            progress_cb(fraction, message)
        raise_if_cancelled(should_cancel)

    progress(0.0, "Validating multivariate input")
    validate_multivariate_input(dataset, algorithm, count, cycle)
    count, cycle = int(count), int(cycle)
    cube, axis = dataset.spectra_cube, dataset.mass_axis
    if (not np.isfinite(axis).all() or np.any(axis < 0)
            or np.any(axis[1:] <= axis[:-1])):
        raise ValueError("mass axis must be finite, nonnegative and strictly increasing")
    n_cycles, height, width, n_bins = cube.shape
    data = cube[cycle].reshape(-1, n_bins)
    rows_per_block = max(1, 1_000_000 // n_bins)
    total_counts, zero_count_pixels = 0.0, 0
    for start in range(0, data.shape[0], rows_per_block):
        raise_if_cancelled(should_cancel)
        block = data[start:start + rows_per_block]
        if not np.isfinite(block).all() or np.any(block < 0):
            raise ValueError("Multivariate analysis requires finite, nonnegative spectral counts")
        total_counts += float(np.sum(block, dtype=np.float64))
        zero_count_pixels += int(np.count_nonzero(~np.any(block > 0, axis=1)))
    if total_counts == 0:
        raise ValueError("Cannot run multivariate analysis on all zero counts")
    if not np.isfinite(total_counts):
        raise ValueError("Total counts exceed finite numerical range")

    warnings = []
    if zero_count_pixels:
        warnings.append("zero_count_pixels_included")
    summary = {"n_pixels": height * width, "n_mass_bins": n_bins,
               "total_counts": total_counts, "zero_count_pixels": zero_count_pixels}
    backend = "torch_xpu" if is_xpu_available() else "numpy_sklearn_cpu"
    if (algorithm == "pca" and backend == "torch_xpu"
            and min(data.shape) > MAX_FULL_SVD_DIMENSION):
        raise ValueError(f"XPU PCA full SVD requires its smaller matrix dimension to be at most {MAX_FULL_SVD_DIMENSION}")
    progress(0.1, f"Fitting {algorithm.upper()}")
    if algorithm == "pca":
        fitted = run_pca(dataset, n_components=count, cycle=cycle,
                         standardize=False, poisson_scale=True)
        progress(0.85, "Summarizing PCA components")
        ratios = np.asarray(fitted.explained_variance_ratio, dtype=np.float64)
        if not np.isfinite(ratios).all():
            raise ValueError("PCA produced nonfinite explained variance")
        summary.update(explained_variance_ratio=ratios.tolist(),
                       cumulative_explained_variance=float(ratios.sum()))
        images = [_image(f"PC {i + 1}", "score", fitted.get_score_image(i), i)
                  for i in range(count)]
        preprocessing = "poisson_scaling"
        settings = {"poisson_scale": True, "standardize": False,
                    "solver": "shared_core_auto", "random_state": None}
    elif algorithm == "kmeans":
        fitted = run_kmeans(dataset, n_clusters=count, cycle=cycle,
                            normalize=True, random_state=42, max_iter=300)
        progress(0.85, "Summarizing K-Means clusters")
        labels = fitted.labels[0]
        sizes = np.bincount(labels.reshape(-1), minlength=count).tolist()
        if not np.isfinite(fitted.inertia):
            raise ValueError("K-Means produced nonfinite inertia")
        summary.update(inertia=float(fitted.inertia), cluster_sizes=sizes,
                       cluster_fractions=[size / data.shape[0] for size in sizes],
                       occupied_clusters=int(np.count_nonzero(sizes)))
        if any(size == 0 for size in sizes):
            warnings.append("unoccupied_clusters")
        images = [_image(f"Cluster {i + 1}", "cluster", (labels == i).astype(np.uint8), i)
                  for i in range(count)]
        preprocessing = "tic_normalization"
        settings = {"normalize": True, "random_state": 42, "max_iter": 300, "n_init": 10}
    else:
        fitted = run_mcr(dataset, n_components=count, cycle=cycle, max_iter=300, tol=1e-4)
        progress(0.85, "Computing MCR reconstruction evidence")
        concentrations = fitted.concentrations[0].reshape(-1, count)
        rmse, relative_error = _reconstruction_error(
            data, concentrations, fitted.spectra, should_cancel)
        summary.update(n_iterations=int(fitted.n_iterations), reconstruction_rmse=rmse,
                       relative_reconstruction_error=relative_error)
        if fitted.n_iterations >= 300:
            warnings.append("mcr_iteration_limit_reached")
        images = [_image(f"Component {i + 1}", "concentration",
                         fitted.concentrations[0, :, :, i], i) for i in range(count)]
        preprocessing = "nonnegative_counts"
        settings = {"max_iter": 300, "tol": 1e-4, "initialization": "absolute_svd",
                    "random_state": 42, "nonnegative": True}

    result = {
        "algorithm": algorithm,
        "parameters": {"cycle": cycle, "count": count,
                       "preprocessing": preprocessing, "settings": settings},
        "summary": summary,
        "provenance": {
            "source_path": str(dataset.metadata.source_path),
            "data_representation": "loaded_dense_histogram_cube",
            "mass_axis_scope": "source_dataset_axis_not_annotation_calibrated",
            "mass_range_amu": [float(axis[0]), float(axis[-1])],
            "spatial_shape": [height, width], "available_cycles": n_cycles,
            "analyzed_cycle": cycle, "backend": backend,
            "limitations": [
                "Analysis uses the loaded histogram mass bins for one cycle; it does not re-read raw events.",
                "Mass ranges use the original reader dataset axis; display/annotation calibration is not applied to these source bins.",
                "Components and clusters are exploratory patterns, not molecular identifications.",
                "Cancellation takes effect before or after the shared native fit, not inside it.",
            ],
        },
        "images": images,
        "warnings": warnings,
    }
    progress(1.0, "Multivariate analysis complete")
    return result
