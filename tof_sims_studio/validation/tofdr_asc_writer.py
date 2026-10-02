"""Write TOF-DR ``~pb1.asc`` spectrum exports from PHI RAW files.

This is the write-side companion to
:mod:`tof_sims_studio.validation.tofdr_asc_compare`. The writer recomputes TDC
channels from RAW ticks (``floor(tick / Time Per Channel)``) and emits one row
per non-zero channel as ``channel, mass, counts`` — matching the vendor export
format read by :func:`compare_raw_to_tofdr_asc`. It reuses the canonical
channel-binning primitive so that write -> read-back is bit-faithful.

Note: the vendor export is windowed to its acquisition mass range, so studio's
output is a superset of the vendor file (see the vendor-parity tests); column
widths are cosmetic (the reader strips every field).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows
from tof_sims_studio.validation.tofdr_asc_compare import _bin_raw_into_channels


@dataclass(frozen=True)
class TofDrAscExport:
    """Summary of an ASC file written from a RAW."""

    raw_path: str
    asc_path: str
    channel_rows: int
    total_counts: int
    time_per_channel_psec: int
    mass_range_da: tuple[float, float]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def write_tofdr_asc(
    raw_path: str | Path,
    asc_path: str | Path,
    *,
    encoding: str = "utf-8",
    calibration_override: tuple[float, float] | None = None,
) -> TofDrAscExport:
    """Reconstruct the TOF-DR ``~pb1.asc`` spectrum export from a PHI RAW.

    Streams the RAW, bins event ticks into TDC channels, and writes one row
    per non-zero channel as ``channel, mass, counts`` (comma-delimited, CRLF,
    fixed-width, no header). Channel mass is
    ``calibration.time_to_mass(channel * time_per_channel)``, identical to the
    comparison path, so write -> read-back is bit-faithful.

    If ``calibration_override`` is provided as ``(slope, intercept)`` for the
    sqrt-mass model ``sqrt(m) = slope*tick + intercept``, it replaces the
    header calibration. Use this for self-calibrated exports (e.g. when the
    header says ``Calibrated: no``).
    """
    raw_path = Path(raw_path)
    asc_path = Path(asc_path)
    # Reject path aliases before reading RAW content: opening an alias with
    # mode "w" would otherwise destroy the source acquisition after binning.
    same_source = raw_path.resolve() == asc_path.resolve()
    if not same_source:
        try:
            same_source = raw_path.samefile(asc_path)
        except FileNotFoundError:
            same_source = False
    if same_source:
        raise ValueError("RAW input and ASC output must not refer to the same file")

    # Lazy import: phi_raw_reader imports validation (for module gating), so a
    # top-level import here would create a circular dependency. Mirrors the
    # pattern in tofdr_asc_compare.compare_raw_to_tofdr_asc.
    from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

    fields = PhiRawReader().read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    if calibration_override is None and metadata.calibration is None:
        raise ValueError(f"No RAW mass calibration available for {raw_path}")
    time_per_channel = int(float(fields.get("Time Per Channel (pSec)", "1")))
    if time_per_channel <= 0:
        raise ValueError(f"Invalid Time Per Channel (pSec): {time_per_channel}")

    counts, _total_records, _valid_events = _bin_raw_into_channels(
        raw_path,
        time_per_channel=time_per_channel,
        excluded_record_windows=find_phi_frame_trailer_windows(raw_path),
    )

    channels_sorted = sorted(ch for ch, c in counts.items() if c > 0)

    # Use override calibration (sqrt(m) = slope*tick + intercept) if provided;
    # otherwise fall back to the header calibration. The override is fitted on
    # raw TOF ticks; channels are tick // time_per_channel, so we rescale the
    # slope: sqrt(m) = slope_ticks * (ch * tpc) + intercept = (slope_ticks*tpc)*ch + intercept.
    if calibration_override is not None:
        slope, intercept = calibration_override

        def channel_to_mass(channel: int) -> float:
            # The override is fitted on raw TOF ticks. Each ASC channel
            # represents ticks in [channel*tpc, (channel+1)*tpc); use the
            # channel center as the representative tick.
            tick = (channel + 0.5) * time_per_channel
            sqrt_m = slope * tick + intercept
            return max(sqrt_m * sqrt_m, 0.0) if sqrt_m > 0 else 0.0

        masses = [channel_to_mass(ch) for ch in channels_sorted]
    else:
        if metadata.calibration is None:
            raise ValueError(f"No RAW mass calibration available for {raw_path}")
        calibration = metadata.calibration
        masses = [
            float(calibration.time_to_mass(ch * time_per_channel)) for ch in channels_sorted
        ]
    total_counts = int(sum(counts[ch] for ch in channels_sorted))

    asc_path.parent.mkdir(parents=True, exist_ok=True)
    with asc_path.open("w", encoding=encoding, newline="") as handle:
        for ch, mass in zip(channels_sorted, masses):
            handle.write(f"{ch:>10d}, {mass:>12.7f}, {counts[ch]:>10d}\r\n")

    mass_range = (masses[0], masses[-1]) if masses else (0.0, 0.0)
    return TofDrAscExport(
        raw_path=str(raw_path),
        asc_path=str(asc_path),
        channel_rows=len(channels_sorted),
        total_counts=total_counts,
        time_per_channel_psec=time_per_channel,
        mass_range_da=mass_range,
    )
