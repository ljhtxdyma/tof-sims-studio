"""Compare PHI RAW parsing against TOF-DR ASCII spectrum exports."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from tof_sims_studio.config import CHUNK_SIZE, HEADER_SIZE, RECORD_SIZE
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.event_parser import parse_events_numpy
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows


@dataclass(frozen=True)
class TofDrAscComparison:
    raw_path: str
    asc_path: str
    asc_rows: int
    asc_total_counts: int
    raw_total_records: int
    studio_valid_ion_events: int
    studio_counts_on_asc_channels: int
    count_mismatch_rows: int
    count_abs_delta: int
    mass_error_max_abs_da: float
    mass_error_mean_da: float
    first_count_mismatches: tuple[tuple[int, float, int, int, int], ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @property
    def counts_match_exactly(self) -> bool:
        return self.count_mismatch_rows == 0 and self.count_abs_delta == 0


def compare_raw_to_tofdr_asc(
    raw_path: str | Path,
    asc_path: str | Path,
    *,
    max_mismatches: int = 10,
) -> TofDrAscComparison:
    """Compare RAW event parsing with a TOF-DR ``~pb1.asc`` spectrum export.

    TOF-DR ``~pb1.asc`` rows are interpreted as ``channel, mass, counts``.
    PHI nanoTOF RAW stores event time in picoseconds; TOF-DR channels are
    ``floor(raw_tick_psec / Time Per Channel (pSec))``.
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

    studio_counts, raw_total_records, valid_ion_events = _count_raw_channels_on_reference(
        raw_path,
        reference_channels=set(asc_counts),
        time_per_channel=time_per_channel,
        excluded_record_windows=find_phi_frame_trailer_windows(raw_path),
    )

    mismatches: list[tuple[int, float, int, int, int]] = []
    mass_errors: list[float] = []
    studio_counts_on_asc_channels = 0
    count_abs_delta = 0
    for channel, expected_count in asc_counts.items():
        observed_count = studio_counts.get(channel, 0)
        studio_counts_on_asc_channels += observed_count
        delta = observed_count - expected_count
        if delta != 0:
            count_abs_delta += abs(delta)
            if len(mismatches) < max_mismatches:
                mismatches.append(
                    (
                        int(channel),
                        float(asc_masses[channel]),
                        int(expected_count),
                        int(observed_count),
                        int(delta),
                    )
                )
        studio_mass = float(metadata.calibration.time_to_mass(channel * time_per_channel))
        mass_errors.append(studio_mass - asc_masses[channel])

    mass_error_array = np.asarray(mass_errors, dtype=np.float64)
    return TofDrAscComparison(
        raw_path=str(raw_path),
        asc_path=str(asc_path),
        asc_rows=len(asc_counts),
        asc_total_counts=int(sum(asc_counts.values())),
        raw_total_records=int(raw_total_records),
        studio_valid_ion_events=int(valid_ion_events),
        studio_counts_on_asc_channels=int(studio_counts_on_asc_channels),
        count_mismatch_rows=sum(
            1 for channel, count in asc_counts.items() if studio_counts.get(channel, 0) != count
        ),
        count_abs_delta=int(count_abs_delta),
        mass_error_max_abs_da=float(np.max(np.abs(mass_error_array)))
        if mass_error_array.size
        else 0.0,
        mass_error_mean_da=float(np.mean(mass_error_array)) if mass_error_array.size else 0.0,
        first_count_mismatches=tuple(mismatches),
    )


def _read_asc_counts(path: Path) -> tuple[dict[int, int], dict[int, float]]:
    counts: dict[int, int] = {}
    masses: dict[int, float] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 3 or not parts[0]:
                continue
            channel = int(parts[0])
            masses[channel] = float(parts[1])
            counts[channel] = counts.get(channel, 0) + int(parts[2])
    return counts, masses


def _bin_raw_into_channels(
    raw_path: Path,
    *,
    time_per_channel: int,
    keep_channels: set[int] | None = None,
    excluded_record_windows: tuple[tuple[int, int], ...] | None = None,
) -> tuple[dict[int, int], int, int]:
    """Stream the RAW and bin event ticks into TDC channels.

    Returns ``(channel -> counts, raw_total_records, valid_ion_events)``.

    When ``keep_channels`` is None, every channel with non-zero counts is
    returned (writer use-case). When given, only those channels are tracked
    and the returned dict's keys equal ``keep_channels`` exactly, including
    channels with zero observed counts (comparison use-case).
    """
    if keep_channels is not None and not keep_channels:
        return {channel: 0 for channel in keep_channels}, 0, 0

    reference_array = (
        np.fromiter(keep_channels, dtype=np.int64) if keep_channels is not None else None
    )
    counts: dict[int, int] = (
        {channel: 0 for channel in keep_channels} if keep_channels is not None else {}
    )
    raw_total_records = 0
    valid_ion_events = 0

    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = bytearray()
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            carry.extend(chunk)
            usable = (len(carry) // RECORD_SIZE) * RECORD_SIZE
            if usable == 0:
                continue
            data = bytes(carry[:usable])
            del carry[:usable]
            record_start = raw_total_records
            raw_total_records += len(data) // RECORD_SIZE
            ticks, _, _ = parse_events_numpy(
                data,
                record_start=record_start,
                excluded_record_windows=excluded_record_windows,
            )
            valid_ion_events += int(ticks.size)
            if ticks.size == 0:
                continue

            channels = (ticks.astype(np.uint64) // np.uint64(time_per_channel)).astype(np.int64)
            if reference_array is not None:
                mask = np.isin(channels, reference_array)
                if not np.any(mask):
                    continue
                channels = channels[mask]
            values, channel_counts = np.unique(channels, return_counts=True)
            for value, count in zip(values.tolist(), channel_counts.tolist()):
                counts[int(value)] = counts.get(int(value), 0) + int(count)

    return counts, raw_total_records, valid_ion_events


def _count_raw_channels_on_reference(
    raw_path: Path,
    *,
    reference_channels: set[int],
    time_per_channel: int,
    excluded_record_windows: tuple[tuple[int, int], ...] | None = None,
) -> tuple[dict[int, int], int, int]:
    """Backward-compatible wrapper over :func:`_bin_raw_into_channels`.

    Returns ``(channel -> counts, raw_total_records, valid_ion_events)`` where
    the counts dict is keyed exactly by ``reference_channels`` (zeros included).
    """
    return _bin_raw_into_channels(
        raw_path,
        time_per_channel=time_per_channel,
        keep_channels=reference_channels,
        excluded_record_windows=excluded_record_windows,
    )
