"""Portable mass-calibration reference lists (TOF-DR-style Save/Load).

A calibration list is the reusable part of an interactive mass calibration:
the lock-peak formulas plus the exact masses they anchor to.  Saving the
observed masses and fitted coefficients alongside them preserves provenance —
loading a list on another sample re-fits locally, so the saved coefficients
are evidence of where the list came from, never silently reused.

File format (JSON, schema version 1)::

    {
      "schema_version": 1,
      "source": "009_TOF_Pos_Sample_led-Sapphire.raw",
      "sqrt_slope": 1.0000123,
      "sqrt_intercept": -0.00045,
      "references": [
        {"formula": "Al", "observed_mass": 26.9817, "exact_mass": 26.9815},
        ...
      ]
    }
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class CalibrationListEntry:
    """One lock peak of a portable calibration list."""

    formula: str
    observed_mass: float
    exact_mass: float


@dataclass(frozen=True)
class CalibrationList:
    """A saved set of calibration references with fit provenance."""

    entries: tuple[CalibrationListEntry, ...]
    sqrt_slope: float | None = None
    sqrt_intercept: float | None = None
    source: str = ""


def save_calibration_list(
    path: str | Path,
    pairs: Iterable[tuple[float, str]],
    *,
    sqrt_slope: float | None = None,
    sqrt_intercept: float | None = None,
    source: str = "",
) -> Path:
    """Write ``(observed_mass, formula)`` reference pairs as a JSON list.

    Exact masses are recomputed from the formulas at save time so the file is
    self-consistent even if the caller's table drifted.  At least two pairs
    are required — a one-point "list" cannot calibrate anything later.
    """
    from tof_sims_studio.core.annotation.formula import formula_mass

    references: list[dict[str, object]] = []
    for observed_mass, formula in pairs:
        text = (formula or "").strip()
        if not text:
            continue
        observed = float(observed_mass)
        if not np.isfinite(observed) or observed <= 0.0:
            raise ValueError(f"observed mass for {text!r} must be positive")
        references.append(
            {
                "formula": text,
                "observed_mass": observed,
                "exact_mass": float(formula_mass(text)),
            }
        )
    if len(references) < 2:
        raise ValueError("at least two references are required to save a list")
    for coefficient in (sqrt_slope, sqrt_intercept):
        if coefficient is not None and not np.isfinite(float(coefficient)):
            raise ValueError("fit coefficients must be finite when provided")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source": str(source),
        "sqrt_slope": None if sqrt_slope is None else float(sqrt_slope),
        "sqrt_intercept": None if sqrt_intercept is None else float(sqrt_intercept),
        "references": references,
    }
    target = Path(path)
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return target


def load_calibration_list(path: str | Path) -> CalibrationList:
    """Read a saved calibration list, validating schema and masses."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("calibration list must be a JSON object")
    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(
            f"unsupported calibration list schema version: {version!r}"
        )
    rows = raw.get("references")
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("calibration list needs at least two references")
    entries: list[CalibrationListEntry] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"reference {index} must be an object")
        formula = str(row.get("formula") or "").strip()
        if not formula:
            raise ValueError(f"reference {index} has no formula")
        try:
            observed = float(row["observed_mass"])
            exact = float(row["exact_mass"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"reference {index} has invalid masses") from exc
        if not np.isfinite([observed, exact]).all() or observed <= 0.0 or exact <= 0.0:
            raise ValueError(f"reference {index} masses must be positive")
        entries.append(
            CalibrationListEntry(
                formula=formula,
                observed_mass=observed,
                exact_mass=exact,
            )
        )
    slope = raw.get("sqrt_slope")
    intercept = raw.get("sqrt_intercept")
    return CalibrationList(
        entries=tuple(entries),
        sqrt_slope=None if slope is None else float(slope),
        sqrt_intercept=None if intercept is None else float(intercept),
        source=str(raw.get("source") or ""),
    )


def snap_observed_mass(
    mass_axis: Sequence[float],
    intensity: Sequence[float],
    target: float,
    *,
    half_window: float = 0.15,
) -> float:
    """Re-lock a saved observed mass onto the current spectrum.

    Returns the strongest local sample within ``±half_window`` of ``target``;
    when the spectrum is empty or nothing falls inside the window the target
    itself is returned unchanged so the analyst can re-point the row by hand.
    """
    axis = np.asarray(mass_axis, dtype=float)
    counts = np.asarray(intensity, dtype=float)
    if axis.size == 0 or axis.shape != counts.shape:
        return float(target)
    mask = (axis >= float(target) - half_window) & (
        axis <= float(target) + half_window
    )
    if not bool(mask.any()):
        return float(target)
    window_indices = np.flatnonzero(mask)
    best = window_indices[int(np.argmax(counts[mask]))]
    return float(axis[best])
