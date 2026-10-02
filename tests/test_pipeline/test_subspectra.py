"""Full-resolution sub-spectra, explicit axes and exact spatial reductions."""
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.pipeline.subspectra import (
    derive_subspectrum, spectrum_csv, subspectrum_context, validate_subspectrum_request,
)


@pytest.fixture
def dataset():
    cube = np.arange(1, 2 * 3 * 4 * 5 + 1, dtype=np.int32).reshape(2, 3, 4, 5)
    metadata = DatasetMetadata("synthetic.imzML", "test", "Positive", 1., (3, 4),
                               (1., 5.), 2, False, {})
    return SpectrumDataset(metadata, np.arange(1., 6.), cube)


def test_display_crop_keeps_current_high_resolution_axis_and_original_counts(dataset):
    annotation = SimpleNamespace(mass_axis=np.arange(10., 20., .25),
                                 intensity=np.arange(40., dtype=float),
                                 calibration={"status": "applied"})
    source = annotation.intensity.copy()
    result = derive_subspectrum(dataset, annotation=annotation, mass_range=(12., 14.))
    mask = (annotation.mass_axis >= 12.) & (annotation.mass_axis <= 14.)
    np.testing.assert_array_equal(result["mass"], annotation.mass_axis[mask])
    np.testing.assert_array_equal(result["intensity"], source[mask])
    assert result["n_points"] == 9
    assert result["evidence"]["source_counts"] == source.sum()
    assert result["evidence"]["selected_counts"] == source[mask].sum()
    assert result["provenance"]["axis_kind"] == "annotation_mass_axis"
    assert result["operation"]["operation_key"] == "spectrum_spawn"
    result["intensity"][0] = 999
    np.testing.assert_array_equal(annotation.intensity, source)


@pytest.mark.parametrize("cycle", [None, 0, 1])
@pytest.mark.parametrize("aggregation", ["sum", "mean"])
def test_dense_roi_uses_selected_cycles_and_pixels_without_changing_original_axis(dataset, cycle, aggregation):
    before = dataset.spectra_cube.copy()
    annotation = SimpleNamespace(mass_axis=np.arange(5.) + 101, intensity=np.ones(5),
                                 calibration={"status": "applied", "sqrt_slope": 2.})
    result = derive_subspectrum(dataset, source="dense", cycle=cycle, aggregation=aggregation,
                               roi={"x0": 1, "x1": 4, "y0": 1, "y1": 3},
                               mass_range=(2., 4.), annotation=annotation)
    selected = before[:, 1:3, 1:4, :] if cycle is None else before[cycle:cycle + 1, 1:3, 1:4, :]
    expected = selected.sum(axis=(0, 1, 2), dtype=np.float64)[1:4]
    denominator = selected.shape[0] * 6
    np.testing.assert_array_equal(result["mass"], [2., 3., 4.])
    np.testing.assert_allclose(result["intensity"], expected / denominator if aggregation == "mean" else expected)
    assert result["evidence"]["selected_counts"] == expected.sum()
    assert result["evidence"]["source_counts"] == selected.sum()
    assert result["evidence"]["selected_pixels"] == 6
    assert result["evidence"]["selected_cycles"] == selected.shape[0]
    assert result["unit"] == ("counts_per_pixel_cycle" if aggregation == "mean" else "counts")
    assert result["provenance"]["axis_kind"] == "original_mass_axis"
    assert result["provenance"]["calibration"] is None
    np.testing.assert_array_equal(dataset.spectra_cube, before)


def test_dense_default_and_display_unannotated_both_sum_every_cycle(dataset):
    expected = dataset.spectra_cube.sum(axis=(0, 1, 2))
    np.testing.assert_array_equal(derive_subspectrum(dataset)["intensity"], expected)
    np.testing.assert_array_equal(derive_subspectrum(dataset, source="dense")["intensity"], expected)


