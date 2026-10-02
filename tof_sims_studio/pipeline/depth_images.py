"""Exact XY ion projections from depth or surface RAW, without a dense mass cube."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from tof_sims_studio.core.cancellation import CancelCheck, ProgressCallback, raise_if_cancelled
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.pipeline.depth_profile import (
    _validated_depth_windows,
    summarize_calibrated_depth_windows,
)
from tof_sims_studio.pipeline.manual_calibration import fit_from_calibration, source_window


def validate_image_windows(windows, *, include_tic=True, calibration=None):
    """Validate bounded work and the exact display-to-source window conversion."""
    result = _validated_depth_windows(windows, allow_empty=include_tic)
    if len(result) > 8:
        raise ValueError("At most eight image windows may be integrated together")
    if calibration is not None and (
        not isinstance(calibration, Mapping)
        or calibration.get("status") not in {"applied", "not_applied"}
    ):
        raise ValueError("image calibration must declare applied or not_applied status")
    fit = fit_from_calibration(calibration)
    for _label, lo, hi in result:
        source_window(lo=lo, hi=hi, fit=fit)
    return result


def integrate_depth_images(
    raw_path: str | Path,
    windows: Sequence[tuple[str, float, float]],
    *,
    include_tic: bool = True,
    calibration: Mapping | None = None,
    progress_cb: ProgressCallback | None = None,
    should_cancel: CancelCheck | None = None,
) -> dict:
    """Batch uint64 XY sum projections and auditable counting evidence.

    No volume sampling, spatial interpolation, normalization or plotting offset
    is involved. Invalid coordinates are excluded only from the image; the
    matching full cycle counts and excluded counts make that difference explicit.
    Surface RAW is accumulated as one plane from bounded record chunks. The
    historical function name remains compatible with existing depth callers.
    """
    raise_if_cancelled(should_cancel)
    windows = validate_image_windows(windows, include_tic=include_tic, calibration=calibration)
    result, evidence = summarize_calibrated_depth_windows(
        raw_path, windows, calibration=calibration,
        accumulate_images=True, include_tic_image=include_tic,
        allow_surface_images=True,
        progress_cb=progress_cb, should_cancel=should_cancel,
    )
    metadata = DatasetMetadata.from_phi_raw(PhiRawReader().read_header(Path(raw_path)))
    source_windows = evidence["integration"]["source_windows"]

    def payload(label, image, cycle_counts, invalid, bounds):
        # uint64 accumulation and integer output retain counts beyond uint32.
        total = int(image.sum(dtype=np.uint64))
        return {
            "label": label, "width": int(image.shape[1]), "height": int(image.shape[0]),
            "counts": image.ravel(), "dtype": "uint64", "unit": "counts",
            "stats": {"sum": total, "max": int(image.max()), "min": int(image.min()),
                      "mean": total / int(image.size)},
            "pixel_size_um": float(metadata.pixel_size_um), "cycle": None,
            "source_window": bounds, "integration_method": "inclusive_raw_event_mass_bounds",
            "raw_selected_counts": int(cycle_counts.sum(dtype=np.uint64)),
            "counts_by_cycle": cycle_counts.tolist(), "invalid_spatial_events": invalid,
        }

    images = {
        label: payload(label, image, result.counts_by_cycle[label],
                       result.invalid_spatial_by_label[label], source_windows[label])
        for label, image in result.images_by_label.items()
    }
    tic = payload("TIC", result.tic_image, result.tic_by_cycle, result.invalid_spatial_tic,
                  list(metadata.mass_range_amu)) if include_tic else None
    invalid = {"windows": result.invalid_spatial_by_label,
               "tic": result.invalid_spatial_tic if include_tic else None}
    warnings = list(evidence["warnings"])
    if any(result.invalid_spatial_by_label.values()) or (include_tic and result.invalid_spatial_tic):
        warnings.append("Events outside the RAW image bounds were excluded from XY projections; "
                        "their counts remain in counts_by_cycle and invalid_spatial_events.")
    raise_if_cancelled(should_cancel)
    return {
        "images": images, "tic": tic,
        "provenance": {
            **evidence, "source_path": str(Path(raw_path)), "aggregation": "sum",
            "sampled": False, "n_cycles": len(result.tic_by_cycle),
            "is_depth_profile": bool(metadata.is_depth_profile),
            "cycle_range": [0, len(result.tic_by_cycle) - 1], "axis_order": ["Y", "X"],
            "invalid_spatial_events": invalid, "warnings": warnings,
        },
    }
