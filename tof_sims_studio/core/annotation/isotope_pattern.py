"""Observed isotope-pattern scoring for peak annotation.

This module turns the TOF-DR isotope table into spectrum-level evidence.  It is
inspired by the isotope-group matching approach used by ``tof-apt``, but keeps
the implementation deterministic and exact-mass aware for TOF-SIMS annotation.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from tof_sims_studio.core.annotation.isotopes import isotope_markers


@dataclass(frozen=True)
class IsotopePatternPoint:
    label: str
    delta_mass: float
    expected_relative_intensity: float
    observed_relative_intensity: float
    score: float
    matched: bool


@dataclass(frozen=True)
class IsotopePatternEvidence:
    score: float
    matched_markers: int
    tested_markers: int
    points: tuple[IsotopePatternPoint, ...]

    def summary_note(self) -> str:
        details = "; ".join(
            (
                f"{point.label} delta {point.delta_mass:.4f} Da "
                f"expected {point.expected_relative_intensity:.2f} "
                f"observed {point.observed_relative_intensity:.2f}"
            )
            for point in self.points[:4]
        )
        return (
            "Observed isotope pattern: "
            f"{self.matched_markers}/{self.tested_markers} markers matched"
            + (f"; {details}" if details else "")
        )


def score_isotope_pattern(
    composition: Mapping[str, int],
    measured_mass: float,
    *,
    mass_axis: np.ndarray | None,
    spectrum: np.ndarray | None,
    tolerance_da: float,
    max_markers: int = 6,
) -> IsotopePatternEvidence | None:
    """Compare the observed isotope envelope with the theoretical one.

    Improvements over a simple marker check (grounded in the Seven Golden Rules /
    SIRIUS isotope-pattern methodology):

    * the theoretical envelope is extended past M+2 (to ~M+5) so multi-halogen /
      metal clusters (Cl2, Br, Sn, Pb, Ag, ...) keep their distinctive signature;
    * fine isotope markers are grouped into *nominal* isotope peaks (M+1, M+2, ...)
      that match the instrument's unit resolution;
    * observed intensities use the integrated peak **area** (robust to noise),
      normalised to the monoisotopic peak area;
    * a predicted *strong* marker that is missing from the spectrum incurs a hard
      penalty (a formula claiming Cl/metal but lacking M+2 is near-vetoed).
    """
    if mass_axis is None or spectrum is None:
        return None
    axis = np.asarray(mass_axis, dtype=np.float64)
    values = np.asarray(spectrum, dtype=np.float64)
    if axis.size != values.size or axis.size == 0:
        return None

    markers = isotope_markers(composition, max_delta_da=5.2, min_relative_intensity=0.01)
    if not markers:
        return None

    window = max(float(tolerance_da), _median_axis_step(axis) * 1.5, 0.03)
    apex_area = _window_area(axis, values, measured_mass, window)
    if apex_area <= 0:
        return None

    # Group the convolved fine markers into nominal isotope peaks
    # (..., M-2, M-1, M+1, M+2, ...). Negative nominals matter for elements whose
    # most-abundant isotope is not the lightest (Ba, Pb, Sn, Sr, Ti, ...): their
    # discriminating envelope sits *below* the monoisotopic/base peak.
    grouped: dict[int, list[float]] = {}
    for marker in markers:
        nominal = int(round(marker.delta_mass))
        if nominal == 0:
            continue
        bucket = grouped.setdefault(nominal, [0.0, 0.0])
        bucket[0] += float(marker.relative_intensity)
        bucket[1] += float(marker.relative_intensity) * float(marker.delta_mass)

    # Axis bounds: use the (cheaper) first/last elements when finite — the
    # grids are sorted ascending, so this equals nanmin/nanmax for real axes
    # while avoiding the two full-array reductions per candidate.
    low = float(axis[0]) if np.isfinite(axis[0]) else float(np.nanmin(axis))
    high = float(axis[-1]) if np.isfinite(axis[-1]) else float(np.nanmax(axis))
    points: list[IsotopePatternPoint] = []
    penalty = 0.0
    for nominal in sorted(grouped):
        if len(points) >= max_markers:
            break
        sum_rel, weighted_delta = grouped[nominal]
        if sum_rel <= 0:
            continue
        mean_delta = weighted_delta / sum_rel
        center_mass = measured_mass + mean_delta
        if center_mass < low - window or center_mass > high + window:
            continue
        expected = float(sum_rel)
        observed = _window_area(axis, values, center_mass, window) / apex_area
        # Asymmetric tolerance: a predicted isotope that is *present but larger*
        # than expected is usually isobaric overlap in a congested inorganic
        # spectrum (weak evidence against the ID), whereas a predicted isotope
        # that is *missing / too small* is strong negative evidence. Scoring the
        # two directions differently keeps genuine multi-isotope envelopes
        # (Ba, Pb, Sn, ...) from being vetoed by overlap on their M-1/M-2 peaks.
        if observed >= expected:
            allowed_error = max(expected, 0.25) * 2.0
            if observed - expected > allowed_error:
                # Observed grossly exceeds the predicted satellite: a coincidental
                # ion overlaps this isotope position (a satellite cannot dwarf its
                # parent), so it carries no information about this formula. Skip it
                # rather than scoring a failed isotope -- otherwise a carbon-rich
                # formula is crushed whenever its M+1 lands on a neighbour.
                continue
            point_score = max(0.0, 1.0 - (observed - expected) / allowed_error)
        else:
            allowed_error = _allowed_relative_error(expected)
            point_score = max(0.0, 1.0 - (expected - observed) / allowed_error)
        matched = point_score >= 0.55
        # Hard penalty for a missing strong marker (decisive negative evidence).
        if expected >= 0.15 and observed < 0.35 * expected:
            penalty += min(0.6, expected)
        points.append(
            IsotopePatternPoint(
                label=f"M{nominal:+d}",
                delta_mass=float(mean_delta),
                expected_relative_intensity=expected,
                observed_relative_intensity=float(observed),
                score=float(max(0.0, min(1.0, point_score))),
                matched=matched,
            )
        )

    if not points:
        return None

    weights = [max(0.05, min(1.0, point.expected_relative_intensity)) for point in points]
    weighted_score = sum(point.score * weight for point, weight in zip(points, weights)) / sum(
        weights
    )
    weighted_score = max(0.0, weighted_score - penalty)
    matched_count = sum(1 for point in points if point.matched)
    return IsotopePatternEvidence(
        score=float(round(max(0.0, min(1.0, weighted_score)), 4)),
        matched_markers=matched_count,
        tested_markers=len(points),
        points=tuple(points),
    )


# Strong, decisive M+2 fingerprints (element, atom count, expected M+2/M ratio).
# The M+2 of these heavy isotopes sits at ~+1.998 Da -- distinct from the CHNO
# M+2 (~+2.004 Da from 18O / two 13C) -- and its *ratio* identifies the element:
# Cl 0.32, Cu 0.45, Br 0.97 per atom. This is the human "there's a 45% M+2 ->
# it's copper" reasoning, made quantitative.
_HEAVY_M2_DELTA = 1.9978
# (element, atom count, expected M+2/M ratio, expected M+4/M ratio). The M+4 ratio
# is 0.0 for single-atom signatures (no significant M+4). Two-atom halogens have a
# decisive M+4 (Cl2 0.102, Br2 0.946) that MUST be present -- otherwise a lone
# neighbour ~+1.998 Da away that merely mimics the M+2 ratio is a false positive.
_HEAVY_M2_SIGNATURES: tuple[tuple[str, int, float, float], ...] = (
    ("Cl", 1, 0.320, 0.0),
    ("Cl", 2, 0.640, 0.102),
    ("Cu", 1, 0.446, 0.0),
    ("Br", 1, 0.973, 0.0),
    ("Br", 2, 1.945, 0.946),
)


def detect_heavy_isotope_elements(
    measured_mass: float,
    mass_axis: np.ndarray | None,
    spectrum: np.ndarray | None,
    *,
    rel_tol: float = 0.22,
    min_ratio: float = 0.12,
) -> list[tuple[str, int]]:
    """Identify heavy elements from a strong M+2 companion at +1.998 Da.

    Returns ``[(element, count), ...]`` whose per-atom M+2/M ratio matches the
    observed one within ``rel_tol``. Conservative by design: requires a
    substantial M+2 (``min_ratio``) probed in a tight window centred on the
    heavy-isotope delta, so clean CHNO peaks (whose tiny M+2 sits ~6 mDa higher)
    do not trigger a false metal/halogen.
    """
    if mass_axis is None or spectrum is None:
        return []
    axis = np.asarray(mass_axis, dtype=np.float64)
    values = np.asarray(spectrum, dtype=np.float64)
    if axis.size != values.size or axis.size == 0:
        return []
    window = max(_median_axis_step(axis) * 2.0, 0.005)
    apex = _window_area(axis, values, measured_mass, window)
    if apex <= 0:
        return []
    # Position guard: the strong +2 signal must sit *precisely* at the heavy
    # isotope delta (~+1.998), not at the CHNO M+2 (~+2.004, +18O / 2x13C) or a
    # random neighbour. Locate the max-intensity bin in the +2 region and require
    # it within 5 mDa of the heavy delta -- this is what keeps clean CHNO peaks
    # (and congested neighbours) from triggering a false metal/halogen call.
    lo = measured_mass + _HEAVY_M2_DELTA - 0.018
    hi = measured_mass + _HEAVY_M2_DELTA + 0.018
    region = (axis >= lo) & (axis <= hi)
    if not np.any(region):
        return []
    region_idx = np.where(region)[0]
    peak_idx = region_idx[int(np.argmax(values[region_idx]))]
    if abs(float(axis[peak_idx]) - (measured_mass + _HEAVY_M2_DELTA)) > 0.005:
        return []
    ratio = _window_area(axis, values, float(axis[peak_idx]), window) / apex
    if ratio < min_ratio:
        return []
    best: dict[str, tuple[int, float]] = {}
    for element, count, expected, m4_expected in _HEAVY_M2_SIGNATURES:
        if abs(ratio - expected) > rel_tol * expected:
            continue
        # Two-atom halogen (Cl2/Br2): require the decisive M+4 companion at
        # +2*delta. A coincidental neighbour mimics the M+2 ratio but has no M+4,
        # so without it the 2-atom call is rejected as a false positive.
        if m4_expected > 0.0 and not _m4_present(
            axis, values, measured_mass, apex, window, m4_expected
        ):
            continue
        delta = abs(ratio - expected)
        if element not in best or delta < best[element][1]:
            best[element] = (count, delta)
    return [(element, count) for element, (count, _) in best.items()]


def _m4_present(
    axis: np.ndarray,
    values: np.ndarray,
    measured_mass: float,
    apex: float,
    window: float,
    m4_expected: float,
) -> bool:
    """Is the M+4 companion (at +2*heavy-delta) present near its expected ratio?"""
    center = measured_mass + 2.0 * _HEAVY_M2_DELTA
    region = (axis >= center - 0.018) & (axis <= center + 0.018)
    if not np.any(region):
        return False
    region_idx = np.where(region)[0]
    peak_idx = region_idx[int(np.argmax(values[region_idx]))]
    if abs(float(axis[peak_idx]) - center) > 0.010:
        return False
    m4_ratio = _window_area(axis, values, float(axis[peak_idx]), window) / apex
    # Lower bound only: congestion can raise M+4, but a clearly-absent M+4
    # (< half the expected ratio) rules out the 2-atom signature.
    return m4_ratio >= m4_expected * 0.5


# Isotope-satellite labelling constants.
_C13_DELTA = 1.003355
_C13_ABUNDANCE = 0.0107
_M2_PER_ATOM = {"Cl": 0.320, "Cu": 0.446, "Br": 0.973}
_M2_ISOTOPE_LABEL = {"Cl": "37Cl", "Cu": "65Cu", "Br": "81Br"}


def label_isotope_satellites(
    peaks: list[dict], *, mass_tol: float = 0.012
) -> list[dict]:
    """Tag peaks that are the 13C M+1 or 65Cu/37Cl/81Br M+2 satellite of a stronger
    parent, so a satellite is recognised as the parent's isotope rather than given
    its own (usually spurious) organic formula -- mirroring how TOF-DR labels
    ``65Cu`` / ``37Cl`` peaks.

    ``peaks`` are dicts with ``mass``, ``intensity`` and (assigned) ``formula``.
    A satellite must be weaker than its parent and its intensity must match the
    parent's predicted isotope ratio (¹³C: n_C * 1.07%; M+2: per-atom ratio). Sets
    ``isotope_of`` (parent formula) and ``satellite_label`` on each satellite.
    """
    from tof_sims_studio.core.annotation.formula import parse_formula

    out = [dict(p) for p in peaks]
    order = sorted(range(len(out)), key=lambda i: float(out[i].get("mass", 0.0)))
    marr = np.array([float(out[i].get("mass", 0.0)) for i in order])

    def parent_at(target: float) -> dict | None:
        if marr.size == 0:
            return None
        j = int(np.argmin(np.abs(marr - target)))
        if abs(float(marr[j]) - target) > mass_tol:
            return None
        return out[order[j]]

    def counts_of(peak: dict) -> dict | None:
        try:
            return parse_formula(peak.get("formula", ""))
        except Exception:
            return None

    for idx in order:
        peak = out[idx]
        intensity = float(peak.get("intensity", 0.0))
        if intensity <= 0:
            continue
        mass = float(peak.get("mass", 0.0))
        # 13C M+1 satellite of a carbon-bearing parent.
        parent = parent_at(mass - _C13_DELTA)
        if parent is not None and float(parent.get("intensity", 0.0)) > intensity:
            cnts = counts_of(parent)
            n_c = cnts.get("C", 0) if cnts else 0
            if n_c > 0:
                expected = n_c * _C13_ABUNDANCE * float(parent["intensity"])
                if 0.4 * expected <= intensity <= 2.5 * expected:
                    peak["isotope_of"] = parent.get("formula", "")
                    peak["satellite_label"] = "13C"
                    continue
        # Heavy M+2 satellite (Cl/Cu/Br) of a parent containing that element.
        parent = parent_at(mass - _HEAVY_M2_DELTA)
        if parent is not None and float(parent.get("intensity", 0.0)) > intensity:
            cnts = counts_of(parent)
            if cnts:
                for element, per_atom in _M2_PER_ATOM.items():
                    n = cnts.get(element, 0)
                    if n >= 1:
                        expected = per_atom * n * float(parent["intensity"])
                        if 0.4 * expected <= intensity <= 2.5 * expected:
                            peak["isotope_of"] = parent.get("formula", "")
                            peak["satellite_label"] = _M2_ISOTOPE_LABEL[element]
                            break
    return out


def _allowed_relative_error(expected_relative_intensity: float) -> float:
    expected = max(0.0, float(expected_relative_intensity))
    if expected >= 0.25:
        return max(0.12, expected)
    if expected >= 0.05:
        return max(0.05, expected * 0.55)
    return 0.035


# The median axis step is identical for every candidate scored against one
# spectrum, but np.median over a multi-100k-point diff array is expensive. Cache
# it by a cheap array fingerprint so it is computed once per annotate_peaks call
# (was the single largest annotation hotspot on wide-range organic spectra).
_AXIS_STEP_CACHE: dict[tuple[int, int, float, float], float] = {}


def _median_axis_step(axis: np.ndarray) -> float:
    if axis.size < 2:
        return 0.0
    key = (id(axis), axis.size, float(axis[0]), float(axis[-1]))
    cached = _AXIS_STEP_CACHE.get(key)
    if cached is not None:
        return cached
    steps = np.abs(np.diff(axis))
    finite = steps[np.isfinite(steps) & (steps > 0)]
    value = float(np.median(finite)) if finite.size else 0.0
    if len(_AXIS_STEP_CACHE) > 64:
        _AXIS_STEP_CACHE.clear()
    _AXIS_STEP_CACHE[key] = value
    return value


def _window_area(
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    center_mass: float,
    window_da: float,
) -> float:
    """Integrated counts in a window (robust isotope-peak intensity estimate).

    Uses binary search (O(log N)) instead of full-axis boolean masking
    (O(N)) — a ~127x speedup on 600k-bin axes. The mass axis must be
    sorted ascending (the SpectrumBuilder grids guarantee this).
    """
    lo = np.searchsorted(mass_axis, center_mass - window_da, side="left")
    hi = np.searchsorted(mass_axis, center_mass + window_da, side="right")
    if lo >= hi:
        return 0.0
    return float(np.sum(spectrum[lo:hi]))

