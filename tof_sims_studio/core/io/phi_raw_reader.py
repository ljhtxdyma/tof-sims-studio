"""PHI RAW format reader for nanoTOF instruments."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np

from tof_sims_studio.config import (
    CHUNK_SIZE,
    HEADER_SIZE,
    RECORD_SIZE,
    TIME_STATUS_ION,
    TIME_STATUS_ION_MAX,
)
from tof_sims_studio.core.cycle_splitter import split_by_cycles
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.event_parser import parse_events_numpy
from tof_sims_studio.core.io.base_reader import BaseReader
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows
from tof_sims_studio.core.io.registry import register_reader
from tof_sims_studio.core.spectrum_builder import SpectrumBuilder
from tof_sims_studio.validation.module_gate import require_modules_approved_for_new_pipeline

ProgressCallback = Callable[[float], None]
_MAX_FULL_DEPTH_CUBE_BYTES = 512 * 1024 * 1024
_MAX_FULL_SPECTRUM_CUBE_BYTES = 512 * 1024 * 1024


@register_reader
class PhiRawReader(BaseReader):
    """Reads PHI nanoTOF .raw files."""

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() == ".raw"

    @staticmethod
    def file_extensions() -> list[str]:
        return [".raw"]

    def read_header(self, path: Path) -> dict[str, str]:
        """Parse the 20000-byte ASCII header into key-value pairs."""
        path = Path(path)
        with path.open("rb") as fh:
            raw = fh.read(HEADER_SIZE)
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

    def read(
        self,
        path: Path,
        *,
        n_mass_bins: int = 1000,
        progress_cb: ProgressCallback | None = None,
    ) -> SpectrumDataset:
        """Read a PHI RAW file into a SpectrumDataset."""
        require_modules_approved_for_new_pipeline(("event_parser", "spectrum_builder"))
        path = Path(path)
        fields = self.read_header(path)
        metadata = DatasetMetadata.from_phi_raw(fields)
        metadata.source_path = str(path)

        calibration = metadata.calibration
        if calibration is None:
            raise ValueError(f"No mass calibration found in header: {path}")

        builder = SpectrumBuilder(
            calibration=calibration,
            image_shape=metadata.image_shape,
            mass_range_amu=metadata.mass_range_amu,
            n_mass_bins=n_mass_bins,
        )

        if metadata.is_depth_profile and metadata.n_cycles > 1:
            mass_axis, spectra_cube = self._read_depth_profile(
                path, metadata, builder, progress_cb=progress_cb
            )
        else:
            h, w = builder.image_shape
            estimated_cube_bytes = h * w * builder.n_mass_bins * np.dtype(np.uint32).itemsize
            if estimated_cube_bytes > _MAX_FULL_SPECTRUM_CUBE_BYTES:
                raise ValueError(
                    "Full spectrum cube would exceed the in-memory reader limit; "
                    "use the streaming total-spectrum pipeline instead."
                )
            mass_axis, spectra_cube = self._read_single_cycle(
                path, builder, progress_cb=progress_cb
            )

        return SpectrumDataset(
            metadata=metadata,
            mass_axis=mass_axis,
            spectra_cube=spectra_cube,
        )

    def _read_single_cycle(
        self,
        path: Path,
        builder: SpectrumBuilder,
        progress_cb: ProgressCallback | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Stream events directly into a bounded single-cycle spectra cube."""
        file_size = path.stat().st_size
        excluded_record_windows = find_phi_frame_trailer_windows(path)
        h, w = builder.image_shape
        cube = np.zeros((1, h, w, builder.n_mass_bins), dtype=np.uint32)
        flat_cube = cube.reshape(-1)

        with path.open("rb") as fh:
            fh.seek(HEADER_SIZE)
            carry = bytearray()
            bytes_processed = HEADER_SIZE
            while True:
                chunk = fh.read(CHUNK_SIZE)
                if not chunk:
                    break
                carry.extend(chunk)
                usable = (len(carry) // RECORD_SIZE) * RECORD_SIZE
                data = carry[:usable]
                del carry[:usable]
                if not data:
                    continue
                record_start = (bytes_processed - HEADER_SIZE) // RECORD_SIZE
                ticks, xs, ys = parse_events_numpy(
                    data,
                    record_start=record_start,
                    excluded_record_windows=excluded_record_windows,
                )
                bin_indices, xs_f, ys_f = builder.bin_events(ticks, xs, ys)
                if bin_indices.size:
                    flat_indices = (
                        ys_f * (w * builder.n_mass_bins)
                        + xs_f * builder.n_mass_bins
                        + bin_indices
                    )
                    # ``np.add.at`` avoids the large int64 ``bincount`` scratch
                    # allocation (2x the final uint32 cube) for every read.
                    np.add.at(flat_cube, flat_indices, 1)

                bytes_processed += len(data)
                if progress_cb:
                    progress_cb(bytes_processed / file_size)

        return builder.mass_axis, cube

    def _read_depth_profile(
        self,
        path: Path,
        metadata: DatasetMetadata,
        builder: SpectrumBuilder,
        progress_cb: ProgressCallback | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Read a depth profile only when cycle marker evidence is unambiguous."""
        file_size = path.stat().st_size
        data_size = max(0, file_size - HEADER_SIZE)
        n_cycles = max(1, metadata.n_cycles)
        h, w = builder.image_shape
        estimated_cube_bytes = (
            n_cycles * h * w * builder.n_mass_bins * np.dtype(np.uint32).itemsize
        )
        if estimated_cube_bytes > _MAX_FULL_DEPTH_CUBE_BYTES:
            raise ValueError(
                "Full depth profile cube would exceed the in-memory reader limit; "
                "use the streaming depth profile analysis pipeline instead."
            )

        system_event_count = _count_system_events(path)
        if system_event_count not in {max(0, n_cycles - 1), n_cycles}:
            raise ValueError(
                "Depth profile cycle markers are ambiguous for full cube reading; "
                "use the streaming depth profile analysis pipeline instead."
            )

        with path.open("rb") as fh:
            fh.seek(HEADER_SIZE)
            data = fh.read((data_size // RECORD_SIZE) * RECORD_SIZE)

        cycle_chunks = [chunk for chunk in split_by_cycles(data, n_cycles) if chunk]
        if len(cycle_chunks) != n_cycles:
            raise ValueError(
                "Depth profile cycle marker count does not match declared cycles; "
                "use the streaming depth profile analysis pipeline instead."
            )

        excluded_record_windows = find_phi_frame_trailer_windows(path)
        cycle_events = []
        record_start = 0
        for chunk in cycle_chunks:
            cycle_events.append(
                parse_events_numpy(
                    chunk,
                    record_start=record_start,
                    excluded_record_windows=excluded_record_windows,
                )
            )
            record_start += len(chunk) // RECORD_SIZE + 1
        if progress_cb:
            progress_cb(1.0)

        return builder.build_multi_cycle(cycle_events)


def _count_system_events(path: Path) -> int:
    count = 0
    with path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = b""
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            data = carry + chunk
            usable = (len(data) // RECORD_SIZE) * RECORD_SIZE
            block = data[:usable]
            carry = data[usable:]
            if not block:
                continue
            time_words = np.frombuffer(block, dtype="<u4").reshape(-1, 2)[:, 0]
            statuses = time_words >> 26
            count += int(
                np.count_nonzero(
                    (statuses < TIME_STATUS_ION) | (statuses > TIME_STATUS_ION_MAX)
                )
            )
    return count
