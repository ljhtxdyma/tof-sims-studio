"""Rank annotated peaks by signal strength.

Kept free of I/O and Qt so the same ranking backs the CLI, the pipeline report
and any future GUI surface.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class RankedPeak:
    """One peak in intensity order, with whatever assignment it earned."""

    rank: int
    mass: float
    apex_mass: float
    intensity: float
    area: float
    fwhm_da: float
    resolution: float
    snr: float
    formula: str
    ion_label: str
    confidence: str
    mass_error_ppm: float | None

    @property
    def assigned(self) -> bool:
        return bool(self.formula)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result else default        # drop NaN


def _optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result else None


def rank_top_peaks(
    peaks: Iterable[Mapping[str, Any]],
    *,
    top_n: int = 20,
    metric: str = "intensity",
) -> list[RankedPeak]:
    """Return the ``top_n`` strongest peaks, strongest first.

    ``metric`` selects apex height (``"intensity"``, the default -- what an
    operator reads off the spectrum) or integrated ``"area"``. Ties keep the
    lighter mass first so the order is deterministic across runs.
    """
    if metric not in ("intensity", "area"):
        raise ValueError(f"unknown ranking metric: {metric!r}")
    if top_n <= 0:
        raise ValueError(f"top_n must be positive, got {top_n}")

    materialised = [dict(peak) for peak in peaks]
    materialised.sort(key=lambda p: (-_as_float(p.get(metric)), _as_float(p.get("mass"))))

    ranked: list[RankedPeak] = []
    for position, peak in enumerate(materialised[:top_n], start=1):
        mass = _as_float(peak.get("mass"))
        ranked.append(
            RankedPeak(
                rank=position,
                mass=mass,
                apex_mass=_as_float(peak.get("apex_mass"), mass),
                intensity=_as_float(peak.get("intensity")),
                area=_as_float(peak.get("area")),
                fwhm_da=_as_float(peak.get("fwhm_da")),
                resolution=_as_float(peak.get("resolution")),
                snr=_as_float(peak.get("snr")),
                formula=str(peak.get("formula") or ""),
                ion_label=str(peak.get("ion_label") or ""),
                confidence=str(peak.get("confidence") or ""),
                mass_error_ppm=_optional_float(peak.get("mass_error_ppm")),
            )
        )
    return ranked
