"""Split RAW event streams into per-cycle chunks for depth profile data."""
from __future__ import annotations

import struct

import numpy as np

from tof_sims_studio.config import RECORD_SIZE, TIME_STATUS_ION, TIME_STATUS_ION_MAX


def split_by_cycles(data: bytes, n_cycles: int) -> list[bytes]:
    """Split a RAW data chunk into per-cycle sub-chunks.

    Cycle boundaries are detected by scanning for system events
    (time_word >> 26 outside the ion status range). Each system event marks the end of
    the current cycle.

    If n_cycles == 1 or no markers are found, returns [data] (single cycle).

    Returns:
        List of raw byte chunks, one per cycle.
    """
    if n_cycles <= 1:
        return [data]

    n_records = len(data) // RECORD_SIZE
    if n_records == 0:
        return [data]

    # Fast path: use numpy for large chunks
    if n_records > 1000:
        return _split_numpy(data, n_records)

    return _split_python(data, n_records)


def _split_python(data: bytes, n_records: int) -> list[bytes]:
    """Pure Python cycle splitting for small data."""
    boundaries = []
    for i in range(n_records):
        off = i * RECORD_SIZE
        tw = struct.unpack_from("<I", data, off)[0]
        status = tw >> 26
        if status < TIME_STATUS_ION or status > TIME_STATUS_ION_MAX:
            boundaries.append(i * RECORD_SIZE)

    if not boundaries:
        return [data]

    cycles: list[bytes] = []
    prev = 0
    for boundary in boundaries:
        cycles.append(data[prev:boundary])
        prev = boundary + RECORD_SIZE

    if prev < len(data):
        cycles.append(data[prev:])

    return cycles


def _split_numpy(data: bytes, n_records: int) -> list[bytes]:
    """Numpy-accelerated cycle splitting for large data."""
    time_words = np.frombuffer(data, dtype="<u4")[::2][:n_records]

    # Non-ion events mark cycle boundaries
    statuses = time_words >> 26
    boundary_indices = np.where((statuses < TIME_STATUS_ION) | (statuses > TIME_STATUS_ION_MAX))[0]

    if boundary_indices.size == 0:
        return [data]

    cycles: list[bytes] = []
    prev = 0
    for idx in boundary_indices:
        byte_off = int(idx) * RECORD_SIZE
        cycles.append(data[prev:byte_off])
        prev = byte_off + RECORD_SIZE

    if prev < len(data):
        cycles.append(data[prev:])

    return cycles
