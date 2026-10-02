"""Isotope evidence helpers for TOF-SIMS peak annotation.

The primary isotope table is the PHI TOF-DR TraceMetalsElements SQLite
database when it is available in the local TOF-DR install. A compact fallback
keeps annotation usable in packaged or test environments where that proprietary
database is not present.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import sqlite3

from tof_sims_studio.core.annotation.tofdr_paths import (
    TofDrAssetLocation,
    locate_tofdr_asset,
)

_MAX_ISOTOPE_STATES = 96
_DELTA_BIN_DA = 0.0005


@dataclass(frozen=True)
class IsotopeRecord:
    element: str
    mass: float
    abundance: float


@dataclass(frozen=True)
class IsotopeMarker:
    delta_mass: float
    relative_intensity: float
    label: str


_FALLBACK_ISOTOPES: dict[str, tuple[tuple[float, float], ...]] = {
    "H": ((1.00782503223, 0.99985), (2.01410177812, 0.00015)),
    "C": ((12.0, 0.9893), (13.00335483507, 0.0107)),
    "N": ((14.00307400443, 0.99636), (15.00010889888, 0.00364)),
    "O": ((15.99491461957, 0.99757), (16.99913175650, 0.00038), (17.99915961286, 0.00205)),
    "Si": ((27.97692653465, 0.92223), (28.97649466490, 0.04685), (29.97377013600, 0.03092)),
    "S": ((31.9720711744, 0.9499), (32.9714589098, 0.0075), (33.967867004, 0.0425)),
    "Cl": ((34.968852682, 0.7576), (36.965902602, 0.2424)),
    "Ga": ((68.9255735, 0.60108), (70.92470258, 0.39892)),
    "Br": ((78.9183376, 0.5069), (80.9162897, 0.4931)),
    "Pb": (
        (203.973044, 0.014),
        (205.974465, 0.241),
        (206.975897, 0.221),
        (207.976652, 0.524),
    ),
}


@lru_cache(maxsize=1)
def load_isotope_table() -> dict[str, tuple[IsotopeRecord, ...]]:
    """Load isotope records grouped by element symbol."""
    location = _trace_metals_location()
    records = _read_sqlite_isotopes(location.path if location is not None else None)
    if not records:
        records = _fallback_isotope_records()
    return records


def isotope_markers(
    composition: Mapping[str, int],
    *,
    max_delta_da: float = 2.2,
    min_relative_intensity: float = 0.01,
) -> tuple[IsotopeMarker, ...]:
    """Return predicted isotope markers relative to the monoisotopic peak."""
    key = tuple(sorted((element, int(count)) for element, count in composition.items() if count > 0))
    return _cached_isotope_markers(key, float(max_delta_da), float(min_relative_intensity))


def isotope_table_source() -> str:
    """Return a concise description of the isotope table currently in use."""
    location = _trace_metals_location()
    if location is not None and location.source == "packaged":
        return "packaged_tofdr_trace_metals_sqlite"
    if location is not None:
        return "local_tofdr_trace_metals_sqlite"
    return "built_in_common_isotopes"


def _trace_metals_location() -> TofDrAssetLocation | None:
    return locate_tofdr_asset(
        "TraceMetals",
        "TraceMetalsElements.sqlite",
        packaged_parts=("TraceMetalsElements.sqlite",),
    )


def _read_sqlite_isotopes(path: Path | None) -> dict[str, tuple[IsotopeRecord, ...]]:
    if path is None or not path.exists():
        return {}
    try:
        with sqlite3.connect(str(path)) as connection:
            rows = connection.execute(
                """
                SELECT Elements.Symbol, Isotopes.Mass, Isotopes.Abundance
                FROM Isotopes
                JOIN Elements ON Elements.AtomicNumber = Isotopes.ElementID
                ORDER BY Elements.Symbol, Isotopes.Mass
                """
            ).fetchall()
    except sqlite3.Error:
        return {}

    grouped: dict[str, list[IsotopeRecord]] = {}
    for symbol, mass, abundance in rows:
        try:
            record = IsotopeRecord(str(symbol), float(mass), float(abundance))
        except (TypeError, ValueError):
            continue
        if record.abundance <= 0:
            continue
        grouped.setdefault(record.element, []).append(record)
    return {
        element: tuple(sorted(records, key=lambda record: record.mass))
        for element, records in grouped.items()
    }


def _fallback_isotope_records() -> dict[str, tuple[IsotopeRecord, ...]]:
    return {
        element: tuple(IsotopeRecord(element, mass, abundance) for mass, abundance in records)
        for element, records in _FALLBACK_ISOTOPES.items()
    }


@lru_cache(maxsize=4096)
def _cached_isotope_markers(
    composition_key: tuple[tuple[str, int], ...],
    max_delta_da: float,
    min_relative_intensity: float,
) -> tuple[IsotopeMarker, ...]:
    table = load_isotope_table()
    distribution: dict[float, float] = {0.0: 1.0}
    labels: dict[float, str] = {0.0: "M"}

    for element, count in composition_key:
        records = table.get(element)
        if not records:
            continue
        element_distribution = _element_distribution(element, records, count, max_delta_da)
        distribution, labels = _convolve_distributions(
            distribution,
            labels,
            element_distribution,
            max_delta_da=max_delta_da,
        )

    base_probability = distribution.get(0.0)
    if base_probability is None or base_probability <= 0:
        return ()

    markers: list[IsotopeMarker] = []
    for delta, probability in distribution.items():
        if abs(delta) < _DELTA_BIN_DA:
            continue
        relative = probability / base_probability
        if relative < min_relative_intensity:
            continue
        markers.append(
            IsotopeMarker(
                delta_mass=delta,
                relative_intensity=relative,
                label=labels.get(delta, f"M{delta:+.3f}"),
            )
        )
    markers.sort(key=lambda marker: (-marker.relative_intensity, marker.delta_mass))
    return tuple(markers[:8])


def _element_distribution(
    element: str,
    records: tuple[IsotopeRecord, ...],
    count: int,
    max_delta_da: float,
) -> dict[float, float]:
    base = max(records, key=lambda record: record.abundance)
    isotope_states = [
        (
            _round_delta(record.mass - base.mass),
            float(record.abundance),
            f"{element}@{record.mass:.4f}",
        )
        for record in records
        if abs(record.mass - base.mass) <= max_delta_da + _DELTA_BIN_DA
    ]
    if count <= 0 or not isotope_states:
        return {0.0: 1.0}

    distribution: dict[float, float] = {0.0: 1.0}
    for _ in range(count):
        next_distribution: dict[float, float] = {}
        for current_delta, current_probability in distribution.items():
            for isotope_delta, isotope_probability, _label in isotope_states:
                next_delta = _round_delta(current_delta + isotope_delta)
                if abs(next_delta) > max_delta_da + _DELTA_BIN_DA:
                    continue
                next_distribution[next_delta] = (
                    next_distribution.get(next_delta, 0.0)
                    + current_probability * isotope_probability
                )
        distribution = _prune_distribution(next_distribution, keep_zero=True)
    return distribution


def _convolve_distributions(
    total: dict[float, float],
    labels: dict[float, str],
    element_distribution: dict[float, float],
    *,
    max_delta_da: float,
) -> tuple[dict[float, float], dict[float, str]]:
    combined: dict[float, float] = {}
    combined_labels: dict[float, str] = {}
    for total_delta, total_probability in total.items():
        for element_delta, element_probability in element_distribution.items():
            next_delta = _round_delta(total_delta + element_delta)
            if abs(next_delta) > max_delta_da + _DELTA_BIN_DA:
                continue
            probability = total_probability * element_probability
            combined[next_delta] = combined.get(next_delta, 0.0) + probability
            if next_delta != 0.0 and next_delta not in combined_labels:
                combined_labels[next_delta] = f"M{next_delta:+.3f}"
    pruned = _prune_distribution(combined, keep_zero=True)
    return pruned, {delta: labels.get(delta, combined_labels.get(delta, f"M{delta:+.3f}")) for delta in pruned}


def _prune_distribution(
    distribution: dict[float, float],
    *,
    keep_zero: bool,
) -> dict[float, float]:
    if len(distribution) <= _MAX_ISOTOPE_STATES:
        return distribution
    items = sorted(distribution.items(), key=lambda item: item[1], reverse=True)
    kept = dict(items[:_MAX_ISOTOPE_STATES])
    if keep_zero and 0.0 in distribution:
        kept[0.0] = distribution[0.0]
    return dict(sorted(kept.items()))


def _round_delta(delta: float) -> float:
    return round(round(float(delta) / _DELTA_BIN_DA) * _DELTA_BIN_DA, 4)
