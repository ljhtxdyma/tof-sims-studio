"""The authoritative, human-editable peak list.

This is the single source of truth for the whole analysis: automatic detection
and formula annotation populate it, the analyst curates it (assign a formula,
add a peak the detector missed, delete a spurious one, flag the doubtful), and
every downstream view reads from it. Manual edits are marked and locked so a
re-detection never overwrites a human decision. Uncertainty is preserved: each
peak keeps its ranked candidates and a status (assigned / ambiguous / unassigned
/ flagged).
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable, Mapping

from tof_sims_studio.core.annotation.formula import formula_mass

# Two top candidates whose scores are this close are reported as ``ambiguous``.
_AMBIGUOUS_PPM_MARGIN = 60.0

# Default integration-window policy when the analyst (or the vendor peak list)
# did not define explicit bounds: apex ± 1.5 FWHM, floored at ±5 mDa. This
# matches the window widths seen in PHI TOF-DR peak windows (e.g. the m/z 118
# peak: centroid 118.055, window 117.997-118.133 ≈ ±2.7 FWHM at MassRes 2343).
_WINDOW_FWHM_FACTOR = 1.5
_WINDOW_MIN_HALF_WIDTH_DA = 0.005

# PeakList JSON schema version. v2 adds the TOF-DR-style peak attributes
# (integration window, RSF, output flags, species color). Readers must treat
# missing keys as defaults so v1 files keep loading unchanged.
PEAKLIST_SCHEMA_VERSION = 2


@dataclass
class Peak:
    """One curated peak: physical quantities + (optional) chemical assignment.

    The optional TOF-DR-style attributes keep the peak list as the single
    object driving downstream views:

    - ``lo_mass``/``hi_mass``: explicit integration window. ``None`` means
      "derive from the detected shape" (see :meth:`integration_window`), never
      "no window".
    - ``rsf``: relative sensitivity factor for semi-quantitation (1.0 = none).
    - ``use_imaging``/``use_profiling``/``use_volume``: which derived views
      this peak participates in (TOF-DR Imaging/Profiling/3D-Imaging toggles).
    - ``species_color``: stable display color name/hex shared by all views.
    """

    peak_id: int
    mass: float
    apex_mass: float
    intensity: float
    area: float
    fwhm_da: float
    resolution: float
    snr: float
    formula: str = ""
    ion_label: str = ""
    confidence: str = ""
    mass_error_ppm: float = math.nan
    candidates: tuple = ()
    provenance: str = "auto"      # "auto" | "manual"
    status: str = "unassigned"    # unassigned | assigned | ambiguous | flagged
    locked: bool = False
    lo_mass: float | None = None
    hi_mass: float | None = None
    rsf: float = 1.0
    use_imaging: bool = True
    use_profiling: bool = True
    use_volume: bool = True
    species_color: str = ""

    def integration_window(self) -> tuple[float, float]:
        """Return the (lo, hi) mass window used to integrate this peak.

        An explicit analyst/vendor window always wins. Otherwise the window is
        derived from the detected peak shape (apex ± 1.5 FWHM, min ±5 mDa), so
        a derived window never pretends to be a deliberate analyst decision --
        ``lo_mass``/``hi_mass`` stay ``None`` until someone sets them.
        """
        if (
            self.lo_mass is not None
            and self.hi_mass is not None
            and float(self.hi_mass) > float(self.lo_mass)
        ):
            return float(self.lo_mass), float(self.hi_mass)
        return _derived_window(self.apex_mass or self.mass, self.fwhm_da)

    def window_as_mass_tolerance(self) -> tuple[float, float]:
        """Return (center, half-width) for legacy mass+tolerance consumers."""
        lo, hi = self.integration_window()
        return (lo + hi) / 2.0, (hi - lo) / 2.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["candidates"] = [list(c) for c in self.candidates]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Peak":
        data = dict(d)
        data["candidates"] = tuple(tuple(c) for c in data.get("candidates", ()))
        # v1 files predate the window/RSF/flag fields; dataclass defaults apply.
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def _derived_window(center: float, fwhm_da: float) -> tuple[float, float]:
    half = max(_WINDOW_FWHM_FACTOR * float(fwhm_da or 0.0), _WINDOW_MIN_HALF_WIDTH_DA)
    center = float(center)
    return center - half, center + half


def peak_window_from_mapping(peak: Mapping) -> tuple[float, float] | None:
    """Integration window for dict-shaped peak payloads (UI/annotation paths).

    Returns ``None`` when the mapping carries neither an explicit window nor a
    usable FWHM, so callers keep their legacy tolerance behaviour instead of
    silently switching to a much narrower integration range.
    """
    lo, hi = peak.get("lo_mass"), peak.get("hi_mass")
    if lo is not None and hi is not None and float(hi) > float(lo):
        return float(lo), float(hi)
    fwhm = peak.get("fwhm_da", peak.get("fwhm"))
    if fwhm is None or not float(fwhm) > 0.0:
        return None
    center = peak.get("apex_mass") or peak.get("mass")
    if center is None:
        return None
    return _derived_window(float(center), float(fwhm))


class PeakList:
    """Ordered, editable collection of :class:`Peak` with curation operations."""

    def __init__(self, peaks: Iterable[Peak] | None = None):
        self.peaks: list[Peak] = list(peaks) if peaks is not None else []

    # -- lookup ---------------------------------------------------------------
    def _get(self, peak_id: int) -> Peak:
        for p in self.peaks:
            if p.peak_id == peak_id:
                return p
        raise KeyError(f"no peak with id {peak_id}")

    def _next_id(self) -> int:
        return (max((p.peak_id for p in self.peaks), default=0)) + 1

    def unassigned(self) -> list[Peak]:
        return [p for p in self.peaks if p.status == "unassigned"]

    def ambiguous(self) -> list[Peak]:
        return [p for p in self.peaks if p.status == "ambiguous"]

    # -- manual curation ------------------------------------------------------
    def assign(self, peak_id: int, formula: str, ion_label: str | None = None) -> Peak:
        """Assign a (possibly custom) formula; marks the peak manual + locked."""
        text = (formula or "").strip()
        if not text:
            raise ValueError("formula must be non-empty")
        exact = float(formula_mass(text))   # raises ValueError on bad syntax
        peak = self._get(peak_id)
        peak.formula = text
        peak.ion_label = ion_label or text
        peak.mass_error_ppm = (
            (peak.mass - exact) / exact * 1_000_000 if exact else math.nan
        )
        peak.provenance = "manual"
        peak.status = "assigned"
        peak.locked = True
        if not peak.confidence:
            peak.confidence = "manual"
        return peak

    def add_manual_peak(self, mass: float, intensity: float = 0.0) -> Peak:
        peak = Peak(
            peak_id=self._next_id(),
            mass=float(mass),
            apex_mass=float(mass),
            intensity=float(intensity),
            area=float(intensity),
            fwhm_da=0.0,
            resolution=0.0,
            snr=0.0,
            provenance="manual",
            status="unassigned",
        )
        self.peaks.append(peak)
        return peak

    def remove(self, peak_id: int) -> None:
        self.peaks = [p for p in self.peaks if p.peak_id != peak_id]

    def flag(self, peak_id: int) -> None:
        self._get(peak_id).status = "flagged"

    def unflag(self, peak_id: int) -> None:
        peak = self._get(peak_id)
        peak.status = "assigned" if peak.formula else "unassigned"

    def lock(self, peak_id: int) -> None:
        self._get(peak_id).locked = True

    def merge_detected(self, detected: Iterable) -> "PeakList":
        """Return a new list keeping locked peaks and adding non-duplicate detections.

        A detected peak is a duplicate of a kept peak when their masses agree to
        within the kept peak's FWHM (or 5 mDa, whichever is larger).
        """
        kept = [p for p in self.peaks if p.locked]
        merged = PeakList([Peak(**{**asdict(p), "candidates": p.candidates}) for p in kept])
        for d in detected:
            tol = max(getattr(d, "fwhm_da", 0.0), 0.005)
            if any(abs(d.mass - k.mass) <= max(tol, k.fwhm_da) for k in kept):
                continue
            merged.peaks.append(_peak_from_detected(merged._next_id(), d))
        merged.peaks.sort(key=lambda p: p.mass)
        return merged

    # -- persistence ----------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema_version": PEAKLIST_SCHEMA_VERSION,
            "peaks": [p.to_dict() for p in self.peaks],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PeakList":
        return cls([Peak.from_dict(p) for p in d.get("peaks", [])])

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @classmethod
    def load(cls, path: str | Path) -> "PeakList":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def to_csv(self, path: str | Path) -> None:
        fields = [
            "peak_id", "mass", "intensity", "area", "fwhm_da", "resolution", "snr",
            "formula", "ion_label", "confidence", "mass_error_ppm", "provenance", "status",
            "lo_mass", "hi_mass", "rsf",
        ]
        with Path(path).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(fields)
            for p in self.peaks:
                writer.writerow([getattr(p, f) for f in fields])


def _peak_from_detected(peak_id: int, detected) -> Peak:
    return Peak(
        peak_id=peak_id,
        mass=float(detected.mass),
        apex_mass=float(getattr(detected, "apex_mass", detected.mass)),
        intensity=float(detected.intensity),
        area=float(getattr(detected, "area", detected.intensity)),
        fwhm_da=float(getattr(detected, "fwhm_da", 0.0)),
        resolution=float(getattr(detected, "resolution", 0.0)),
        snr=float(getattr(detected, "snr", 0.0)),
    )


def build_peak_list(detected: Iterable, annotated: Iterable) -> PeakList:
    """Assemble detected peaks + ranked formula candidates into a PeakList."""
    pl = PeakList([])
    for i, (d, ann) in enumerate(zip(detected, annotated), start=1):
        peak = _peak_from_detected(i, d)
        candidates = tuple(getattr(ann, "candidates", ()) or ())
        peak.candidates = tuple(
            (
                getattr(c, "ion_label", "") or getattr(c, "formula", ""),
                getattr(c, "confidence", ""),
                float(getattr(c, "mass_error_ppm", math.nan)),
            )
            for c in candidates
        )
        best = candidates[0] if candidates else None
        if best is not None:
            peak.formula = getattr(best, "formula", "")
            peak.ion_label = getattr(best, "ion_label", "") or peak.formula
            peak.confidence = getattr(best, "confidence", "")
            peak.mass_error_ppm = float(getattr(best, "mass_error_ppm", math.nan))
            peak.status = "assigned"
            if len(candidates) >= 2:
                second = candidates[1]
                gap = abs(
                    float(getattr(best, "mass_error_ppm", 0.0))
                    - float(getattr(second, "mass_error_ppm", 0.0))
                )
                if gap < _AMBIGUOUS_PPM_MARGIN:
                    peak.status = "ambiguous"
        pl.peaks.append(peak)
    return pl
