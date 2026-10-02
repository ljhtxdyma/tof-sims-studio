"""Interactive spectral analysis tools backing the GUI Spectral Viewer.

These are thin, testable controllers over the existing annotation backend:

* :func:`mass_calculator` — formula -> exact mass + composition (Mass Calculator)
* :func:`isotope_overlay` — formula -> natural isotope pattern (Isotopes tool)
* :func:`dataset_total_spectrum` — total (pixel-summed) spectrum of a dataset
* :func:`compound_id_matches` — reference-spectrum matching (Compound ID)
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from tof_sims_studio.core.annotation.formula import formula_mass, parse_formula
from tof_sims_studio.core.annotation.isotopes import isotope_markers
from tof_sims_studio.core.annotation.tofdr_reference import (
    ReferenceSpectrumMatch,
    match_reference_spectra,
)


@dataclass(frozen=True)
class MassCalculation:
    """Result of the Mass Calculator tool."""

    formula: str
    composition: dict[str, int]
    exact_mass: float


def mass_calculator(formula: str) -> MassCalculation:
    """Compute the exact mass and element composition of a chemical formula."""
    text = (formula or "").strip()
    if not text:
        raise ValueError("formula must not be empty")
    composition = parse_formula(text)
    if not composition:
        raise ValueError(f"could not parse formula: {formula!r}")
    return MassCalculation(
        formula=text,
        composition=dict(composition),
        exact_mass=float(formula_mass(text)),
    )


@dataclass(frozen=True)
class IsotopeOverlayMarker:
    """A single stick of an isotope-pattern overlay (absolute m/z)."""

    mass: float
    relative_intensity: float
    label: str


def isotope_overlay(
    formula: str, *, min_relative_intensity: float = 0.01
) -> tuple[IsotopeOverlayMarker, ...]:
    """Natural isotopic distribution of ``formula`` as absolute-m/z markers.

    The monoisotopic (most-abundant) peak is included at relative intensity 1.0;
    satellite peaks are placed at their absolute m/z and pruned below
    ``min_relative_intensity``. Markers are returned sorted by ascending mass.
    """
    text = (formula or "").strip()
    if not text:
        raise ValueError("formula must not be empty")
    composition = parse_formula(text)
    if not composition:
        raise ValueError(f"could not parse formula: {formula!r}")

    base_mass = float(formula_mass(text))
    markers = [IsotopeOverlayMarker(mass=base_mass, relative_intensity=1.0, label=text)]
    for marker in isotope_markers(
        composition, min_relative_intensity=min_relative_intensity
    ):
        markers.append(
            IsotopeOverlayMarker(
                mass=base_mass + float(marker.delta_mass),
                relative_intensity=float(marker.relative_intensity),
                label=str(marker.label),
            )
        )
    markers = [m for m in markers if m.relative_intensity >= min_relative_intensity]
    markers.sort(key=lambda m: m.mass)
    return tuple(markers)


def dataset_total_spectrum(dataset, cycle: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(mass_axis, total_spectrum)`` summed over all pixels of a cycle."""
    cube = getattr(dataset, "spectra_cube", None)
    axis = getattr(dataset, "mass_axis", None)
    if cube is None or axis is None:
        raise ValueError("dataset has no spectral cube")
    plane = np.asarray(cube[cycle], dtype=np.float64)
    total = plane.reshape(-1, plane.shape[-1]).sum(axis=0)
    return np.asarray(axis, dtype=np.float64), total


def compound_id_matches(
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    *,
    polarity: str,
    top_n: int = 5,
    **kwargs,
) -> tuple[ReferenceSpectrumMatch, ...]:
    """Rank reference library spectra against an acquired spectrum (Compound ID).

    Returns an empty tuple for an empty or all-zero spectrum so callers can wire
    this directly to a menu action without guarding for "no data".
    """
    axis = np.asarray(mass_axis, dtype=np.float64)
    spec = np.asarray(spectrum, dtype=np.float64)
    if axis.size == 0 or spec.size == 0 or not np.any(spec > 0.0):
        return ()
    return tuple(
        match_reference_spectra(
            axis, spec, polarity=polarity, top_n_matches=top_n, **kwargs
        )
    )