def test_clipped_geometric_roi_is_auditable_and_never_negative_index_wrap(dataset):
    result = derive_subspectrum(dataset, source="dense", cycle=0,
                               roi={"x0": -4, "x1": 2, "y0": -2, "y1": 1})
    np.testing.assert_array_equal(result["intensity"], dataset.spectra_cube[0, 0, :2, :].sum(axis=0))
    assert result["parameters"]["roi"] == {"x0": 0, "x1": 2, "y0": 0, "y1": 1}
    assert result["parameters"]["requested_roi"]["x0"] == -4


@pytest.mark.parametrize("changes", [
    {"source": "bad"}, {"cycle": 0}, {"aggregation": "mean"},
    {"roi": {"x0": 0, "x1": 1, "y0": 0, "y1": 1}},
    {"source": "dense", "cycle": -1}, {"source": "dense", "cycle": 2},
    {"source": "dense", "cycle": True},
    {"source": "dense", "roi": {"x0": 5, "x1": 8, "y0": 0, "y1": 2}},
    {"source": "dense", "roi": {"x0": 2, "x1": 1, "y0": 0, "y1": 2}},
    {"source": "dense", "roi": {"x0": 0., "x1": 1, "y0": 0, "y1": 2}},
    {"mass_range": (2., 2.)}, {"mass_range": (2., 2.1)}, {"mass_range": (-1., 3.)},
    {"mass_range": (np.nan, 3.)}, {"mass_range": (1., np.inf)},
    {"mass_range": ("1", "3")}, {"mass_range": (True, 3)},
])
def test_invalid_requests_are_rejected(dataset, changes):
    with pytest.raises(ValueError):
        derive_subspectrum(dataset, **changes)


def test_streamed_summary_supports_display_but_not_dense_roi(dataset):
    dataset.spectra_cube = None
    summary = SimpleNamespace(mass_axis=np.arange(1., 10.), intensity=np.arange(9.))
    context = subspectrum_context(dataset, streamed_summary=summary)
    assert context["display"]["supported"] and not context["dense"]["supported"]
    result = derive_subspectrum(dataset, streamed_summary=summary, mass_range=(2., 4.))
    np.testing.assert_array_equal(result["intensity"], [1., 2., 3.])
    with pytest.raises(ValueError, match="Dense"):
        derive_subspectrum(dataset, source="dense", streamed_summary=summary)


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -1.])
def test_invalid_dense_counts_rejected_even_outside_selected_mass_range(dataset, invalid):
    dataset.spectra_cube = dataset.spectra_cube.astype(float)
    dataset.spectra_cube[1, 2, 3, 4] = invalid
    with pytest.raises(ValueError, match="finite and nonnegative"):
        derive_subspectrum(dataset, source="dense", mass_range=(1., 2.))


def test_integer_counts_are_summed_in_float64_without_int32_overflow(dataset):
    dataset.spectra_cube[:] = np.iinfo(np.int32).max
    result = derive_subspectrum(dataset, source="dense")
    np.testing.assert_array_equal(result["intensity"], np.full(5, 24. * np.iinfo(np.int32).max))


def test_csv_roundtrips_every_full_precision_sample(dataset):
    annotation = SimpleNamespace(mass_axis=np.array([1.000000000001, 1.000000000003]),
                                 intensity=np.array([.12345678912345678, 1.2345678912345678]))
    result = derive_subspectrum(dataset, annotation=annotation)
    rows = "".join(spectrum_csv(result)).splitlines()
    assert rows[0] == "m_z,counts" and len(rows) == 3
    parsed = np.array([[float(x) for x in row.split(",")] for row in rows[1:]])
    np.testing.assert_array_equal(parsed[:, 0], result["mass"])
    np.testing.assert_array_equal(parsed[:, 1], result["intensity"])


