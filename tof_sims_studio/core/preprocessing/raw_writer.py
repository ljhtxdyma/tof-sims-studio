"""Write modified RAW files that remain format-compatible with TOF-DR software."""
from __future__ import annotations

import struct
from pathlib import Path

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
)
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows

MASKED_RECORD = b"\x00" * 8


def write_cropped_raw(
    input_path: str | Path,
    output_path: str | Path,
    *,
    mask: np.ndarray,
) -> None:
    """Write a cropped RAW file, replacing events outside mask with zeros.

    The output file is identical to the input except that events whose
    pixel coordinates fall outside the mask are replaced with 8 zero bytes.
    This preserves the file structure and header, ensuring compatibility
    with the original TOF-DR software.

    Args:
        input_path: Original RAW file
        output_path: Output RAW file path
        mask: Boolean mask of shape (H, W). True = keep, False = zero out.
    """
    input_path = Path(input_path)
    output_path = Path(output_path)
    if _paths_refer_to_same_file(input_path, output_path):
        raise ValueError("Input and output must not refer to the same file")

    excluded_record_windows = find_phi_frame_trailer_windows(input_path)

    with input_path.open("rb") as fin, output_path.open("wb") as fout:
        header = fin.read(HEADER_SIZE)
        fout.write(header)

        carry = b""
        record_base = 0
        while True:
            chunk = fin.read(CHUNK_SIZE)
            if not chunk:
                break

            data = carry + chunk
            usable = (len(data) // RECORD_SIZE) * RECORD_SIZE
            carry = data[usable:]
            data = data[:usable]

            if not data:
                continue

            buf = bytearray(data)
            n_records = len(data) // RECORD_SIZE

            if n_records > 10:
                pairs = np.frombuffer(buf, dtype="<u4").reshape(-1, 2)
                time_words = pairs[:, 0]
                pixel_words = pairs[:, 1]

                valid = (
                    ((time_words >> 26) >= TIME_STATUS_ION)
                    & ((time_words >> 26) <= TIME_STATUS_ION_MAX)
                    & (pixel_words < PIXEL_WORD_LIMIT)
                )
                if excluded_record_windows:
                    valid &= ~_excluded_record_mask(
                        n_records,
                        record_base,
                        excluded_record_windows,
                    )

                xs = pixel_words & PIXEL_COORD_MASK
                ys = (pixel_words >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK

                in_bounds = (xs < mask.shape[1]) & (ys < mask.shape[0])
                outside = valid & ~in_bounds
                # Among in-bounds valid events, check which are outside mask
                ib = valid & in_bounds
                if ib.any():
                    outside = outside | (ib & ~mask[
                        np.clip(ys, 0, mask.shape[0] - 1).astype(np.intp),
                        np.clip(xs, 0, mask.shape[1] - 1).astype(np.intp),
                    ])

                outside_idx = np.where(outside)[0]
                if outside_idx.size > 0:
                    flat = np.frombuffer(buf, dtype="<u4").reshape(-1, 2)
                    flat[outside_idx] = 0
                    buf = bytearray(flat.tobytes())
            else:
                for i in range(n_records):
                    off = i * RECORD_SIZE
                    tw = struct.unpack_from("<I", buf, off)[0]
                    pw = struct.unpack_from("<I", buf, off + 4)[0]
                    status = tw >> 26

                    if status < TIME_STATUS_ION or status > TIME_STATUS_ION_MAX:
                        continue
                    if pw >= PIXEL_WORD_LIMIT:
                        continue
                    if _record_in_excluded_window(record_base + i, excluded_record_windows):
                        continue

                    x = pw & PIXEL_COORD_MASK
                    y = (pw >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK
                    if y >= mask.shape[0] or x >= mask.shape[1]:
                        buf[off:off + RECORD_SIZE] = MASKED_RECORD
                        continue
                    if not mask[y, x]:
                        buf[off:off + RECORD_SIZE] = MASKED_RECORD

            fout.write(buf)
            record_base += n_records

        if carry:
            fout.write(carry)


def _paths_refer_to_same_file(input_path: Path, output_path: Path) -> bool:
    """Return whether two paths resolve to the same underlying file.

    ``resolve`` catches textual and symlink aliases, including when the output
    path does not yet exist. ``samefile`` additionally compares filesystem file
    identities, which catches hard links.
    """
    try:
        if input_path.resolve(strict=False) == output_path.resolve(strict=False):
            return True
    except OSError:
        # Fall through to the filesystem identity check. The normal open path
        # below remains responsible for reporting unrelated resolution errors.
        pass

    try:
        return input_path.samefile(output_path)
    except (FileNotFoundError, OSError):
        return False


def _excluded_record_mask(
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


def _record_in_excluded_window(
    record_index: int,
    excluded_record_windows: tuple[tuple[int, int], ...],
) -> bool:
    return any(start <= record_index < end for start, end in excluded_record_windows)
