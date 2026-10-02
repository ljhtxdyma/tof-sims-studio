"""Numerical evidence and lifecycle checks for the shared multivariate pipeline."""
from unittest.mock import Mock

import numpy as np
import pytest

from tof_sims_studio.core.analysis import xpu_backend
from tof_sims_studio.core.analysis.pca import run_pca
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.pipeline import multivariate


def _dataset(cube=None):
    if cube is None:
        cube = np.random.default_rng(42).poisson(5, (2, 3, 4, 6)).astype(float)
    metadata = DatasetMetadata("synthetic.raw", "test", "Positive", 1.0,
                               cube.shape[1:3], (0., 10.), cube.shape[0],
                               cube.shape[0] > 1, {})
    return SpectrumDataset(metadata, np.arange(cube.shape[-1], dtype=float), cube)


@pytest.fixture(autouse=True)
def cpu_backend(monkeypatch):
    """Small synthetic acceptance evidence is for the CPU backend."""
    monkeypatch.setattr(xpu_backend, "_xpu_available", False)


def test_pca_uses_selected_cycle_poisson_scaling_and_preserves_signed_scores():
    dataset = _dataset()
    expected = run_pca(dataset, n_components=3, cycle=1, poisson_scale=True)
    original = dataset.spectra_cube.copy()
    progress = Mock()
    result = multivariate.run_multivariate(dataset, "pca", 3, 1, progress_cb=progress)

    assert result["parameters"]["cycle"] == 1
    assert result["parameters"]["preprocessing"] == "poisson_scaling"
    assert result["summary"]["n_pixels"] == 12
    assert result["summary"]["total_counts"] == float(original[1].sum())
    assert result["summary"]["explained_variance_ratio"] == pytest.approx(
        expected.explained_variance_ratio)
    assert result["summary"]["cumulative_explained_variance"] == pytest.approx(
        expected.explained_variance_ratio.sum())
    for index, row in enumerate(result["images"]):
        assert row["component"] == index
        assert row["kind"] == "score"
        np.testing.assert_allclose(row["image"], expected.get_score_image(index))
        assert row["min"] < 0 < row["max"]
    np.testing.assert_array_equal(dataset.spectra_cube, original)
    assert result["provenance"]["data_representation"] == "loaded_dense_histogram_cube"
    assert result["provenance"]["mass_axis_scope"] == "source_dataset_axis_not_annotation_calibrated"
    assert result["provenance"]["backend"] == "numpy_sklearn_cpu"
    assert result["provenance"]["analyzed_cycle"] == 1
    assert [call.args[0] for call in progress.call_args_list] == [0., .1, .85, 1.]


def test_kmeans_tic_normalization_groups_composition_and_masks_partition_pixels():
    # Dose varies tenfold within both compositions; membership must follow spectra.
    data = np.array([[10, 0, 0], [100, 0, 0], [20, 0, 0],
                     [0, 10, 0], [0, 100, 0], [0, 20, 0]], dtype=float)
    result = multivariate.run_multivariate(_dataset(data.reshape(1, 2, 3, 3)), "kmeans", 2)
    masks = np.stack([row["image"] for row in result["images"]])
    np.testing.assert_array_equal(masks.sum(axis=0), np.ones((2, 3)))
    labels = masks.argmax(axis=0).reshape(-1)
    assert labels[0] == labels[1] == labels[2]
    assert labels[3] == labels[4] == labels[5]
    assert labels[0] != labels[3]
    assert result["summary"]["cluster_sizes"] == [3, 3]
    assert result["summary"]["cluster_fractions"] == [.5, .5]
    assert result["summary"]["inertia"] == pytest.approx(0, abs=1e-12)
    assert result["parameters"]["settings"]["random_state"] == 42
    assert result["parameters"]["preprocessing"] == "tic_normalization"
    assert all(row["kind"] == "cluster" for row in result["images"])
    assert set(np.unique(masks)) == {0, 1}


