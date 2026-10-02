"""Compare PHI RAW parsing against TOF-DR nominal-mass ASC spectrum exports.

TOF-DR ``~pb1.asc`` files come in (at least) two variants:

- Per-channel exports (e.g. the 008/009 Sapphire and 20260612 sets): one row
  per TDC channel with a fractional calibrated mass. Those are compared
  channel-by-channel by :mod:`tof_sims_studio.validation.tofdr_asc_compare`.
- Nominal-mass exports (observed in the 2024 SmartSoft-TOF corpus): one row
  per integer m/z whose count integrates every event whose calibrated mass
  rounds to that nominal mass. Channel-exact comparison is meaningless for
  this variant; this module re-aggregates the parsed RAW stream with the
  same rounding rule and compares per-nominal-mass counts.

Isolated and major peaks reproduce within about 1 %; adjacent overlapping
cluster peaks deviate more because TOF-DR redistributes shared counts during
peak fitting, which a hard round-bin boundary cannot reproduce.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows
from tof_sims_studio.validation.tofdr_asc_compare import (
    _bin_raw_into_channels,
    _read_asc_counts,
)


@dataclass(frozen=True)
class NominalAscComparison:
    raw_path: str
    asc_path: str
    asc_rows: int
    asc_total_counts: int
    studio_total_counts_on_rows: int
    total_count_ratio: float
    top_masses_checked: int
    top_mass_max_rel_error: float
    top_mass_mean_rel_error: float
    # (nominal mass, asc counts, studio counts, relative error)
    largest_rel_errors: tuple[tuple[int, int, int, float], ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def looks_like_nominal_asc(
    path: str | Path, *, max_integer_deviation: float = 1e-6
) -> bool:
    """Return True when every ASC mass value is (near-)integer.

    Nominal-mass exports print integer m/z labels (``1.000``, ``2.000``…);
    per-channel exports carry fractional calibrated masses (e.g.
    ``2.0001187``), whose deviation from the nearest integer is far above
    ``max_integer_deviation`` even at low mass.
    """
    _counts, masses = _read_asc_counts(Path(path))
    if not masses:
        return False
    return all(
        abs(mass - round(mass)) <= max_integer_deviation
        for mass in masses.values()
    )


def compare_raw_to_tofdr_nominal_asc(
    raw_path: str | Path,
    asc_path: str | Path,
    *,
    top_n: int = 20,
    worst_n: int = 10,
) -> NominalAscComparison:
    """Compare RAW event parsing with a nominal-mass TOF-DR ASC export.

    Streams the RAW, bins events into TDC channels, converts each channel to
    a calibrated mass with the RAW header calibration, aggregates counts per
    ``round(mass)`` nominal m/z, and compares against the ASC rows.
    """
    raw_path = Path(raw_path)
    asc_path = Path(asc_path)
    asc_counts, asc_masses = _read_asc_counts(asc_path)

    from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

    fields = PhiRawReader().read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    if metadata.calibration is None:
        raise ValueError(f"No RAW mass calibration available for {raw_path}")
    time_per_channel = int(float(fields.get("Time Per Channel (pSec)", "1")))
    if time_per_channel <= 0:
        raise ValueError(f"Invalid Time Per Channel (pSec): {time_per_channel}")

    channel_counts, _records, _valid = _bin_raw_into_channels(
        raw_path,
        time_per_channel=time_per_channel,
        excluded_record_windows=find_phi_frame_trailer_windows(raw_path),
    )
    channels = np.fromiter(channel_counts.keys(), dtype=np.int64)
    counts = np.fromiter(channel_counts.values(), dtype=np.int64)
    masses = np.asarray(
        metadata.calibration.time_to_mass(
            channels.astype(np.float64) * time_per_channel
        ),
        dtype=np.float64,
    )
    nominal = np.rint(masses).astype(np.int64)
    studio_by_nominal: dict[int, int] = {}
    for mass_bin, count in zip(nominal.tolist(), counts.tolist()):
        studio_by_nominal[mass_bin] = studio_by_nominal.get(mass_bin, 0) + count

    asc_total = int(sum(asc_counts.values()))
    studio_total = 0
    per_row: list[tuple[int, int, int]] = []  # (nominal, asc, studio)
    for channel, expected in asc_counts.items():
        nominal_mass = int(round(asc_masses[channel]))
        observed = studio_by_nominal.get(nominal_mass, 0)
        studio_total += observed
        per_row.append((nominal_mass, int(expected), int(observed)))

    top_rows = sorted(per_row, key=lambda row: -row[1])[: max(1, top_n)]
    top_errors = [
        abs(observed - expected) / expected
        for _nominal, expected, observed in top_rows
        if expected > 0
    ]
    worst_rows = sorted(
        (row for row in per_row if row[1] > 0),
        key=lambda row: -abs(row[2] - row[1]) / row[1],
    )[:worst_n]
    return NominalAscComparison(
        raw_path=str(raw_path),
        asc_path=str(asc_path),
        asc_rows=len(asc_counts),
        asc_total_counts=asc_total,
        studio_total_counts_on_rows=int(studio_total),
        total_count_ratio=float(studio_total / asc_total) if asc_total else 0.0,
        top_masses_checked=len(top_errors),
        top_mass_max_rel_error=float(max(top_errors)) if top_errors else 0.0,
        top_mass_mean_rel_error=float(np.mean(top_errors)) if top_errors else 0.0,
        largest_rel_errors=tuple(
            (
                nominal_mass,
                expected,
                observed,
                abs(observed - expected) / expected,
            )
            for nominal_mass, expected, observed in worst_rows
        ),
    )
