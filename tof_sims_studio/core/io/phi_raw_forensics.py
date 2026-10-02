"""Forensic inspection helpers for PHI nanoTOF RAW record streams."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import numpy as np

from tof_sims_studio.config import (
    CHUNK_SIZE,
    HEADER_SIZE,
    PIXEL_COORD_MASK,
    PIXEL_WORD_LIMIT,
    PIXEL_Y_SHIFT,
    RECORD_SIZE,
    TIME_STATUS_ION,
    TIME_STATUS_ION_MAX,
    TIME_TICK_MASK,
    TIME_TICK_WRAP,
)

_DEFAULT_MARKERS = (b"Length_(s):",)
_FRAME_TRAILER_BARRIER_PIXEL_WORD = 0x4000_0000
_FRAME_TRAILER_EXCLUDE_AFTER_BARRIER_RECORDS = 2


@dataclass(frozen=True)
class PhiRawStatusStats:
    status: int
    count: int
    valid_pixel_count: int
    invalid_pixel_count: int
    lower_tick_min: int | None
    lower_tick_max: int | None
    pixel_word_min: int | None
    pixel_word_max: int | None
    x_min: int | None
    x_max: int | None
    y_min: int | None
    y_max: int | None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class PhiRawMarkerHit:
    marker: str
    byte_offset: int
    record_index: int | None
    record_aligned: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class PhiRawRecordTrace:
    record_index: int
    byte_offset: int
    time_word: int
    pixel_word: int
    status: int
    lower_tick: int
    overflow_ticks: int
    full_tick_psec: int | None
    channel: int | None
    valid_pixel: bool
    valid_ion: bool
    x: int
    y: int
    ascii8: str

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["time_word_hex"] = f"0x{self.time_word:08X}"
        data["pixel_word_hex"] = f"0x{self.pixel_word:08X}"
        return data


@dataclass(frozen=True)
class PhiRawForensicSummary:
    raw_path: str
    file_size_bytes: int
    header_size_bytes: int
    data_size_bytes: int
    total_records: int
    trailing_bytes: int
    time_per_channel_psec: int | None
    valid_ion_records: int
    invalid_pixel_records: int
    system_or_marker_records: int
    zero_records: int
    status_stats: tuple[PhiRawStatusStats, ...]
    marker_hits: tuple[PhiRawMarkerHit, ...]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["status_stats"] = [entry.to_dict() for entry in self.status_stats]
        data["marker_hits"] = [entry.to_dict() for entry in self.marker_hits]
        return data


@dataclass(frozen=True)
class PhiRawCycleForensic:
    cycle_index: int
    start_record: int
    end_record: int
    record_count: int
    marker_record: int | None
    marker_byte_offset: int | None
    trailer_start_record: int | None
    trailer_end_record: int | None
    trailer_record_count: int
    excluded_valid_like_records: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class PhiRawCycleLayout:
    raw_path: str
    declared_cycles: int
    total_records: int
    marker_count: int
    trailer_window_count: int
    status: str
    strategy: str
    cycles: tuple[PhiRawCycleForensic, ...]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["cycles"] = [cycle.to_dict() for cycle in self.cycles]
        return data


def summarize_phi_raw_records(
    raw_path: str | Path,
    *,
    time_per_channel_psec: int | None = None,
    markers: Iterable[bytes] = _DEFAULT_MARKERS,
) -> PhiRawForensicSummary:
    """Stream a PHI RAW file and summarize every 8-byte record by status bits."""
    raw_path = Path(raw_path)
    if time_per_channel_psec is None:
        time_per_channel_psec = _read_time_per_channel(raw_path)

    file_size = raw_path.stat().st_size
    data_size = max(0, file_size - HEADER_SIZE)
    total_records = data_size // RECORD_SIZE
    trailing_bytes = data_size % RECORD_SIZE

    accumulators: dict[int, _StatusAccumulator] = {}
    valid_ion_records = 0
    invalid_pixel_records = 0
    system_or_marker_records = 0
    zero_records = 0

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
            pairs = np.frombuffer(bytes(carry[:usable]), dtype="<u4").reshape(-1, 2)
            del carry[:usable]

            time_words = pairs[:, 0]
            pixel_words = pairs[:, 1]
            statuses = time_words >> 26
            lower_ticks = time_words & TIME_TICK_MASK
            valid_pixels = pixel_words < PIXEL_WORD_LIMIT
            valid_ions = (
                (statuses >= TIME_STATUS_ION)
                & (statuses <= TIME_STATUS_ION_MAX)
                & valid_pixels
            )
            valid_ion_records += int(np.count_nonzero(valid_ions))
            invalid_pixel_records += int(np.count_nonzero(~valid_pixels))
            system_or_marker_records += int(np.count_nonzero(~_ion_status_mask(statuses)))
            zero_records += int(np.count_nonzero((time_words == 0) & (pixel_words == 0)))

            for status in np.unique(statuses).tolist():
                status_int = int(status)
                mask = statuses == status
                accumulator = accumulators.setdefault(status_int, _StatusAccumulator(status_int))
                accumulator.update(
                    lower_ticks[mask],
                    pixel_words[mask],
                    valid_pixels[mask],
                )

    marker_hits = tuple(_find_marker_hits(raw_path, markers))
    status_stats = tuple(
        accumulators[status].finish()
        for status in sorted(accumulators)
    )
    return PhiRawForensicSummary(
        raw_path=str(raw_path),
        file_size_bytes=int(file_size),
        header_size_bytes=HEADER_SIZE,
        data_size_bytes=int(data_size),
        total_records=int(total_records),
        trailing_bytes=int(trailing_bytes),
        time_per_channel_psec=time_per_channel_psec,
        valid_ion_records=int(valid_ion_records),
        invalid_pixel_records=int(invalid_pixel_records),
        system_or_marker_records=int(system_or_marker_records),
        zero_records=int(zero_records),
        status_stats=status_stats,
        marker_hits=marker_hits,
    )


def inspect_phi_raw_cycle_layout(
    raw_path: str | Path,
    *,
    declared_cycles: int | None = None,
) -> PhiRawCycleLayout:
    """Inspect PHI depth cycle windows from aligned frame markers.

    The layout is intentionally record-oriented. It does not perform mass
    binning; callers can add TIC/spectrum evidence from their own analysis pass.
    """
    raw_path = Path(raw_path)
    total_records = max(0, raw_path.stat().st_size - HEADER_SIZE) // RECORD_SIZE
    if declared_cycles is None:
        declared_cycles = _read_declared_cycles(raw_path)
    declared_cycles = max(1, int(declared_cycles or 1))

    marker_hits = [
        hit
        for hit in _find_marker_hits(raw_path, _DEFAULT_MARKERS)
        if hit.record_aligned and hit.record_index is not None
    ]
    trailer_windows = find_phi_frame_trailer_windows(raw_path)
    trailer_by_marker = {end: (start, end) for start, end in trailer_windows}

    if marker_hits and len(marker_hits) in {declared_cycles, max(0, declared_cycles - 1)}:
        cycles = _marker_cycle_layout(
            raw_path,
            total_records=total_records,
            declared_cycles=declared_cycles,
            marker_hits=marker_hits,
            trailer_by_marker=trailer_by_marker,
        )
        status = "measured" if len(cycles) == declared_cycles else "ambiguous"
        strategy = "phi_length_marker_frame_boundaries_v1"
    else:
        cycles = _estimated_cycle_layout(
            total_records=total_records,
            declared_cycles=declared_cycles,
        )
        status = "estimated"
        strategy = "header_cycles_record_windows_v1"

    return PhiRawCycleLayout(
        raw_path=str(raw_path),
        declared_cycles=int(declared_cycles),
        total_records=int(total_records),
        marker_count=len(marker_hits),
        trailer_window_count=len(trailer_windows),
        status=status,
        strategy=strategy,
        cycles=tuple(cycles),
    )


def _raw_file_cache_key(raw_path: str | Path) -> tuple[str, int, int]:
    path = Path(raw_path).resolve()
    stat = path.stat()
    return str(path), int(stat.st_size), int(stat.st_mtime_ns)


@lru_cache(maxsize=32)
def _cached_frame_marker_records(
    path_text: str,
    _size: int,
    _mtime_ns: int,
) -> tuple[int, ...]:
    return tuple(
        int(hit.record_index)
        for hit in _find_marker_hits(Path(path_text), _DEFAULT_MARKERS)
        if hit.record_aligned and hit.record_index is not None
    )


def find_phi_frame_marker_records(raw_path: str | Path) -> tuple[int, ...]:
    """Return aligned PHI frame-end marker records with file-signature caching."""
    return _cached_frame_marker_records(*_raw_file_cache_key(raw_path))


def find_phi_frame_trailer_windows(raw_path: str | Path) -> tuple[tuple[int, int], ...]:
    """Find record windows that TOF-DR treats as PHI frame trailer/control data.

    In validated nanoTOF depth/sputter RAW files, aligned ``Length_(s):``
    marker strings are preceded by a compact control trailer. The trailer
    begins near a barrier record with ``pixel_word == 0x40000000``. ASC
    comparisons against TOF-DR show that the first record after that barrier
    may still be exported, while records from the second record after the
    barrier through the marker are not spectrum ions.
    """
    windows: list[tuple[int, int]] = []
    marker_records = find_phi_frame_marker_records(raw_path)
    for marker_record in marker_records:
        start = _find_frame_trailer_start(Path(raw_path), marker_record)
        if start is not None and start < marker_record:
            windows.append((int(start), int(marker_record)))
    return tuple(windows)


def find_phi_frame_guard_records(raw_path: str | Path) -> tuple[int, ...]:
    """Find valid-position guard records between frame barriers and markers.

    A guard record is the first record after the ``pixel_word == 0x40000000``
    barrier and before the aligned ``Length_(s):`` marker. TOF-DR total
    spectrum exports include these records when they look like ions; depth
    profile exports assign such records to the next cycle.
    """
    raw_path = Path(raw_path)
    guard_records: list[int] = []
    marker_records = find_phi_frame_marker_records(raw_path)
    for marker_record in marker_records:
        barrier_record = _find_frame_trailer_barrier(raw_path, marker_record)
        if barrier_record is None:
            continue
        guard_record = barrier_record + 1
        if guard_record < marker_record:
            guard_records.append(int(guard_record))
    return tuple(guard_records)


def _marker_cycle_layout(
    raw_path: Path,
    *,
    total_records: int,
    declared_cycles: int,
    marker_hits: list[PhiRawMarkerHit],
    trailer_by_marker: dict[int, tuple[int, int]],
) -> list[PhiRawCycleForensic]:
    cycles: list[PhiRawCycleForensic] = []
    current_start = _find_next_valid_like_record(raw_path, 0, total_records) or 0
    for cycle_index, marker_hit in enumerate(marker_hits):
        marker_record = int(marker_hit.record_index)
        trailer = trailer_by_marker.get(marker_record)
        cycles.append(
            _cycle_forensic(
                raw_path,
                cycle_index=cycle_index,
                start_record=current_start,
                end_record=marker_record,
                marker_record=marker_record,
                marker_byte_offset=int(marker_hit.byte_offset),
                trailer=trailer,
            )
        )
        next_start = _find_next_valid_like_record(raw_path, marker_record, total_records)
        current_start = total_records if next_start is None else next_start

    if len(marker_hits) == declared_cycles - 1 and current_start < total_records:
        cycles.append(
            _cycle_forensic(
                raw_path,
                cycle_index=len(cycles),
                start_record=current_start,
                end_record=total_records,
                marker_record=None,
                marker_byte_offset=None,
                trailer=None,
            )
        )
    return cycles


def _estimated_cycle_layout(
    *,
    total_records: int,
    declared_cycles: int,
) -> list[PhiRawCycleForensic]:
    return [
        PhiRawCycleForensic(
            cycle_index=cycle_index,
            start_record=cycle_index * total_records // declared_cycles,
            end_record=(cycle_index + 1) * total_records // declared_cycles,
            record_count=(
                (cycle_index + 1) * total_records // declared_cycles
                - cycle_index * total_records // declared_cycles
            ),
            marker_record=None,
            marker_byte_offset=None,
            trailer_start_record=None,
            trailer_end_record=None,
            trailer_record_count=0,
            excluded_valid_like_records=0,
        )
        for cycle_index in range(declared_cycles)
    ]


def _cycle_forensic(
    raw_path: Path,
    *,
    cycle_index: int,
    start_record: int,
    end_record: int,
    marker_record: int | None,
    marker_byte_offset: int | None,
    trailer: tuple[int, int] | None,
) -> PhiRawCycleForensic:
    trailer_start = trailer[0] if trailer else None
    trailer_end = trailer[1] if trailer else None
    trailer_record_count = int(trailer_end - trailer_start) if trailer else 0
    return PhiRawCycleForensic(
        cycle_index=int(cycle_index),
        start_record=int(start_record),
        end_record=int(end_record),
        record_count=max(0, int(end_record - start_record)),
        marker_record=None if marker_record is None else int(marker_record),
        marker_byte_offset=None if marker_byte_offset is None else int(marker_byte_offset),
        trailer_start_record=None if trailer_start is None else int(trailer_start),
        trailer_end_record=None if trailer_end is None else int(trailer_end),
        trailer_record_count=trailer_record_count,
        excluded_valid_like_records=_count_valid_like_records(raw_path, trailer)
        if trailer
        else 0,
    )


def trace_phi_raw_channels(
    raw_path: str | Path,
    channels: Iterable[int],
    *,
    time_per_channel_psec: int | None = None,
    max_records_per_channel: int = 100,
) -> dict[int, tuple[PhiRawRecordTrace, ...]]:
    """Return raw record traces for valid ion events that fall in TOF-DR channels."""
    raw_path = Path(raw_path)
    target_channels = {int(channel) for channel in channels}
    traces: dict[int, list[PhiRawRecordTrace]] = {
        channel: [] for channel in sorted(target_channels)
    }
    if not target_channels:
        return {}
    if time_per_channel_psec is None:
        time_per_channel_psec = _read_time_per_channel(raw_path)
    if time_per_channel_psec is None or time_per_channel_psec <= 0:
        raise ValueError("time_per_channel_psec must be positive")

    target_array = np.fromiter(target_channels, dtype=np.int64)
    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = bytearray()
        record_base = 0
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            carry.extend(chunk)
            usable = (len(carry) // RECORD_SIZE) * RECORD_SIZE
            if usable == 0:
                continue
            block = bytes(carry[:usable])
            del carry[:usable]
            pairs = np.frombuffer(block, dtype="<u4").reshape(-1, 2)

            time_words = pairs[:, 0]
            pixel_words = pairs[:, 1]
            statuses = time_words >> 26
            valid = _valid_ion_mask(statuses, pixel_words)
            if np.any(valid):
                lower_ticks = time_words & TIME_TICK_MASK
                full_ticks = lower_ticks.astype(np.uint64)
                full_ticks += (
                    (statuses.astype(np.uint64) - np.uint64(TIME_STATUS_ION))
                    * np.uint64(TIME_TICK_WRAP)
                )
                channels_array = (
                    full_ticks // np.uint64(time_per_channel_psec)
                ).astype(np.int64)
                matching = valid & np.isin(channels_array, target_array)
                for local_index in np.flatnonzero(matching).tolist():
                    channel = int(channels_array[local_index])
                    if len(traces[channel]) >= max_records_per_channel:
                        continue
                    traces[channel].append(
                        _trace_from_words(
                            raw_path,
                            record_base + int(local_index),
                            int(time_words[local_index]),
                            int(pixel_words[local_index]),
                            time_per_channel_psec,
                        )
                    )
            record_base += len(block) // RECORD_SIZE

    return {channel: tuple(entries) for channel, entries in traces.items()}


def read_phi_raw_record_window(
    raw_path: str | Path,
    start_record: int,
    end_record: int,
    *,
    time_per_channel_psec: int | None = None,
) -> tuple[PhiRawRecordTrace, ...]:
    """Read a small record window as decoded traces for neighboring-context review."""
    raw_path = Path(raw_path)
    if start_record < 0:
        raise ValueError("start_record must be non-negative")
    if end_record < start_record:
        raise ValueError("end_record must be greater than or equal to start_record")
    if time_per_channel_psec is None:
        time_per_channel_psec = _read_time_per_channel(raw_path)

    byte_offset = HEADER_SIZE + start_record * RECORD_SIZE
    byte_count = (end_record - start_record) * RECORD_SIZE
    with raw_path.open("rb") as handle:
        handle.seek(byte_offset)
        data = handle.read(byte_count)
    usable = (len(data) // RECORD_SIZE) * RECORD_SIZE
    if usable == 0:
        return ()
    pairs = np.frombuffer(data[:usable], dtype="<u4").reshape(-1, 2)
    return tuple(
        _trace_from_words(
            raw_path,
            start_record + index,
            int(time_word),
            int(pixel_word),
            time_per_channel_psec,
        )
        for index, (time_word, pixel_word) in enumerate(pairs.tolist())
    )


def _read_time_per_channel(raw_path: Path) -> int | None:
    fields = _read_header_fields(raw_path)
    value = fields.get("Time Per Channel (pSec)")
    if value is None:
        return None
    try:
        return int(float(value.split(",", 1)[0].strip()))
    except ValueError:
        return None


def _read_header_fields(raw_path: Path) -> dict[str, str]:
    with raw_path.open("rb") as handle:
        raw = handle.read(HEADER_SIZE)
    text = raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    fields: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
        elif ":" in line and not line.startswith("["):
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    return fields


def _read_declared_cycles(raw_path: Path) -> int:
    fields = _read_header_fields(raw_path)
    for key in ("NoSputCycles", "NoFrames", "Cycles"):
        value = fields.get(key)
        if value is None:
            continue
        try:
            parsed = int(float(value.split(",", 1)[0].strip()))
        except ValueError:
            continue
        if parsed > 0:
            return parsed
    return 1


def _find_frame_trailer_start(raw_path: Path, marker_record: int) -> int | None:
    barrier_record = _find_frame_trailer_barrier(raw_path, marker_record)
    if barrier_record is None:
        return None
    return barrier_record + _FRAME_TRAILER_EXCLUDE_AFTER_BARRIER_RECORDS


def _find_frame_trailer_barrier(raw_path: Path, marker_record: int) -> int | None:
    search_start = max(0, marker_record - 64)
    pairs = _read_record_pairs(raw_path, search_start, marker_record)
    if pairs.size == 0:
        return None
    matches = np.flatnonzero(pairs[:, 1] == _FRAME_TRAILER_BARRIER_PIXEL_WORD)
    if matches.size == 0:
        return None
    return search_start + int(matches[-1])


def _find_next_valid_like_record(
    raw_path: Path,
    start_record: int,
    total_records: int,
) -> int | None:
    search_end = min(total_records, start_record + 16_384)
    pairs = _read_record_pairs(raw_path, start_record, search_end)
    if pairs.size == 0:
        return None
    statuses = pairs[:, 0] >> 26
    valid = _valid_ion_mask(statuses, pairs[:, 1])
    indices = np.flatnonzero(valid)
    if indices.size == 0:
        return None
    return int(start_record + indices[0])


def _read_record_pairs(raw_path: Path, start_record: int, end_record: int) -> np.ndarray:
    if end_record <= start_record:
        return np.empty((0, 2), dtype=np.uint32)
    start_byte = HEADER_SIZE + start_record * RECORD_SIZE
    byte_count = (end_record - start_record) * RECORD_SIZE
    with raw_path.open("rb") as handle:
        handle.seek(start_byte)
        data = handle.read(byte_count)
    usable = (len(data) // RECORD_SIZE) * RECORD_SIZE
    if usable == 0:
        return np.empty((0, 2), dtype=np.uint32)
    return np.frombuffer(data[:usable], dtype="<u4").reshape(-1, 2)


def _ion_status_mask(statuses: np.ndarray) -> np.ndarray:
    return (statuses >= TIME_STATUS_ION) & (statuses <= TIME_STATUS_ION_MAX)


def _valid_ion_mask(statuses: np.ndarray, pixel_words: np.ndarray) -> np.ndarray:
    return _ion_status_mask(statuses) & (pixel_words < PIXEL_WORD_LIMIT)


def _count_valid_like_records(
    raw_path: Path,
    record_window: tuple[int, int],
) -> int:
    pairs = _read_record_pairs(raw_path, record_window[0], record_window[1])
    if pairs.size == 0:
        return 0
    statuses = pairs[:, 0] >> 26
    return int(np.count_nonzero(_valid_ion_mask(statuses, pairs[:, 1])))


def _trace_from_words(
    raw_path: Path,
    record_index: int,
    time_word: int,
    pixel_word: int,
    time_per_channel_psec: int | None,
) -> PhiRawRecordTrace:
    status = time_word >> 26
    lower_tick = time_word & TIME_TICK_MASK
    valid_pixel = pixel_word < PIXEL_WORD_LIMIT
    valid_ion = TIME_STATUS_ION <= status <= TIME_STATUS_ION_MAX and valid_pixel
    overflow_ticks = 0
    full_tick: int | None = None
    channel: int | None = None
    if valid_ion:
        overflow_ticks = (status - TIME_STATUS_ION) * TIME_TICK_WRAP
        full_tick = lower_tick + overflow_ticks
        if time_per_channel_psec and time_per_channel_psec > 0:
            channel = full_tick // time_per_channel_psec

    return PhiRawRecordTrace(
        record_index=int(record_index),
        byte_offset=int(HEADER_SIZE + record_index * RECORD_SIZE),
        time_word=int(time_word),
        pixel_word=int(pixel_word),
        status=int(status),
        lower_tick=int(lower_tick),
        overflow_ticks=int(overflow_ticks),
        full_tick_psec=None if full_tick is None else int(full_tick),
        channel=None if channel is None else int(channel),
        valid_pixel=bool(valid_pixel),
        valid_ion=bool(valid_ion),
        x=int(pixel_word & PIXEL_COORD_MASK),
        y=int((pixel_word >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK),
        ascii8=_ascii8(raw_path, record_index),
    )


def _ascii8(raw_path: Path, record_index: int) -> str:
    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE + record_index * RECORD_SIZE)
        data = handle.read(RECORD_SIZE)
    return "".join(chr(byte) if 32 <= byte < 127 else "." for byte in data)


def _find_marker_hits(raw_path: Path, markers: Iterable[bytes]) -> list[PhiRawMarkerHit]:
    marker_list = tuple(markers)
    if not marker_list:
        return []
    max_marker_len = max(len(marker) for marker in marker_list)
    overlap = b""
    bytes_seen = 0
    hits: list[PhiRawMarkerHit] = []

    with raw_path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            data = overlap + chunk
            base_offset = bytes_seen - len(overlap)
            for marker in marker_list:
                search_from = 0
                while True:
                    pos = data.find(marker, search_from)
                    if pos < 0:
                        break
                    byte_offset = base_offset + pos
                    if byte_offset >= HEADER_SIZE:
                        relative = byte_offset - HEADER_SIZE
                        aligned = relative % RECORD_SIZE == 0
                        hits.append(
                            PhiRawMarkerHit(
                                marker=marker.decode("ascii", errors="replace"),
                                byte_offset=int(byte_offset),
                                record_index=int(relative // RECORD_SIZE) if aligned else None,
                                record_aligned=bool(aligned),
                            )
                        )
                    search_from = pos + 1
            overlap = data[-(max_marker_len - 1):] if max_marker_len > 1 else b""
            bytes_seen += len(chunk)

    return sorted(hits, key=lambda hit: hit.byte_offset)


class _StatusAccumulator:
    def __init__(self, status: int) -> None:
        self.status = status
        self.count = 0
        self.valid_pixel_count = 0
        self.invalid_pixel_count = 0
        self.lower_tick_min: int | None = None
        self.lower_tick_max: int | None = None
        self.pixel_word_min: int | None = None
        self.pixel_word_max: int | None = None
        self.x_min: int | None = None
        self.x_max: int | None = None
        self.y_min: int | None = None
        self.y_max: int | None = None

    def update(
        self,
        lower_ticks: np.ndarray,
        pixel_words: np.ndarray,
        valid_pixels: np.ndarray,
    ) -> None:
        self.count += int(lower_ticks.size)
        self.valid_pixel_count += int(np.count_nonzero(valid_pixels))
        self.invalid_pixel_count += int(np.count_nonzero(~valid_pixels))
        self.lower_tick_min = _min_optional(self.lower_tick_min, lower_ticks)
        self.lower_tick_max = _max_optional(self.lower_tick_max, lower_ticks)
        self.pixel_word_min = _min_optional(self.pixel_word_min, pixel_words)
        self.pixel_word_max = _max_optional(self.pixel_word_max, pixel_words)
        if np.any(valid_pixels):
            valid_pixel_words = pixel_words[valid_pixels]
            xs = valid_pixel_words & PIXEL_COORD_MASK
            ys = (valid_pixel_words >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK
            self.x_min = _min_optional(self.x_min, xs)
            self.x_max = _max_optional(self.x_max, xs)
            self.y_min = _min_optional(self.y_min, ys)
            self.y_max = _max_optional(self.y_max, ys)

    def finish(self) -> PhiRawStatusStats:
        return PhiRawStatusStats(
            status=int(self.status),
            count=int(self.count),
            valid_pixel_count=int(self.valid_pixel_count),
            invalid_pixel_count=int(self.invalid_pixel_count),
            lower_tick_min=self.lower_tick_min,
            lower_tick_max=self.lower_tick_max,
            pixel_word_min=self.pixel_word_min,
            pixel_word_max=self.pixel_word_max,
            x_min=self.x_min,
            x_max=self.x_max,
            y_min=self.y_min,
            y_max=self.y_max,
        )


def _min_optional(current: int | None, values: np.ndarray) -> int | None:
    if values.size == 0:
        return current
    value = int(values.min())
    if current is None:
        return value
    return min(current, value)


def _max_optional(current: int | None, values: np.ndarray) -> int | None:
    if values.size == 0:
        return current
    value = int(values.max())
    if current is None:
        return value
    return max(current, value)