def test_mcr_reports_measured_error_for_known_nonnegative_mixture():
    spectra = np.array([[8., 4., 0., 0., 1., 0.], [0., 0., 6., 3., 0., 2.]])
    proportion = np.linspace(0, 1, 24)
    concentrations = np.column_stack([proportion, 1 - proportion])
    data = concentrations @ spectra
    result = multivariate.run_multivariate(_dataset(data.reshape(1, 4, 6, 6)), "mcr", 2)
    summary = result["summary"]
    assert 0 <= summary["relative_reconstruction_error"] < .01
    assert 0 <= summary["reconstruction_rmse"] < .1
    assert 1 <= summary["n_iterations"] <= 300
    assert summary["total_counts"] == pytest.approx(data.sum())
    assert result["parameters"]["preprocessing"] == "nonnegative_counts"
    assert len(result["images"]) == 2
    for row in result["images"]:
        assert row["kind"] == "concentration"
        assert row["image"].shape == (4, 6)
        assert row["min"] >= 0


def test_mcr_error_matches_independent_residual_and_checks_cancellation():
    data = np.array([[1., 2.], [3., 5.]])
    concentration = np.array([[1.], [2.]])
    spectra = np.array([[1., 2.]])
    residual = concentration @ spectra - data
    rmse, relative = multivariate._reconstruction_error(data, concentration, spectra, None)
    assert rmse == pytest.approx(np.sqrt(np.mean(residual ** 2)))
    assert relative == pytest.approx(np.linalg.norm(residual) / np.linalg.norm(data))
    with pytest.raises(AnalysisCancelled):
        multivariate._reconstruction_error(data, concentration, spectra, lambda: True)


@pytest.mark.parametrize("scale", [1e-200, 1e200])
def test_mcr_relative_error_remains_finite_for_small_and_large_count_units(scale):
    data = np.array([[1., 2.], [3., 5.]]) * scale
    concentration = np.array([[1.], [2.]])
    spectra = np.array([[1., 2.]]) * scale
    rmse, relative = multivariate._reconstruction_error(data, concentration, spectra, None)
    assert rmse / scale == pytest.approx(np.sqrt(.5))
    assert relative == pytest.approx(np.sqrt(2. / 39.))


@pytest.mark.parametrize("algorithm", ["pca", "kmeans", "mcr"])
@pytest.mark.parametrize("bad", [np.nan, np.inf, -1.])
def test_rejects_invalid_counts_before_fitting(monkeypatch, algorithm, bad):
    dataset = _dataset()
    dataset.spectra_cube[0, 0, 0, 0] = bad
    fit = Mock(side_effect=AssertionError("fit must not start"))
    monkeypatch.setattr(multivariate, f"run_{algorithm}", fit)
    with pytest.raises(ValueError, match="finite, nonnegative"):
        multivariate.run_multivariate(dataset, algorithm, 2)
    fit.assert_not_called()


@pytest.mark.parametrize("algorithm", ["pca", "kmeans", "mcr"])
def test_all_zero_data_is_rejected(algorithm):
    with pytest.raises(ValueError, match="all zero"):
        multivariate.run_multivariate(_dataset(np.zeros((1, 2, 3, 4))), algorithm, 2)


def test_constant_pca_cannot_publish_nan_variance():
    with pytest.raises(ValueError, match="variation"):
        multivariate.run_multivariate(_dataset(np.ones((1, 2, 3, 4))), "pca", 2)


@pytest.mark.parametrize("axis", [[0., 1., np.inf, 3., 4., 5.],
                                   [-1., 0., 1., 2., 3., 4.],
                                   [0., 1., 1., 3., 4., 5.],
                                   [0., 2., 1., 3., 4., 5.]])
def test_invalid_mass_axis_is_rejected(axis):
    dataset = _dataset()
    dataset.mass_axis = np.array(axis)
    with pytest.raises(ValueError, match="mass axis must be finite"):
        multivariate.run_multivariate(dataset)


@pytest.mark.parametrize("algorithm,count,cycle", [
    ("tsne", 2, 0), ([], 2, 0), ("pca", 0, 0), ("pca", 11, 0),
    ("pca", True, 0), ("pca", 1.5, 0), ("pca", "2", 0),
    ("pca", 2, -1), ("pca", 2, 2), ("pca", 2, True), ("pca", 2, .5),
    ("pca", 7, 0), ("mcr", 7, 0),
])
def test_invalid_parameters_are_rejected_cheaply(algorithm, count, cycle):
    with pytest.raises(ValueError):
        multivariate.validate_multivariate_input(_dataset(), algorithm, count, cycle)