def test_display_audit_owns_a_snapshot_of_calibration_evidence(dataset):
    annotation = SimpleNamespace(mass_axis=np.arange(1., 6.), intensity=np.ones(5),
                                 calibration={"status": "applied", "matched_locks": [{"label": "C"}]})
    result = derive_subspectrum(dataset, annotation=annotation)
    annotation.calibration["matched_locks"][0]["label"] = "edited afterwards"
    assert result["provenance"]["calibration"]["matched_locks"][0]["label"] == "C"


@pytest.mark.parametrize("values", [np.ones(5, dtype=complex), np.array(["1"] * 5),
                                   np.ones(5, dtype=bool)])
def test_display_rejects_nonreal_numeric_counts_without_lossy_cast(dataset, values):
    annotation = SimpleNamespace(mass_axis=np.arange(1., 6.), intensity=values)
    with pytest.raises(ValueError, match="real numeric"):
        derive_subspectrum(dataset, annotation=annotation)
    assert not subspectrum_context(dataset, annotation)["display"]["supported"]


def test_display_accepts_plain_numeric_sequences(dataset):
    annotation = SimpleNamespace(mass_axis=[1., 2., 3.], intensity=[4, 5, 6])
    result = derive_subspectrum(dataset, annotation=annotation, mass_range=(1., 2.))
    np.testing.assert_array_equal(result["intensity"], [4., 5.])


def test_axis_collapsing_during_float64_conversion_is_rejected(dataset):
    annotation = SimpleNamespace(mass_axis=np.array([2**53, 2**53 + 1], dtype=np.uint64),
                                 intensity=np.array([1., 2.]))
    with pytest.raises(ValueError, match="strictly increasing"):
        derive_subspectrum(dataset, annotation=annotation)


@pytest.fixture(params=["dataset_display", "dense_roi", "annotation_display", "streamed_display"])
def float32_spectrum_source(request):
    axis = np.array([1., 2., 3.], dtype=np.float32)
    cube = np.arange(1, 13, dtype=np.float32).reshape(2, 1, 2, 3)
    metadata = DatasetMetadata("synthetic.imzML", "test", "Positive", 1., (1, 2),
                               (1., 3.), 2, False, {})
    dataset = SpectrumDataset(metadata, axis, cube)
    kwargs = {"source": "display"}
    axis_kind = "original_mass_axis"
    if request.param == "dense_roi":
        kwargs = {"source": "dense", "cycle": 1,
                  "roi": {"x0": 1, "x1": 2, "y0": 0, "y1": 1}}
        values = cube[1, 0, 1].copy()
    elif request.param in {"annotation_display", "streamed_display"}:
        values = np.array([7., 11., 13.], dtype=np.float32)
        spectrum = SimpleNamespace(mass_axis=axis, intensity=values,
                                   calibration={"status": "applied"})
        if request.param == "annotation_display":
            kwargs["annotation"] = spectrum
            axis_kind = "annotation_mass_axis"
        else:
            dataset.spectra_cube = None
            kwargs["streamed_summary"] = spectrum
            axis_kind = "streamed_mass_axis"
    else:
        values = cube.sum(axis=(0, 1, 2), dtype=np.float64)
    return dataset, kwargs, axis, values, axis_kind


@pytest.mark.parametrize("upper, retained_points", [
    pytest.param(np.nextafter(2., 1.), 0, id="zero-points"),
    pytest.param(2., 1, id="one-point"),
])
def test_float32_window_validation_rejects_fewer_than_two_float64_points(
        float32_spectrum_source, upper, retained_points):
    dataset, kwargs, axis, values, _ = float32_spectrum_source
    before_axis, before_values = axis.copy(), values.copy()
    before_cube = None if dataset.spectra_cube is None else dataset.spectra_cube.copy()
    bounds = (np.nextafter(1., 2.), upper)
    normalized = axis.astype(np.float64)
    assert np.count_nonzero((normalized >= bounds[0]) & (normalized <= bounds[1])) == retained_points
    for operation in (validate_subspectrum_request, derive_subspectrum):
        with pytest.raises(ValueError, match="at least two spectrum points"):
            operation(dataset, mass_range=bounds, **kwargs)
    np.testing.assert_array_equal(axis, before_axis)
    np.testing.assert_array_equal(values, before_values)
    if before_cube is not None:
        np.testing.assert_array_equal(dataset.spectra_cube, before_cube)


