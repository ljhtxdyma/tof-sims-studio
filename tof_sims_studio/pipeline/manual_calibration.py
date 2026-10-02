"""Deterministic manual calibration on the original (header) mass scale.

The caller keeps the original summary and publishes the returned annotation as
one revision. Reapplying a list always fits the original axis, so a saved fit is
never compounded. RAW event derivations must inverse-map displayed windows via
``source_mass_window``; changing only the plotted axis does not calibrate counts.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from tof_sims_studio.core.annotation.calibration import (
    MassCalibrationFit,
    fit_mass_calibration,
)
from tof_sims_studio.core.annotation.calibration_list import SCHEMA_VERSION
from tof_sims_studio.core.cancellation import CancelCheck, raise_if_cancelled
from tof_sims_studio.pipeline.peak_annotation import (
    InteractiveAnnotation,
    TotalSpectrumSummary,
    annotate_spectrum_summary,
)


def _references(references: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(references, (list, tuple)) or len(references) < 2:
        raise ValueError("at least two references are required")
    if len(references) > 500:
        raise ValueError("at most 500 references are supported")
    rows = []
    for index, reference in enumerate(references, 1):
        if not isinstance(reference, Mapping):
            raise ValueError(f"reference {index} must be an object")
        label = str(reference.get("label") or reference.get("formula") or "").strip()
        if len(label) > 200:
            raise ValueError(f"reference {index} label is too long")
        try:
            observed = float(reference["observed_mass"])
            exact = float(reference["exact_mass"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"reference {index} has invalid masses") from exc
        if not np.isfinite([observed, exact]).all() or min(observed, exact) <= 0:
            raise ValueError(f"reference {index} masses must be finite and positive")
        rows.append({"label": label, "observed_mass": observed, "exact_mass": exact})
    for key in ("observed_mass", "exact_mass"):
        roots = np.sort(np.sqrt([row[key] for row in rows]))
        if np.any(np.diff(roots) <= np.maximum(roots[:-1], roots[1:]) * 1e-10):
            raise ValueError(f"references need distinct, numerically separated {key} values")
    return rows


def _axis(mass_axis: Sequence[float] | np.ndarray) -> np.ndarray:
    axis = np.asarray(mass_axis, dtype=np.float64)
    if axis.ndim != 1 or axis.size < 2:
        raise ValueError("mass axis must contain at least two samples")
    if not np.isfinite(axis).all() or np.any(axis < 0) or np.any(np.diff(axis) <= 0):
        raise ValueError("mass axis must be finite, nonnegative and strictly increasing")
    return axis


def _check_fit(fit: MassCalibrationFit) -> None:
    if not np.isfinite([fit.sqrt_slope, fit.sqrt_intercept]).all():
        raise ValueError("calibration coefficients must be finite")
    if fit.sqrt_slope <= 0:
        raise ValueError("calibration slope must be positive")


def _source_domain(fit, axis, intensity=None):
    """Keep the invertible branch; exclude only bins proven to be empty."""
    if intensity is not None:
        intensity = np.asarray(intensity)
        if intensity.shape != axis.shape or not np.isfinite(intensity).all():
            raise ValueError("spectrum intensity must match its axis and be finite")
        if np.any(intensity < 0):
            raise ValueError("spectrum intensity must be nonnegative")
    roots = fit.sqrt_slope * np.sqrt(axis) + fit.sqrt_intercept
    keep = roots >= 0
    if not np.all(keep):
        if intensity is None:
            raise ValueError("calibration is not invertible over the source mass range; "
                             "intensity evidence is required to exclude empty bins")
        if np.any(intensity[~keep] != 0):
            raise ValueError("calibration is not invertible over bins containing signal; "
                             "observed counts outside the valid mass domain cannot be discarded")
    with np.errstate(over="ignore", invalid="ignore"):
        transformed = roots[keep] ** 2
    if transformed.size < 2 or not np.isfinite(transformed).all():
        raise ValueError("calibration is not invertible over the source mass range")
    if np.any(np.diff(transformed) <= 0):
        raise ValueError("calibration collapses the source mass axis")
    return keep, transformed


def fit_manual_calibration(
    references: Sequence[Mapping[str, Any]],
    *,
    mass_axis: Sequence[float] | np.ndarray | None = None,
    intensity: Sequence[float] | np.ndarray | None = None,
) -> MassCalibrationFit:
    """Fit explicit observed/exact pairs with validated, independent anchors.

    Labels are analyst evidence, not formulas from which to guess a different
    exact mass. Residuals use ``exact - calibrated`` throughout the application.
    """
    rows = _references(references)
    observed = [row["observed_mass"] for row in rows]
    exact = [row["exact_mass"] for row in rows]
    fit = fit_mass_calibration(observed, exact, labels=[row["label"] for row in rows])
    _check_fit(fit)
    if not np.isfinite([fit.rms_residual_ppm, fit.correlation, *fit.residuals_da]).all():
        raise ValueError("calibration fit produced non-finite evidence")
    if np.any(fit.sqrt_slope * np.sqrt(observed) + fit.sqrt_intercept <= 0):
        raise ValueError("calibration collapses reference masses to zero")
    if mass_axis is not None:
        axis = _axis(mass_axis)
        if min(observed) < axis[0] or max(observed) > axis[-1]:
            raise ValueError("observed reference masses must lie within the source spectrum")
        _source_domain(fit, axis, intensity)
    return fit


def _preview(
    fit: MassCalibrationFit, mass_axis: Sequence[float] | np.ndarray | None, source: str,
    intensity: Sequence[float] | np.ndarray | None = None,
) -> dict[str, Any]:
    locks = []
    for ref in fit.references:
        before = ref.exact_mass - ref.observed_mass
        locks.append({
            "label": ref.formula,
            "observed_mass": ref.observed_mass,
            "exact_mass": ref.exact_mass,
            "calibrated_mass": ref.calibrated_mass,
            "before_residual_da": before,
            "before_residual_ppm": before / ref.exact_mass * 1e6,
            "uncorrected_error_da": -before,
            "fit_residual_da": ref.residual_da,
            "fit_residual_ppm": ref.residual_ppm,
        })
    warnings = []
    observed_range = [min(r.observed_mass for r in fit.references),
                      max(r.observed_mass for r in fit.references)]
    if fit.n_points == 2:
        warnings.append("two_point_fit_has_no_independent_residual_check")
    if fit.rms_residual_ppm > 60:
        warnings.append("manual_calibration_rms_exceeds_auto_limit")
    if not 0.95 <= fit.sqrt_slope <= 1.05 or abs(fit.sqrt_intercept) > 0.2:
        warnings.append("large_manual_mass_transform")
    source_range = None
    valid_source_range = None
    excluded_empty_bins = 0
    if mass_axis is not None:
        axis = _axis(mass_axis)
        source_range = [float(axis[0]), float(axis[-1])]
        keep, _ = _source_domain(fit, axis, intensity)
        valid_source_range = [float(axis[keep][0]), float(axis[keep][-1])]
        excluded_empty_bins = int(np.count_nonzero(~keep))
        if excluded_empty_bins:
            warnings.append("empty_bins_outside_calibration_domain")
        if axis[0] < observed_range[0] or axis[-1] > observed_range[1]:
            warnings.append("spectrum_extends_beyond_reference_range")
    return {
        "status": "preview",
        "model": "linear_sqrt_mass",
        "source": "manual",
        "sqrt_slope": fit.sqrt_slope,
        "sqrt_intercept": fit.sqrt_intercept,
        "rms_residual_ppm": fit.rms_residual_ppm,
        "rms_before_ppm": float(np.sqrt(np.mean([r["before_residual_ppm"] ** 2 for r in locks]))),
        "rms_residual_da": float(np.sqrt(np.mean(np.square(fit.residuals_da)))),
        "max_abs_residual_da": max(abs(r) for r in fit.residuals_da),
        "max_abs_residual_ppm": fit.max_abs_residual_ppm,
        "correlation": fit.correlation,
        "matched_lock_count": fit.n_points,
        "matched_locks": locks,
        "excluded_lock_count": 0,
        "excluded_locks": [],
        "reference_mass_range": list(fit.reference_mass_range),
        "observed_mass_range": observed_range,
        "source_mass_range": source_range,
        "valid_source_mass_range": valid_source_range,
        "excluded_empty_bin_count": excluded_empty_bins,
        "excluded_counts": 0,
        "warnings": warnings,
        "provenance": {
            "operation": "manual_mass_calibration",
            "engine": "core.annotation.calibration.fit_mass_calibration",
            "source": str(source),
            "input_mass_scale": "raw_header",
            "anchor_source": "analyst_supplied",
            "residual_convention": "exact_minus_calibrated",
            "fit_method": "ordinary_least_squares_in_sqrt_mass",
            "extrapolation": "outside_observed_reference_range",
        },
    }


def calibration_preview(
    references: Sequence[Mapping[str, Any]],
    *,
    mass_axis: Sequence[float] | np.ndarray | None = None,
    intensity: Sequence[float] | np.ndarray | None = None,
    source: str = "",
) -> dict[str, Any]:
    """Return serializable coefficients, per-anchor evidence, and fit warnings."""
    fit = fit_manual_calibration(references, mass_axis=mass_axis, intensity=intensity)
    return _preview(fit, mass_axis, source, intensity)


def apply_manual_calibration(
    summary: TotalSpectrumSummary,
    references: Sequence[Mapping[str, Any]],
    *,
    polarity: str | None = None,
    snr: float = 3.0,
    annotate_top_n: int | None = 300,
    max_candidates_per_peak: int = 5,
    should_cancel: CancelCheck | None = None,
) -> InteractiveAnnotation:
    """Transform an original summary, re-detect shapes and re-rank candidates.

    Counts are preserved without resampling; empty bins outside the invertible
    calibration domain are excluded with auditable evidence. Centroid, FWHM, derived windows,
    isotopic evidence and candidate errors are recomputed on the corrected axis.
    This is a fresh annotation; callers retain the prior revision for reset.
    """
    raise_if_cancelled(should_cancel)
    fit = fit_manual_calibration(references, mass_axis=summary.mass_axis, intensity=summary.intensity)
    intensity = np.asarray(summary.intensity)
    keep, transformed = _source_domain(fit, summary.mass_axis, intensity)
    calibrated = replace(summary, mass_axis=transformed, intensity=intensity[keep])
    result = annotate_spectrum_summary(
        calibrated,
        polarity=polarity,
        snr=snr,
        annotate_top_n=annotate_top_n,
        max_candidates_per_peak=max_candidates_per_peak,
        recalibrate=False,
        should_cancel=should_cancel,
    )
    raise_if_cancelled(should_cancel)
    evidence = _preview(fit, summary.mass_axis, summary.metadata.source_path, intensity)
    evidence["status"] = "applied"
    evidence["provenance"]["annotation_engine"] = "pipeline.peak_annotation.annotate_spectrum_summary"
    evidence["provenance"]["counts_resampled"] = False
    evidence["provenance"]["source_events"] = int(summary.n_events)
    return replace(result, calibration=evidence)


@dataclass(frozen=True)
class _SequentialMassCalibrationFit(MassCalibrationFit):
    """Preserve every actual float64 square-root/clip/square operation."""

    transforms: tuple[MassCalibrationFit, ...] = ()

    def apply(self, mass: float | np.ndarray) -> float | np.ndarray:
        result = mass
        for transform in self.transforms:
            result = transform.apply(result)
        return result


def calibration_steps(fit: MassCalibrationFit | None) -> tuple[MassCalibrationFit, ...]:
    """Return applied transforms in execution order, retaining applied identity fits."""
    if fit is None:
        return ()
    return fit.transforms if isinstance(fit, _SequentialMassCalibrationFit) else (fit,)


def calibration_summary_coefficients(steps: Sequence[MassCalibrationFit]) -> tuple[float, float]:
    """Compute a canonical unclipped algebraic summary, not a forward substitute."""
    slope, intercept = 1.0, 0.0
    for step in steps:
        _check_fit(step)
        slope, intercept = step.sqrt_slope * slope, step.sqrt_slope * intercept + step.sqrt_intercept
        if not np.isfinite([slope, intercept]).all() or slope <= 0:
            raise ValueError("calibration composition produced invalid summary coefficients")
    return slope, intercept


def _coefficient_fit(calibration: Mapping) -> MassCalibrationFit:
    try:
        fit = MassCalibrationFit(
            sqrt_slope=float(calibration["sqrt_slope"]),
            sqrt_intercept=float(calibration["sqrt_intercept"]),
            rms_residual_ppm=0.0,
            n_points=0,
            residuals_da=(),
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("applied calibration has invalid coefficients") from exc
    _check_fit(fit)
    return fit


def fit_from_calibration(calibration: Mapping[str, Any] | None) -> MassCalibrationFit | None:
    """Reconstruct the applied transform, including ordered repeated calibrations.

    Summary coefficients are checked but never replace sequential float64
    application. Older composition evidence containing both input transforms
    is also reconstructed, so saved compositions keep their original semantics.
    """
    return _fit_from_calibration(calibration, depth=0)


def _fit_from_calibration(calibration: Mapping | None, *, depth: int) -> MassCalibrationFit | None:
    if depth > 64:
        raise ValueError("calibration composition nesting is too deep")
    if calibration is None:
        return None
    if not isinstance(calibration, Mapping):
        raise ValueError("calibration must be an object")
    if calibration.get("status") != "applied":
        return None
    fit = _coefficient_fit(calibration)
    provenance = calibration.get("provenance")
    legacy_composition = (
        isinstance(provenance, Mapping)
        and provenance.get("operation") == "compose_mass_calibration"
    )
    inherited = None
    legacy_coefficients = None
    if legacy_composition:
        if provenance.get("order") != "applied_after_current":
            raise ValueError("calibration composition has an invalid execution order")
        inputs = []
        for name in ("input_calibration", "applied_calibration"):
            item = provenance.get(name)
            if not isinstance(item, Mapping) or item.get("status") not in {"applied", "not_applied"}:
                raise ValueError("calibration composition is missing valid input transforms")
            inputs.append(_fit_from_calibration(item, depth=depth + 1))
        before, after = inputs
        inherited = (*calibration_steps(before), *calibration_steps(after))
        a1, b1 = (before.sqrt_slope, before.sqrt_intercept) if before else (1.0, 0.0)
        a2, b2 = (after.sqrt_slope, after.sqrt_intercept) if after else (1.0, 0.0)
        legacy_coefficients = (a2 * a1, a2 * b1 + b2)
    if "ordered_transforms" in calibration:
        records = calibration["ordered_transforms"]
        if not isinstance(records, (list, tuple)) or not 1 <= len(records) <= 256:
            raise ValueError("ordered calibration needs between 1 and 256 transforms")
        if any(not isinstance(record, Mapping) for record in records):
            raise ValueError("ordered calibration transforms must be objects")
        if any(set(record) != {"sqrt_slope", "sqrt_intercept"} for record in records):
            raise ValueError("ordered calibration transforms must contain only sqrt coefficients")
        steps = tuple(_coefficient_fit(record) for record in records)
        if inherited is not None and [
            (step.sqrt_slope, step.sqrt_intercept) for step in steps
        ] != [(step.sqrt_slope, step.sqrt_intercept) for step in inherited]:
            raise ValueError("ordered transforms disagree with composition provenance")
        expected = calibration_summary_coefficients(steps)
    elif inherited is not None:
        steps = inherited
        expected = legacy_coefficients
    else:
        return fit
    if not 1 <= len(steps) <= 256:
        raise ValueError("ordered calibration needs between 1 and 256 transforms")
    if (fit.sqrt_slope, fit.sqrt_intercept) != expected:
        raise ValueError("calibration summary coefficients disagree with ordered transforms")
    return _SequentialMassCalibrationFit(
        sqrt_slope=fit.sqrt_slope, sqrt_intercept=fit.sqrt_intercept,
        rms_residual_ppm=0.0, n_points=0, residuals_da=(), transforms=steps,
    )


def inverse_calibrated_mass(
    mass: float | np.ndarray, fit: MassCalibrationFit | None
) -> float | np.ndarray:
    """Invert the positive sqrt branch; reject unreachable/ambiguous masses."""
    values = np.asarray(mass, dtype=np.float64)
    if not np.isfinite(values).all() or np.any(values < 0):
        raise ValueError("calibrated masses must be finite and nonnegative")
    if fit is None:
        return float(values) if values.ndim == 0 else values.copy()
    _check_fit(fit)
    if isinstance(fit, _SequentialMassCalibrationFit):
        result = values
        for step in reversed(fit.transforms):
            result = inverse_calibrated_mass(result, step)
        return float(result) if values.ndim == 0 else result
    roots = (np.sqrt(values) - fit.sqrt_intercept) / fit.sqrt_slope
    if np.any(roots < 0) or (fit.sqrt_intercept < 0 and np.any(values == 0)):
        raise ValueError("calibrated mass has no unique inverse on the source mass scale")
    with np.errstate(over="ignore", invalid="ignore"):
        result = roots ** 2
    if not np.isfinite(result).all():
        raise ValueError("inverse calibration produced non-finite masses")
    return float(result) if values.ndim == 0 else result


def source_mass_window(
    lo: float, hi: float, fit: MassCalibrationFit | None
) -> tuple[float, float]:
    """Map an inclusive displayed window to original-axis event/filter bounds.

    A clipped plateau is included when its final displayed mass lies in the
    window, including a positive minimum after repeated transforms. A window
    wholly below the reachable range raises ValueError; squaring a negative
    inverse root would otherwise include unrelated ions.
    """
    lo, hi = float(lo), float(hi)
    if not np.isfinite([lo, hi]).all() or lo >= hi:
        raise ValueError("mass window needs finite increasing bounds")
    if fit is None:
        return lo, hi
    _check_fit(fit)
    with np.errstate(over="ignore"):
        minimum = float(fit.apply(0.0))
    if not np.isfinite(minimum):
        raise ValueError("calibration produced a non-finite lower mass limit")
    if hi < minimum:
        raise ValueError("mass window lies below the calibrated mass range")
    source_lo = 0.0 if lo <= minimum else _inclusive_source_bound(lo, fit, upper=False)
    source_hi = _inclusive_source_bound(hi, fit, upper=True)
    if source_hi <= source_lo:
        raise ValueError("mass window has no representable source interval")
    return source_lo, source_hi


def _inclusive_source_bound(value: float, fit: MassCalibrationFit, *, upper: bool) -> float:
    """Round an inverse bound to match inclusive float64 forward comparisons.

    Analytic inversion can shift an exact boundary ion by a few ULPs. Usually
    one or two adjacent floats resolve this. Near a flat low-mass segment the
    forward operation can have a wider floating-point plateau; binary search
    over nonnegative float64 bit patterns then gives the correct bound without
    an unbounded nextafter loop or an arbitrary mass tolerance.
    """
    try:
        bound = float(inverse_calibrated_mass(value, fit))
    except ValueError:
        # A chain may have a clipped plateau at a positive final mass. Its
        # inverse is not a point; the monotone forward search below resolves
        # the inclusive interval without widening the displayed window.
        bound = None

    def after_threshold(mass: float) -> bool:
        with np.errstate(over="ignore", invalid="ignore"):
            predicted = float(fit.apply(mass))
        return predicted > value if upper else predicted >= value

    for _ in range(16 if bound is not None else 0):
        if upper:
            if after_threshold(bound):
                bound = float(np.nextafter(bound, -np.inf))
            elif after_threshold(float(np.nextafter(bound, np.inf))):
                return bound
            else:
                bound = float(np.nextafter(bound, np.inf))
        elif not after_threshold(bound):
            bound = float(np.nextafter(bound, np.inf))
        elif bound == 0 or not after_threshold(float(np.nextafter(bound, -np.inf))):
            return bound
        else:
            bound = float(np.nextafter(bound, -np.inf))

    low_bits, high_bits = 0, 0x7FEFFFFFFFFFFFFF

    def from_bits(bits: int) -> float:
        return float(np.asarray(bits, dtype=np.uint64).view(np.float64))

    if not after_threshold(from_bits(high_bits)):
        return from_bits(high_bits)
    while low_bits < high_bits:
        middle = (low_bits + high_bits) // 2
        if after_threshold(from_bits(middle)):
            high_bits = middle
        else:
            low_bits = middle + 1
    return from_bits(low_bits - 1 if upper else low_bits)


def source_window(
    mass: float | None = None,
    lo: float | None = None,
    hi: float | None = None,
    tolerance: float = 0.25,
    fit: MassCalibrationFit | None = None,
) -> tuple[float, float]:
    """Resolve either an explicit window or a displayed center and tolerance."""
    if lo is None and hi is None:
        if mass is None or not np.isfinite(tolerance) or tolerance <= 0:
            raise ValueError("mass and positive finite tolerance are required")
        lo, hi = float(mass) - tolerance, float(mass) + tolerance
    elif lo is None or hi is None:
        raise ValueError("both mass-window bounds are required")
    return source_mass_window(lo, hi, fit)


def calibration_list_to_dict(
    references: Sequence[Mapping[str, Any]],
    *,
    source: str = "",
    fit: MassCalibrationFit | None = None,
) -> dict[str, Any]:
    """Export explicit exact masses using the Qt calibration-list v1 schema."""
    rows = _references(references)
    if any(not row["label"] for row in rows):
        raise ValueError("saved references require non-empty labels")
    if fit is not None:
        _check_fit(fit)
    return {
        "schema_version": SCHEMA_VERSION,
        "source": str(source),
        "sqrt_slope": None if fit is None else fit.sqrt_slope,
        "sqrt_intercept": None if fit is None else fit.sqrt_intercept,
        "references": [{"formula": row["label"], "observed_mass": row["observed_mass"],
                        "exact_mass": row["exact_mass"]} for row in rows],
    }


def calibration_list_from_dict(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Import v1 reference rows; saved fit coefficients are evidence only.

    Observations are retained for inspection. Relocking on a different sample
    remains an explicit analyst action before preview/apply.
    """
    if not isinstance(payload, Mapping) or payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported calibration list schema version")
    for key in ("sqrt_slope", "sqrt_intercept"):
        value = payload.get(key)
        if value is not None:
            try:
                finite = np.isfinite(float(value))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("saved fit coefficients must be finite") from exc
            if not finite:
                raise ValueError("saved fit coefficients must be finite")
    rows = _references(payload.get("references"))
    if any(not row["label"] for row in rows):
        raise ValueError("saved references require non-empty labels")
    return rows