@pytest.mark.parametrize("change", ["streaming", "shape", "axis_shape", "object", "complex"])
def test_unsupported_dense_representations_are_rejected(change):
    dataset = _dataset()
    if change == "streaming":
        dataset.spectra_cube = None
    elif change == "shape":
        dataset.spectra_cube = dataset.spectra_cube[0]
    elif change == "axis_shape":
        dataset.mass_axis = dataset.mass_axis[:-1]
    else:
        dataset.spectra_cube = dataset.spectra_cube.astype(change)
    with pytest.raises(ValueError):
        multivariate.validate_multivariate_input(dataset, "pca", 2, 0)


@pytest.mark.parametrize("shape,algorithm,count,message", [
    ((1, 1, 1, 2), "pca", 1, "two pixel"),
    ((1, 1, 2, 3), "kmeans", 3, "dimensions"),
    ((1, 320, 400, 501), "pca", 2, "spectral-value limit"),
    ((1, 500, 500, 10), "pca", 10, "spatial-value limit"),
    ((1, 1, 2049, 2049), "mcr", 2, "full SVD"),
])
def test_resource_and_dimension_limits_without_allocating_large_arrays(shape, algorithm, count, message):
    cube = np.broadcast_to(np.array(1., dtype=float), shape)
    with pytest.raises(ValueError, match=message):
        multivariate.validate_multivariate_input(_dataset(cube), algorithm, count, 0)


def test_validation_does_not_scan_counts_and_execution_only_reads_selected_cycle():
    dataset = _dataset()
    dataset.spectra_cube[1] = np.nan
    multivariate.validate_multivariate_input(dataset, "pca", 2, 1)
    result = multivariate.run_multivariate(dataset, "pca", np.int64(2), np.int64(0))
    assert result["parameters"]["count"] == 2
    assert result["summary"]["total_counts"] == dataset.spectra_cube[0].sum()


def test_xpu_pca_full_svd_is_bounded_before_fit(monkeypatch):
    monkeypatch.setattr(xpu_backend, "_xpu_available", True)
    fit = Mock(side_effect=AssertionError("large native SVD must not start"))
    monkeypatch.setattr(multivariate, "run_pca", fit)
    cube = np.broadcast_to(np.array(1.), (1, 1, 2049, 2049))
    with pytest.raises(ValueError, match="XPU PCA full SVD"):
        multivariate.run_multivariate(_dataset(cube), "pca", 2)
    fit.assert_not_called()


def test_zero_count_pixels_and_unoccupied_clusters_are_explicit():
    cube = np.zeros((1, 2, 3, 2))
    cube[0, 0] = [3., 1.]
    with pytest.warns(UserWarning, match="distinct clusters"):
        result = multivariate.run_multivariate(_dataset(cube), "kmeans", 3)
    assert result["summary"]["zero_count_pixels"] == 3
    assert result["summary"]["occupied_clusters"] == 2
    assert sum(result["summary"]["cluster_sizes"]) == 6
    assert "zero_count_pixels_included" in result["warnings"]
    assert "unoccupied_clusters" in result["warnings"]


@pytest.mark.parametrize("algorithm", ["pca", "kmeans", "mcr"])
def test_cancellation_before_fit_never_calls_kernel(monkeypatch, algorithm):
    fit = Mock()
    monkeypatch.setattr(multivariate, f"run_{algorithm}", fit)
    cancelled = False

    def progress(fraction, message):
        nonlocal cancelled
        if fraction == .1:
            cancelled = True

    with pytest.raises(AnalysisCancelled):
        multivariate.run_multivariate(_dataset(), algorithm, 2,
                                      should_cancel=lambda: cancelled, progress_cb=progress)
    fit.assert_not_called()


@pytest.mark.parametrize("algorithm", ["pca", "kmeans", "mcr"])
def test_cancellation_during_native_fit_discards_result(monkeypatch, algorithm):
    cancelled = False

    def fit(*args, **kwargs):
        nonlocal cancelled
        cancelled = True
        return object()

    monkeypatch.setattr(multivariate, f"run_{algorithm}", fit)
    with pytest.raises(AnalysisCancelled):
        multivariate.run_multivariate(_dataset(), algorithm, 2,
                                      should_cancel=lambda: cancelled)


def test_cancellation_at_completion_cannot_publish_images():
    cancelled = False

    def progress(fraction, message):
        nonlocal cancelled
        if fraction == 1:
            cancelled = True

    with pytest.raises(AnalysisCancelled):
        multivariate.run_multivariate(_dataset(), "pca", 2,
                                      should_cancel=lambda: cancelled, progress_cb=progress)
