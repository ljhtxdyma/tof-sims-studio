"""Shared calibrated event windows for report and interactive volume renderers."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import json
from pathlib import Path

import numpy as np

from tof_sims_studio.core.cancellation import (
    CancelCheck,
    cancellable_progress,
    raise_if_cancelled,
)
from tof_sims_studio.pipeline.depth_profile import DepthIonVolume, build_depth_ion_volume
from tof_sims_studio.pipeline.manual_calibration import (
    calibration_steps,
    calibration_summary_coefficients,
    fit_from_calibration,
    source_window,
)


def load_report_calibration(package_root: Path) -> dict:
    """Read the automatic annotation's published fit, without fitting it again."""
    payload = json.loads((package_root / "qc/peak_annotation.json").read_text(encoding="utf-8"))
    calibration = payload["mass_calibration"]
    _validate_calibration(calibration)
    return dict(calibration)


def _validate_calibration(calibration: Mapping | None):
    if calibration is not None and (
        not isinstance(calibration, Mapping)
        or calibration.get("status") not in {"applied", "not_applied"}
    ):
        raise ValueError("report calibration must declare applied or not_applied status")
    return fit_from_calibration(calibration)


def compose_mass_calibration(current: Mapping | None, applied: Mapping | None) -> dict:
    """Compose RAW-to-display and display-to-new-display square-root fits.

    Preserve ordered float64 applications, including intermediate clipping.
    Algebraic summary coefficients alone would lose endpoint rounding and
    clipped segments of the actual displayed axis.
    """
    before = _validate_calibration(current)
    after = _validate_calibration(applied)
    provenance = {
        "operation": "compose_mass_calibration",
        "order": "applied_after_current",
        "counts_resampled": False,
        "input_calibration": deepcopy(dict(current)) if current is not None else {"status": "not_applied"},
        "applied_calibration": deepcopy(dict(applied)) if applied is not None else {"status": "not_applied"},
    }
    if before is None and after is None:
        return {"status": "not_applied", "provenance": provenance}
    steps = (*calibration_steps(before), *calibration_steps(after))
    slope, intercept = calibration_summary_coefficients(steps)
    combined = {
        "status": "applied",
        "model": "ordered_sqrt_mass_transforms",
        "sqrt_slope": slope,
        "sqrt_intercept": intercept,
        "ordered_transforms": [
            {"sqrt_slope": step.sqrt_slope, "sqrt_intercept": step.sqrt_intercept}
            for step in steps
        ],
        "provenance": provenance,
    }
    _validate_calibration(combined)
    return combined


def build_report_ion_volume(
    raw_path: str | Path,
    peak: Mapping,
    *,
    calibration: Mapping | None = None,
    max_cycles: int = 80,
    should_cancel: CancelCheck | None = None,
) -> tuple[DepthIonVolume, dict]:
    """Inverse-map a displayed peak window and count inclusive RAW events.

    Explicit endpoints take priority; only an absent window uses ±0.25 amu.
    The existing calibration/window implementation owns endpoint arithmetic.
    """
    raise_if_cancelled(should_cancel)
    fit = _validate_calibration(calibration)
    if fit is None and any(key in peak for key in ("uncalibrated_mass", "calibrated_mass")):
        raise ValueError("calibrated report peak requires its applied calibration")
    return build_calibrated_ion_volume(
        raw_path, mass=float(peak["mass"]), lo=peak.get("lo_mass"), hi=peak.get("hi_mass"),
        calibration=calibration, max_cycles=max_cycles, should_cancel=should_cancel,
    )


def build_calibrated_ion_volume(
    raw_path: str | Path,
    *,
    mass: float,
    lo: float | None = None,
    hi: float | None = None,
    tolerance: float = 0.25,
    calibration: Mapping | None = None,
    max_cycles: int = 120,
    should_cancel: CancelCheck | None = None,
) -> tuple[DepthIonVolume, dict]:
    """Build an event-level volume from a displayed window and its source fit.

    Explicit endpoints are preserved. Otherwise the positive finite tolerance
    defines the displayed window, before inversion to the original event axis.
    """
    raise_if_cancelled(should_cancel)
    fit = _validate_calibration(calibration)
    mass = float(mass)
    if not np.isfinite(mass) or mass < 0:
        raise ValueError("volume mass must be finite and nonnegative")
    if isinstance(max_cycles, bool) or not isinstance(max_cycles, int) or max_cycles < 1:
        raise ValueError("max_cycles must be a positive integer")
    explicit = lo is not None or hi is not None
    display_bounds = source_window(mass=mass, lo=lo, hi=hi, tolerance=tolerance)
    source_bounds = source_window(lo=display_bounds[0], hi=display_bounds[1], fit=fit)
    result = build_depth_ion_volume(
        raw_path,
        (source_bounds[0] + source_bounds[1]) / 2,
        (source_bounds[1] - source_bounds[0]) / 2,
        mass_bounds=source_bounds,
        n_mass_bins=400,
        max_cycles=max_cycles,
        progress_cb=cancellable_progress(should_cancel),
    )
    raise_if_cancelled(should_cancel)
    evidence = {
        "integration": {
            "display_window": list(display_bounds),
            "source_window": list(source_bounds),
            "window_source": "explicit_peak_window" if explicit else "fallback_tolerance",
            "method": "inclusive_raw_event_mass_bounds",
            "calibration": dict(calibration) if calibration is not None else {"status": "not_applied"},
        },
        "cycle_indices": result.cycle_indices.tolist(),
        "tic_by_cycle": result.tic_by_cycle.tolist(),
        "segmentation": result.segmentation,
        "warnings": list(result.warnings),
    }
    return result, evidence


def report_volume_warnings(records: list[dict]) -> list[str]:
    """Expose failed optional artifacts and integration warnings to the package."""
    warnings = []
    for record in records:
        if record.get("status") == "failed":
            warnings.append(f"Ion volume {record.get('mass', '?')}: {record.get('error', 'failed')}")
        warnings.extend(str(message) for message in record.get("warnings", []))
    return list(dict.fromkeys(warnings))
