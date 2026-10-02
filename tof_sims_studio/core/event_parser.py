"""Parse PHI RAW event streams into structured ion events."""
from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from tof_sims_studio.config import (
    PIXEL_COORD_MASK,
    PIXEL_WORD_LIMIT,
    PIXEL_Y_SHIFT,
    RECORD_SIZE,
    TIME_STATUS_ION,
    TIME_STATUS_ION_MAX,
    TIME_TICK_MASK,
    TIME_TICK_WRAP,
)


@dataclass
class IonEvent:
    """A single ion detection event."""
    time_tick: int
    x: int
    y: int


def parse_events_chunk(data: bytes) -> list[IonEvent]:
    """Parse a chunk of RAW event records into IonEvent objects.

    Uses numpy for acceleration when available, falls back to pure Python.
    """
    n_records = len(data) // RECORD_SIZE
    if n_records == 0:
        return []

    events: list[IonEvent] = []

    if np is not None and n_records > 10:
        pairs = np.frombuffer(data, dtype="<u4", count=n_records * 2).reshape(-1, 2)
        time_words = pairs[:, 0]
        pixel_words = pairs[:, 1]
        statuses = time_words >> 26

        valid = (
            (statuses >= TIME_STATUS_ION)
            & (statuses <= TIME_STATUS_ION_MAX)
            & (pixel_words < PIXEL_WORD_LIMIT)
        )

        valid_indices = np.where(valid)[0]
        valid_tw = time_words[valid_indices]
        valid_pw = pixel_words[valid_indices]
        valid_statuses = statuses[valid_indices]

        ticks = (valid_tw & TIME_TICK_MASK).astype(np.int64)
        ticks += (valid_statuses.astype(np.int64) - TIME_STATUS_ION) * TIME_TICK_WRAP
        xs = (valid_pw & PIXEL_COORD_MASK).astype(np.int64)
        ys = ((valid_pw >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK).astype(np.int64)

        for i in range(len(ticks)):
            events.append(IonEvent(time_tick=int(ticks[i]), x=int(xs[i]), y=int(ys[i])))
    else:
        for i in range(n_records):
            off = i * RECORD_SIZE
            tw = struct.unpack_from("<I", data, off)[0]
            pw = struct.unpack_from("<I", data, off + 4)[0]
            status = tw >> 26

            if status < TIME_STATUS_ION or status > TIME_STATUS_ION_MAX:
                continue
            if pw >= PIXEL_WORD_LIMIT:
                continue

            events.append(IonEvent(
                time_tick=(tw & TIME_TICK_MASK) + (status - TIME_STATUS_ION) * TIME_TICK_WRAP,
                x=pw & PIXEL_COORD_MASK,
                y=(pw >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK,
            ))

    return events


def parse_events_numpy(
    data: bytes,
    *,
    record_start: int = 0,
    excluded_record_windows: tuple[tuple[int, int], ...] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Parse events and return numpy arrays (ticks, xs, ys) for valid ion events.

    More efficient than parse_events_chunk when the caller works with arrays.
    Coordinates are uint16 so pixels above 255 do not wrap. The bit-field
    decoder retains coordinates outside the declared image; imaging callers
    must validate bounds before indexing rather than folding or clipping them.
    ``excluded_record_windows`` can remove contextual PHI control/trailer
    records that look like ions in isolation but are not exported by TOF-DR.
    """
    n_records = len(data) // RECORD_SIZE
    if n_records == 0:
        return (np.array([], dtype=np.uint32),
                np.array([], dtype=np.uint16),
                np.array([], dtype=np.uint16))

    pairs = np.frombuffer(data, dtype="<u4", count=n_records * 2).reshape(-1, 2)
    time_words = pairs[:, 0]
    pixel_words = pairs[:, 1]
    statuses = time_words >> 26

    valid = (
        (statuses >= TIME_STATUS_ION)
        & (statuses <= TIME_STATUS_ION_MAX)
        & (pixel_words < PIXEL_WORD_LIMIT)
    )
    if excluded_record_windows:
        valid &= ~_record_window_mask(n_records, record_start, excluded_record_windows)

    # Single-pass mask application: extract filtered arrays once.
    valid_tw = time_words[valid]
    valid_pw = pixel_words[valid]
    valid_statuses = statuses[valid]

    ticks = (valid_tw & TIME_TICK_MASK).astype(np.uint32)
    ticks += (valid_statuses.astype(np.uint32) - TIME_STATUS_ION) * np.uint32(TIME_TICK_WRAP)
    xs = (valid_pw & PIXEL_COORD_MASK).astype(np.uint16)
    ys = ((valid_pw >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK).astype(np.uint16)

    return ticks, xs, ys


def decode_record_words(
    time_words: np.ndarray,
    pixel_words: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Decode raw record word arrays into per-record fields (unfiltered).

    Returns ``(status, tick, x, y, pix_ok, is_ion)`` where:
    - ``status``: top 6 bits of the time word (int64).
    - ``tick``: low 26 bits = raw TOF tick, **without** the status-33 overflow
      wrap applied (callers that need real ticks for high mass add
      ``TIME_TICK_WRAP`` themselves; this keeps the decode pure).
    - ``x`` / ``y``: 11-bit lateral coordinate fields (int64), not image bounds.
    - ``pix_ok``: ``pixel_words < PIXEL_WORD_LIMIT`` (bool).
    - ``is_ion``: status in [TIME_STATUS_ION, TIME_STATUS_ION_MAX] AND pix_ok.

    This is the single source of truth for the PHI RAW bit layout. Use it
    instead of inlining raw bit shifts and coordinate masks. Callers that
    need the overflow-unwrapped tick can compute
    ``tick + (status - TIME_STATUS_ION) * TIME_TICK_WRAP`` on the ion subset.
    """
    status = (time_words >> 26).astype(np.int64)
    tick = (time_words & TIME_TICK_MASK).astype(np.int64)
    x = (pixel_words & PIXEL_COORD_MASK).astype(np.int64)
    y = ((pixel_words >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK).astype(np.int64)
    pix_ok = pixel_words < PIXEL_WORD_LIMIT
    is_ion = (
        (status >= TIME_STATUS_ION)
        & (status <= TIME_STATUS_ION_MAX)
        & pix_ok
    )
    return status, tick, x, y, pix_ok, is_ion


def _record_window_mask(
    n_records: int,
    record_start: int,
    excluded_record_windows: tuple[tuple[int, int], ...],
) -> np.ndarray:
    mask = np.zeros(n_records, dtype=bool)
    record_end = record_start + n_records
    for start, end in excluded_record_windows:
        if end <= record_start or start >= record_end:
            continue
        local_start = max(0, int(start) - record_start)
        local_end = min(n_records, int(end) - record_start)
        if local_end > local_start:
            mask[local_start:local_end] = True
    return mask
