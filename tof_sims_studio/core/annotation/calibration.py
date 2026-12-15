"""Interactive multi-point mass calibration.

Fits the same square-root mass model used by the automated lock-mass
calibration in :mod:`tof_sims_studio.pipeline.peak_annotation`, but from an
explicit user-supplied set of (observed mass, exact mass) reference pairs so it
can back an interactive calibration dialog.

Model::

    sqrt(m_exact) = slope * sqrt(m_observed) + intercept
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from tof_sims_studio.core.annotation.formula import formula_mass


def apply_sqrt_mass_model(
    sqrt_slope: float, sqrt_intercept: float, mass: float | np.ndarray
) -> float | np.ndarray:
    """Map observed mass(es) onto the calibrated scale with the sqrt model.

    The single definition of ``sqrt(m_exact) = slope * sqrt(m_observed) +
    intercept``; every caller (fit objects, dialogs, audit rows) goes through it
    so the displayed and the applied calibration cannot drift apart.
    """
    arr = np.asarray(mass, dtype=np.float64)
    root = np.clip(
        sqrt_slope * np.sqrt(np.clip(arr, 0.0, None)) + sqrt_intercept, 0.0, None
    )
    out = root**2
    if np.ndim(mass) == 0:
        return float(out)
    return out


@dataclass(frozen=True)
class CalibrationReference:
    """One auditable reference point used by a mass-calibration fit.

    ``residual_da`` follows the convention ``exact - calibrated``.  Keeping
    every input and fitted value on the result object lets the UI and exports
    explain a calibration without recomputing or guessing its evidence.
    """

    formula: str
    observed_mass: float
    exact_mass: float
    calibrated_mass: float
    residual_da: float
    residual_ppm: float


@dataclass(frozen=True)
class MassCalibrationFit:
    """Result of fitting the square-root mass calibration model."""

    sqrt_slope: float
    sqrt_intercept: float
    rms_residual_ppm: float
    n_points: int
    residuals_da: tuple[float, ...]
    references: tuple[CalibrationReference, ...] = ()
    # Pearson r between sqrt(observed) and sqrt(exact); TOF-DR shows this as
    # "Correl.".  Defaults keep legacy constructions (e.g. worker replays)
    # source-compatible; 0.0 means "not computed".
    correlation: float = 0.0

    def apply(self, mass: float | np.ndarray) -> float | np.ndarray:
        """Map an observed mass (or array) onto the calibrated mass scale."""
        return apply_sqrt_mass_model(self.sqrt_slope, self.sqrt_intercept, mass)

    @property
    def max_abs_residual_ppm(self) -> float:
        """Largest absolute reference residual, or zero for legacy fits."""
        if not self.references:
            return 0.0
        return max(abs(reference.residual_ppm) for reference in self.references)

    @property
    def reference_mass_range(self) -> tuple[float, float] | None:
        """Inclusive exact-mass range covered by the reference peaks."""
        if not self.references:
            return None
        masses = [reference.exact_mass for reference in self.references]
        return min(masses), max(masses)


def fit_mass_calibration(
    observed: Sequence[float],
    exact: Sequence[float],
    *,
    labels: Sequence[str] | None = None,
) -> MassCalibrationFit:
    """Fit ``sqrt(m_exact) = slope * sqrt(m_observed) + intercept``.

    Residuals are evaluated in real mass units and reported as an RMS ppm error,
    matching the QC convention used elsewhere in the project.
    """
    obs = np.asarray(observed, dtype=np.float64)
    exa = np.asarray(exact, dtype=np.float64)
    if obs.shape != exa.shape:
        raise ValueError("observed and exact must have the same length")
    if obs.ndim != 1 or obs.size < 2:
        raise ValueError("at least two reference points are required")
    if labels is not None and len(labels) != obs.size:
        raise ValueError("labels must have the same length as observed")
    if not np.isfinite(obs).all() or not np.isfinite(exa).all() or np.any(obs <= 0) or np.any(exa <= 0):
        raise ValueError("observed and exact masses must be finite and positive")

    sqrt_obs = np.sqrt(obs)
    sqrt_exa = np.sqrt(exa)
    for name, roots in (("observed", sqrt_obs), ("exact", sqrt_exa)):
        ordered = np.sort(roots)
        if np.any(np.diff(ordered) <= np.maximum(ordered[:-1], ordered[1:]) * 1e-10):
            raise ValueError(f"{name} reference masses must be distinct and numerically separated")
    coefficients, _, rank, _, _ = np.polyfit(sqrt_obs, sqrt_exa, 1, full=True)
    slope, intercept = coefficients
    if rank != 2 or not np.isfinite(coefficients).all() or slope <= 0:
        raise ValueError("calibration requires a full-rank fit with a positive slope")
    predicted = np.clip(slope * sqrt_obs + intercept, 0.0, None) ** 2
    if float(np.std(sqrt_obs)) > 0.0 and float(np.std(sqrt_exa)) > 0.0:
        correlation = float(np.corrcoef(sqrt_obs, sqrt_exa)[0, 1])
    else:
        correlation = 1.0
    residuals = exa - predicted
    with np.errstate(divide="ignore", invalid="ignore"):
        ppm = np.where(exa > 0.0, residuals / exa * 1.0e6, 0.0)
    rms_residual_ppm = float(np.sqrt(np.mean(ppm ** 2)))
    if not np.isfinite(predicted).all() or not np.isfinite(rms_residual_ppm):
        raise ValueError("calibration produced non-finite fitted masses or residuals")
    reference_labels = list(labels) if labels is not None else [""] * obs.size
    references = tuple(
        CalibrationReference(
            formula=str(label),
            observed_mass=float(observed_mass),
            exact_mass=float(exact_mass),
            calibrated_mass=float(calibrated_mass),
            residual_da=float(residual_da),
            residual_ppm=float(residual_ppm),
        )
        for label, observed_mass, exact_mass, calibrated_mass, residual_da, residual_ppm in zip(
            reference_labels,
            obs,
            exa,
            predicted,
            residuals,
            ppm,
            strict=True,
        )
    )
    return MassCalibrationFit(
        sqrt_slope=float(slope),
        sqrt_intercept=float(intercept),
        rms_residual_ppm=rms_residual_ppm,
        n_points=int(obs.size),
        residuals_da=tuple(float(r) for r in residuals),
        references=references,
        correlation=correlation,
    )


def calibration_fit_from_pairs(
    pairs: Iterable[tuple[float, str]],
) -> MassCalibrationFit:
    """Fit a calibration from ``(observed_mass, formula)`` reference pairs.

    Each formula's exact mass is resolved with
    :func:`tof_sims_studio.core.annotation.formula.formula_mass`. Rows with a
    blank/whitespace formula are skipped. At least two valid pairs are required.
    """
    observed: list[float] = []
    exact: list[float] = []
    labels: list[str] = []
    for obs_mass, formula in pairs:
        text = (formula or "").strip()
        if not text:
            continue
        observed.append(float(obs_mass))
        exact.append(float(formula_mass(text)))
        labels.append(text)
    if len(observed) < 2:
        raise ValueError("at least two valid (mass, formula) pairs are required")
    return fit_mass_calibration(observed, exact, labels=labels)