def test_float32_valid_two_point_window_keeps_exact_selection_and_source(float32_spectrum_source):
    dataset, kwargs, axis, values, axis_kind = float32_spectrum_source
    before_axis, before_values = axis.copy(), values.copy()
    before_cube = None if dataset.spectra_cube is None else dataset.spectra_cube.copy()
    bounds = (np.nextafter(1., 2.), 3.)
    validate_subspectrum_request(dataset, mass_range=bounds, **kwargs)
    result = derive_subspectrum(dataset, mass_range=bounds, **kwargs)
    np.testing.assert_array_equal(result["mass"], np.array([2., 3.], dtype=np.float64))
    np.testing.assert_array_equal(result["intensity"], before_values[1:].astype(np.float64))
    assert result["mass"].dtype == result["intensity"].dtype == np.dtype(np.float64)
    assert result["n_points"] == 2
    assert result["full_range"] == [2., 3.]
    assert result["parameters"]["mass_range"] == list(bounds)
    assert result["evidence"]["source_counts"] == before_values.sum(dtype=np.float64)
    assert result["evidence"]["selected_counts"] == before_values[1:].sum(dtype=np.float64)
    assert result["evidence"]["intensity_sum"] == before_values[1:].sum(dtype=np.float64)
    assert result["provenance"]["axis_kind"] == axis_kind
    assert result["provenance"]["source_modified"] is False
    assert result["provenance"]["counts_resampled"] is False
    result["mass"][0] = 99.
    result["intensity"][0] = -1.
    assert dataset.mass_axis is axis
    assert axis.dtype == np.dtype(np.float32)
    np.testing.assert_array_equal(axis, before_axis)
    np.testing.assert_array_equal(values, before_values)
    if before_cube is not None:
        np.testing.assert_array_equal(dataset.spectra_cube, before_cube)


def test_wide_dense_rows_are_reduced_in_bounded_column_blocks(dataset, monkeypatch):
    import tof_sims_studio.pipeline.subspectra as module
    monkeypatch.setattr(module, "BLOCK_VALUES", 10)
    progress = []
    result = derive_subspectrum(dataset, source="dense", progress_cb=lambda fraction, message: progress.append(fraction))
    np.testing.assert_array_equal(result["intensity"], dataset.spectra_cube.sum(axis=(0, 1, 2)))
    assert len([fraction for fraction in progress if .1 < fraction <= .8]) == 12


def test_resource_limit_is_checked_before_reduction_and_smaller_roi_is_available(dataset, monkeypatch):
    import tof_sims_studio.pipeline.subspectra as module
    monkeypatch.setattr(module, "MAX_INPUT_VALUES", 10)
    with pytest.raises(ValueError, match="limit"):
        validate_subspectrum_request(dataset, source="dense")
    result = derive_subspectrum(dataset, source="dense", cycle=0,
                               roi={"x0": 0, "x1": 1, "y0": 0, "y1": 1})
    assert result["evidence"]["selected_pixels"] == 1


def test_cancel_is_checked_between_dense_reduction_blocks(dataset, monkeypatch):
    import tof_sims_studio.pipeline.subspectra as module
    monkeypatch.setattr(module, "BLOCK_VALUES", 10)
    cancelled = False

    def progress(value, _message):
        nonlocal cancelled
        cancelled = value > .1

    with pytest.raises(AnalysisCancelled):
        derive_subspectrum(dataset, source="dense", should_cancel=lambda: cancelled, progress_cb=progress)
