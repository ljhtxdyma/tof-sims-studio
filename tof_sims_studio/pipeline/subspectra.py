"""Independent spectrum crops and dense spatial/cycle reductions.

Display spectra retain their existing mass scale. Dense ROI spectra retain the
original stored axis and histogram resolution: this module never calibrates,
resamples, annotates or replaces a dataset.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from numbers import Integral, Real

import numpy as np

from tof_sims_studio.core.cancellation import CancelCheck, raise_if_cancelled
from tof_sims_studio.core.data_model import SpectrumDataset
from tof_sims_studio.core.operation_record import OperationRecord


# Matches the validated reader's 512 MiB uint32 cube budget. Reduction stays
# blockwise, unlike multivariate fitting, and needs no full float64 cube copy.
MAX_INPUT_VALUES = 128 * 1024 * 1024
MAX_SPECTRUM_POINTS = 1_000_000
BLOCK_VALUES = 1_000_000


def _axis(values):
    axis = np.asarray(values)
    if axis.dtype.kind not in "iuf":
        raise ValueError("mass axis must contain real numeric values")
    # CSV/JSON and all operations use float64; validate that representation,
    # including possible collapse when very large integer masses are converted.
    axis = np.asarray(axis, dtype=np.float64)
    if (axis.ndim != 1 or not 2 <= axis.size <= MAX_SPECTRUM_POINTS
            or not np.isfinite(axis).all()
            or np.any(axis < 0) or np.any(axis[1:] <= axis[:-1])):
        raise ValueError("mass axis must have 2 to 1,000,000 finite, nonnegative, strictly increasing points")
    return axis


def _dense_shape(dataset):
    cube, axis = dataset.spectra_cube, dataset.mass_axis
    if cube is None or axis is None:
        raise ValueError("Dense ROI/cycle spectra require a loaded spectra cube")
    if (not isinstance(cube, np.ndarray) or cube.ndim != 4 or min(cube.shape) < 1
            or cube.dtype.kind not in "iuf"):
        raise ValueError("spectra cube must have real nonempty cycle, height, width and mass dimensions")
    axis = _axis(axis)
    if cube.shape[-1] != len(axis) or tuple(cube.shape[1:3]) != tuple(dataset.image_shape):
        raise ValueError("spectra cube dimensions must match its mass axis and image shape")
    return cube.shape


def _display_source(dataset, annotation, streamed_summary):
    if annotation is not None and getattr(annotation, "mass_axis", None) is not None:
        return np.asarray(annotation.mass_axis), np.asarray(annotation.intensity), "annotation_mass_axis"
    if dataset.spectra_cube is not None and dataset.mass_axis is not None:
        return np.asarray(dataset.mass_axis), None, "original_mass_axis"
    if streamed_summary is not None:
        return np.asarray(streamed_summary.mass_axis), np.asarray(streamed_summary.intensity), "streamed_mass_axis"
    raise ValueError("No display spectrum is available")


def _display_values(values, axis):
    if values.shape != axis.shape or values.dtype.kind not in "iuf":
        raise ValueError("display spectrum must contain real numeric values matching its mass axis")


def subspectrum_context(dataset: SpectrumDataset, annotation=None, streamed_summary=None):
    """Describe the two distinct input axes without aggregating a large cube."""
    display = {"supported": False, "reason": "spectrum_unavailable", "mass_range": None,
               "axis_kind": None}
    dense = {"supported": False, "reason": "dense_required", "mass_range": None,
             "n_cycles": 0, "image_shape": list(dataset.image_shape),
             "axis_kind": "original_mass_axis"}
    try:
        shape = _dense_shape(dataset)
        dense.update(supported=True, reason=None, n_cycles=shape[0],
                     mass_range=[float(dataset.mass_axis[0]), float(dataset.mass_axis[-1])])
    except (ValueError, TypeError, AttributeError):
        pass
    try:
        axis, values, kind = _display_source(dataset, annotation, streamed_summary)
        axis = _axis(axis)
        if values is None:
            shape = _dense_shape(dataset)
            if np.prod(shape, dtype=np.int64) > MAX_INPUT_VALUES:
                raise ValueError("total spectrum exceeds input-value limit")
        else:
            _display_values(values, axis)
        display.update(supported=True, reason=None, axis_kind=kind,
                       mass_range=[float(axis[0]), float(axis[-1])])
    except (ValueError, TypeError, AttributeError):
        pass
    return {"source": dataset.metadata.source_path, "display": display, "dense": dense,
            "limits": {"max_input_values": MAX_INPUT_VALUES,
                       "max_spectrum_points": MAX_SPECTRUM_POINTS}}


def validate_subspectrum_request(dataset, *, source="display", cycle=None, roi=None,
                                 mass_range=None, aggregation="sum", annotation=None,
                                 streamed_summary=None):
    """Validate selections and memory limits before submitting background work."""
    if source not in {"display", "dense"}:
        raise ValueError("source must be display or dense")
    if aggregation not in {"sum", "mean"}:
        raise ValueError("aggregation must be sum or mean")
    if mass_range is not None:
        if (not isinstance(mass_range, (tuple, list)) or len(mass_range) != 2
                or any(isinstance(v, bool) or not isinstance(v, Real) for v in mass_range)):
            raise ValueError("mass_range must contain two numeric bounds")
        bounds = np.asarray(mass_range, dtype=float)
        if not np.isfinite(bounds).all() or bounds[0] < 0 or bounds[0] >= bounds[1]:
            raise ValueError("mass_range must be finite, nonnegative and increasing")
    if source == "display":
        if cycle is not None or roi is not None or aggregation != "sum":
            raise ValueError("Display-spectrum crops do not accept cycle, ROI or mean aggregation")
        axis, values, _ = _display_source(dataset, annotation, streamed_summary)
        axis = _axis(axis)
        if values is None:
            shape = _dense_shape(dataset)
            if np.prod(shape, dtype=np.int64) > MAX_INPUT_VALUES:
                raise ValueError("display total exceeds the spectral-value limit")
        else:
            _display_values(values, axis)
        actual_roi, cycles = None, None
    else:
        n_cycles, height, width, bins = _dense_shape(dataset)
        axis = _axis(dataset.mass_axis)
        if cycle is not None and (isinstance(cycle, bool) or not isinstance(cycle, Integral)
                                  or not 0 <= cycle < n_cycles):
            raise ValueError("cycle is outside the loaded dataset")
        cycles = range(n_cycles) if cycle is None else [int(cycle)]
        actual_roi = {"x0": 0, "x1": width, "y0": 0, "y1": height}
        if roi is not None:
            if (not isinstance(roi, Mapping) or set(roi) != set(actual_roi)
                    or any(isinstance(v, bool) or not isinstance(v, Integral) for v in roi.values())):
                raise ValueError("ROI requires integer x0, x1, y0 and y1 bounds")
            if roi["x0"] >= roi["x1"] or roi["y0"] >= roi["y1"]:
                raise ValueError("ROI bounds must be increasing")
            # Same geometric, half-open bounds as core.crop_rectangle, without
            # allocating a full image mask or coordinate arrays just to select
            # a rectangle in a potentially large loaded dataset.
            actual_roi = {"x0": max(0, min(width, int(roi["x0"]))),
                          "x1": max(0, min(width, int(roi["x1"]))),
                          "y0": max(0, min(height, int(roi["y0"]))),
                          "y1": max(0, min(height, int(roi["y1"])))}
            if actual_roi["x0"] == actual_roi["x1"] or actual_roi["y0"] == actual_roi["y1"]:
                raise ValueError("ROI selects no pixels")
        pixels = (actual_roi["x1"] - actual_roi["x0"]) * (actual_roi["y1"] - actual_roi["y0"])
        if pixels * len(cycles) * bins > MAX_INPUT_VALUES:
            raise ValueError("selected ROI and cycles exceed the spectral-value limit")
    if mass_range is not None:
        if np.count_nonzero((axis >= mass_range[0]) & (axis <= mass_range[1])) < 2:
            raise ValueError("Select a wider mass range containing at least two spectrum points")
    return actual_roi, cycles


def _sum_dense(dataset, roi, cycles, should_cancel, progress):
    """Float64 reduction in bounded row slices, with explicit count validation."""
    cube = dataset.spectra_cube
    _, height, width, bins = cube.shape
    roi = roi or {"x0": 0, "x1": width, "y0": 0, "y1": height}
    cycles = range(cube.shape[0]) if cycles is None else cycles
    total = np.zeros(bins, dtype=np.float64)
    pixels = (roi["x1"] - roi["x0"]) * (roi["y1"] - roi["y0"])
    columns_per_block = min(roi["x1"] - roi["x0"], max(1, BLOCK_VALUES // bins))
    rows_per_block = max(1, BLOCK_VALUES // (columns_per_block * bins))
    completed = 0
    for cycle in cycles:
        for start in range(roi["y0"], roi["y1"], rows_per_block):
            for x_start in range(roi["x0"], roi["x1"], columns_per_block):
                raise_if_cancelled(should_cancel)
                block = cube[cycle, start:min(start + rows_per_block, roi["y1"]),
                             x_start:min(x_start + columns_per_block, roi["x1"]), :]
                if not np.isfinite(block).all() or np.any(block < 0):
                    raise ValueError("spectral counts must be finite and nonnegative")
                with np.errstate(over="ignore", invalid="ignore"):
                    total += block.sum(axis=(0, 1), dtype=np.float64)
                completed += block.shape[0] * block.shape[1]
                progress(0.1 + 0.7 * completed / (pixels * len(cycles)), "Reducing selected pixel spectra")
    return total, pixels, len(cycles)


def derive_subspectrum(dataset: SpectrumDataset, *, source="display", cycle=None, roi=None,
                       mass_range=None, aggregation="sum", annotation=None,
                       streamed_summary=None, should_cancel: CancelCheck | None = None,
                       progress_cb: Callable[[float, str], None] | None = None):
    """Return a standalone full-resolution result and machine-readable evidence."""
    def progress(value, message):
        raise_if_cancelled(should_cancel)
        if progress_cb:
            progress_cb(value, message)

    progress(0.0, "Validating spectrum selection")
    actual_roi, cycles = validate_subspectrum_request(
        dataset, source=source, cycle=cycle, roi=roi, mass_range=mass_range,
        aggregation=aggregation, annotation=annotation, streamed_summary=streamed_summary)
    pixels, selected_cycles = None, None
    if source == "display":
        axis, raw_values, axis_kind = _display_source(dataset, annotation, streamed_summary)
        if raw_values is None:
            values, pixels, selected_cycles = _sum_dense(dataset, None, None, should_cancel, progress)
        else:
            values = np.array(raw_values, dtype=np.float64, copy=True)
    else:
        axis, axis_kind = dataset.mass_axis, "original_mass_axis"
        values, pixels, selected_cycles = _sum_dense(dataset, actual_roi, cycles, should_cancel, progress)
    axis = _axis(axis)
    if not np.isfinite(values).all() or np.any(values < 0):
        raise ValueError("spectral counts must be finite and nonnegative")
    with np.errstate(over="ignore", invalid="ignore"):
        source_counts = float(values.sum(dtype=np.float64))
    keep = np.ones(axis.size, dtype=bool) if mass_range is None else (
        (axis >= mass_range[0]) & (axis <= mass_range[1]))
    mass, intensity = axis[keep].copy(), values[keep].copy()
    selected_counts = float(intensity.sum(dtype=np.float64))
    if not np.isfinite([source_counts, selected_counts]).all():
        raise ValueError("spectral count totals exceed numerical range")
    if aggregation == "mean":
        intensity /= pixels * selected_cycles
    unit = "counts_per_pixel_cycle" if aggregation == "mean" else "counts"
    params = {"source": source, "cycle": cycle, "roi": actual_roi,
              "requested_roi": dict(roi) if roi is not None else None,
              "mass_range": list(mass_range) if mass_range is not None else None,
              "aggregation": aggregation, "roi_bounds": "right_and_bottom_exclusive"}
    evidence = {"source_counts": source_counts, "selected_counts": selected_counts,
                "intensity_sum": float(intensity.sum(dtype=np.float64)),
                "selected_pixels": pixels, "selected_cycles": selected_cycles}
    provenance = {"source": dataset.metadata.source_path, "axis_kind": axis_kind,
                  "engine": "pipeline.subspectra.derive_subspectrum",
                  "counts_resampled": False, "source_modified": False,
                  "mass_selection": "inclusive_bin_centers", "full_resolution": True,
                  "calibration": deepcopy(getattr(annotation, "calibration", None)) if source == "display" else None,
                  "dense_axis_calibrated": False if source == "dense" else None}
    record = OperationRecord.create(
        operation_key="spectrum_spawn", title="Sub-Spectrum Spawn", status="success",
        summary="Created an independent full-resolution spectrum selection.",
        dataset=dataset.metadata.source_path, parameters=params,
        results={**evidence, "points": int(mass.size), "unit": unit}, provenance=provenance)
    progress(1.0, "Sub-spectrum ready")
    return {"mass": mass, "intensity": intensity, "n_points": int(mass.size),
            "full_range": [float(mass[0]), float(mass[-1])], "unit": unit,
            "parameters": params, "evidence": evidence, "provenance": provenance,
            "operation": record.to_dict()}


def spectrum_csv(result):
    """CSV text contains every retained sample at round-trip float64 precision."""
    yield f"m_z,{result['unit']}\n"
    for mass, intensity in zip(result["mass"], result["intensity"], strict=True):
        yield f"{float(mass):.17g},{float(intensity):.17g}\n"
