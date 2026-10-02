"""Streaming depth profile summaries for PHI RAW files."""
from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from tof_sims_studio.config import (
    CHUNK_SIZE,
    HEADER_SIZE,
    RECORD_SIZE,
)
from tof_sims_studio.core.analysis.peak_search import find_peaks_in_spectrum
from tof_sims_studio.core.cancellation import CancelCheck, cancellable_progress, raise_if_cancelled
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.event_parser import decode_record_words, parse_events_numpy
from tof_sims_studio.core.io.phi_raw_forensics import (
    find_phi_frame_guard_records,
    find_phi_frame_marker_records,
    find_phi_frame_trailer_windows,
    inspect_phi_raw_cycle_layout,
)
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.spectrum_builder import SpectrumBuilder
from tof_sims_studio.pipeline.figures import write_image_figure, write_line_figure

ProgressCallback = Callable[[float], None]
_PHI_FRAME_END_MARKER = b"Length_(s):"
_MARKER_SEARCH_CONTEXT_RECORDS = 16_384
_PHI_MARKER_POSTLUDE_FALSE_RECORD_OFFSET = 5
_PHI_MARKER_POSTLUDE_FALSE_PIXEL_WORD = 0x0007_F8FF


@dataclass(frozen=True)
class DepthProfileSummary:
    """Compact outputs from a streaming depth profile pass."""

    mass_axis: np.ndarray
    tic_by_cycle: np.ndarray
    spectra_by_cycle: np.ndarray
    top_peaks: list[dict[str, float | int]]
    representative_cycle_images: dict[int, np.ndarray] = field(default_factory=dict)
    segmentation: dict[str, object] = field(default_factory=dict)
    cycle_forensics: list[dict[str, object]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sputter_interval_s: float = 0.0
    """Sputter time per cycle in seconds (from header ``SputterInterval``). 0 if unknown."""
    mass_range_amu: tuple[float, float] | None = None
    """Acquisition range of the linear header-axis histogram; no automatic fit applied."""


def summarize_depth_profile(
    raw_path: str | Path,
    *,
    n_mass_bins: int = 500,
    top_n_peaks: int = 10,
    representative_cycles: Sequence[int] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> DepthProfileSummary:
    """Build depth-profile TIC/peak summaries without materializing a 4D cube.

    PHI depth RAW files can be hundreds of MB and a full
    ``cycles x height x width x mass_bins`` cube can easily exceed RAM. This
    pass streams cycle windows, aggregates per-cycle spectra, and keeps only a
    few representative TIC images for reporting.
    """
    raw_path = Path(raw_path)
    fields = PhiRawReader().read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    metadata.source_path = str(raw_path)
    if not metadata.is_depth_profile:
        raise ValueError("summarize_depth_profile requires a depth profile RAW file")
    if metadata.calibration is None:
        raise ValueError(f"No mass calibration found in header: {raw_path}")
    if n_mass_bins <= 0:
        raise ValueError("n_mass_bins must be positive")
    if top_n_peaks <= 0:
        raise ValueError("top_n_peaks must be positive")

    builder = SpectrumBuilder(
        calibration=metadata.calibration,
        image_shape=metadata.image_shape,
        mass_range_amu=metadata.mass_range_amu,
        n_mass_bins=n_mass_bins,
    )
    display_channel_bounds = _tofdr_display_channel_bounds(fields, metadata)
    cycle_windows, segmentation, warnings = _build_cycle_record_windows(raw_path, metadata)
    excluded_record_windows = find_phi_frame_trailer_windows(raw_path)
    marker_residue_records = _find_frame_marker_residue_records(raw_path)
    promoted_guard_records = _build_promoted_guard_records(
        find_phi_frame_guard_records(raw_path),
        len(cycle_windows),
    )
    cycle_excluded_record_windows = excluded_record_windows + tuple(
        (record, record + 1)
        for records in promoted_guard_records.values()
        for record in records
    ) + tuple(
        (record, record + 1)
        for record in marker_residue_records
    )
    cycle_layout = inspect_phi_raw_cycle_layout(raw_path, declared_cycles=metadata.n_cycles)
    selected_cycles = set(_select_representative_cycles(len(cycle_windows), representative_cycles))

    spectra_by_cycle = np.zeros((len(cycle_windows), n_mass_bins), dtype=np.uint64)
    tic_by_cycle = np.zeros(len(cycle_windows), dtype=np.uint64)
    representative_images: dict[int, np.ndarray] = {}

    for cycle_index, (start_record, end_record) in enumerate(cycle_windows):
        ticks, xs, ys = _read_record_window(
            raw_path,
            start_record,
            end_record,
            excluded_record_windows=cycle_excluded_record_windows,
        )
        if cycle_index in promoted_guard_records:
            guard_ticks: list[np.ndarray] = [ticks]
            guard_xs: list[np.ndarray] = [xs]
            guard_ys: list[np.ndarray] = [ys]
            for guard_record in promoted_guard_records[cycle_index]:
                gticks, gxs, gys = _read_record_window(
                    raw_path,
                    guard_record,
                    guard_record + 1,
                    excluded_record_windows=excluded_record_windows,
                )
                guard_ticks.append(gticks)
                guard_xs.append(gxs)
                guard_ys.append(gys)
            ticks = np.concatenate(guard_ticks)
            xs = np.concatenate(guard_xs)
            ys = np.concatenate(guard_ys)
        ticks, xs, ys = _filter_tofdr_display_channels(
            ticks,
            xs,
            ys,
            display_channel_bounds,
        )
        bin_indices, xs_f, ys_f = builder.bin_events(ticks, xs, ys)
        if bin_indices.size:
            spectrum = np.bincount(bin_indices, minlength=n_mass_bins).astype(np.uint64)
            spectra_by_cycle[cycle_index] = spectrum
            tic_by_cycle[cycle_index] = np.uint64(spectrum.sum())
            if cycle_index in selected_cycles:
                h, w = builder.image_shape
                image_idx = ys_f * w + xs_f
                image_counts = np.bincount(image_idx, minlength=h * w)
                representative_images[cycle_index] = image_counts.reshape(h, w).astype(
                    np.uint32
                )
        elif cycle_index in selected_cycles:
            representative_images[cycle_index] = np.zeros(builder.image_shape, dtype=np.uint32)

        if progress_cb:
            progress_cb((cycle_index + 1) / len(cycle_windows))

    total_spectrum = spectra_by_cycle.sum(axis=0)
    cycle_forensics = _merge_cycle_forensics(
        cycle_layout.to_dict().get("cycles", []),
        cycle_windows,
        tic_by_cycle,
    )
    top_peaks = sorted(
        find_peaks_in_spectrum(
            builder.mass_axis,
            total_spectrum,
            min_height=float(total_spectrum.max() * 0.005) if total_spectrum.size else 0.0,
            min_distance=10,
        ),
        key=lambda entry: entry["intensity"],
        reverse=True,
    )[:top_n_peaks]

    return DepthProfileSummary(
        mass_axis=builder.mass_axis,
        tic_by_cycle=tic_by_cycle,
        spectra_by_cycle=spectra_by_cycle,
        top_peaks=top_peaks,
        representative_cycle_images=representative_images,
        segmentation=segmentation,
        cycle_forensics=cycle_forensics,
        warnings=warnings,
        sputter_interval_s=float(fields.get("SputterInterval", "0") or 0),
        mass_range_amu=tuple(metadata.mass_range_amu),
    )


@dataclass(frozen=True)
class DepthIonVolume:
    """Ion-image volume plus the cycle map and its segmentation evidence."""

    mass: float
    tolerance: float
    volume: np.ndarray
    cycle_indices: np.ndarray
    tic_by_cycle: np.ndarray
    segmentation: dict[str, object] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    mass_bounds: tuple[float, float] | None = None


def build_depth_ion_volume(
    raw_path: str | Path,
    mass: float,
    tolerance: float = 0.25,
    *,
    mass_bounds: tuple[float, float] | None = None,
    n_mass_bins: int = 500,
    max_cycles: int = 120,
    progress_cb: ProgressCallback | None = None,
) -> DepthIonVolume:
    """Stream a depth profile and build a per-cycle ion-image volume for one m/z.

    Reuses the same cycle-windowing / exclusion logic as summarize_depth_profile,
    but only reads (a downsampled set of) cycles and accumulates the spatial image
    of events that fall in the target mass window. The result drives both per-cycle
    mapping (napari's dimension slider) and the 3D ion-volume view. Explicit
    ``mass_bounds`` are inclusive source-axis event bounds, independent of the
    histogram grid; omitted bounds retain the legacy overlapping-bin behavior.
    """
    if mass_bounds is not None:
        lo_mass, hi_mass = map(float, mass_bounds)
        if not np.isfinite([lo_mass, hi_mass]).all() or lo_mass >= hi_mass:
            raise ValueError("mass_bounds must be finite increasing bounds")
        mass_bounds = (lo_mass, hi_mass)
    raw_path = Path(raw_path)
    fields = PhiRawReader().read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    metadata.source_path = str(raw_path)
    if not metadata.is_depth_profile:
        raise ValueError("build_depth_ion_volume requires a depth profile RAW file")
    if metadata.calibration is None:
        raise ValueError(f"No mass calibration found in header: {raw_path}")

    builder = SpectrumBuilder(
        calibration=metadata.calibration,
        image_shape=metadata.image_shape,
        mass_range_amu=metadata.mass_range_amu,
        n_mass_bins=n_mass_bins,
    )
    display_channel_bounds = _tofdr_display_channel_bounds(fields, metadata)
    cycle_windows, segmentation, warnings = _build_cycle_record_windows(raw_path, metadata)
    excluded_record_windows = find_phi_frame_trailer_windows(raw_path)
    marker_residue_records = _find_frame_marker_residue_records(raw_path)
    promoted_guard_records = _build_promoted_guard_records(
        find_phi_frame_guard_records(raw_path), len(cycle_windows)
    )
    cycle_excluded_record_windows = (
        excluded_record_windows
        + tuple(
            (record, record + 1)
            for records in promoted_guard_records.values()
            for record in records
        )
        + tuple((record, record + 1) for record in marker_residue_records)
    )

    mass_axis = builder.mass_axis
    # Select every bin whose [edge_lo, edge_hi] overlaps the requested window.
    # A center-only mask silently returns zero volume whenever no bin center
    # happens to fall inside a narrow window (a 400-bin linear grid over
    # 0-1850 amu has ~4.6 Da bins, so a ±0.25 Da window misses most of them).
    if mass_axis.size >= 2:
        half_step = float(np.median(np.abs(np.diff(mass_axis)))) / 2.0
    else:
        half_step = 0.0
    overlaps = (mass_axis + half_step >= mass - tolerance) & (
        mass_axis - half_step <= mass + tolerance
    )
    target_bins = np.where(overlaps)[0]
    h, w = builder.image_shape
    n_cycles = len(cycle_windows)
    if n_cycles > max_cycles:
        selected = sorted(set(np.linspace(0, n_cycles - 1, max_cycles).astype(int).tolist()))
    else:
        selected = list(range(n_cycles))
    selected_pos = {cycle: pos for pos, cycle in enumerate(selected)}

    volume = np.zeros((len(selected), h, w), dtype=np.uint32)
    tic = np.zeros(len(selected), dtype=np.uint64)

    for cycle_index, (start_record, end_record) in enumerate(cycle_windows):
        if cycle_index not in selected_pos:
            continue
        ticks, xs, ys = _read_record_window(
            raw_path,
            start_record,
            end_record,
            excluded_record_windows=cycle_excluded_record_windows,
        )
        if cycle_index in promoted_guard_records:
            parts_t, parts_x, parts_y = [ticks], [xs], [ys]
            for guard_record in promoted_guard_records[cycle_index]:
                gt, gx, gy = _read_record_window(
                    raw_path, guard_record, guard_record + 1,
                    excluded_record_windows=excluded_record_windows,
                )
                parts_t.append(gt)
                parts_x.append(gx)
                parts_y.append(gy)
            ticks = np.concatenate(parts_t)
            xs = np.concatenate(parts_x)
            ys = np.concatenate(parts_y)
        ticks, xs, ys = _filter_tofdr_display_channels(ticks, xs, ys, display_channel_bounds)
        if mass_bounds is not None:
            masses = np.asarray(metadata.calibration.time_to_mass(ticks), dtype=np.float64)
            keep = (
                (masses >= lo_mass) & (masses <= hi_mass) & (masses > 0)
                & (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            )
            selected_x = xs[keep].astype(np.int64, copy=False)
            selected_y = ys[keep].astype(np.int64, copy=False)
        else:
            bin_indices, xs_f, ys_f = builder.bin_events(ticks, xs, ys)
            keep = np.isin(bin_indices, target_bins)
            selected_x, selected_y = xs_f[keep], ys_f[keep]
        if selected_x.size:
            image_idx = selected_y * w + selected_x
            counts = np.bincount(image_idx, minlength=h * w).reshape(h, w).astype(np.uint32)
            pos = selected_pos[cycle_index]
            volume[pos] = counts
            tic[pos] = np.uint64(counts.sum())
        if progress_cb:
            progress_cb((cycle_index + 1) / n_cycles)

    return DepthIonVolume(
        mass=float(mass),
        tolerance=float(tolerance),
        volume=volume,
        cycle_indices=np.asarray(selected, dtype=np.int64),
        tic_by_cycle=tic,
        segmentation=segmentation,
        warnings=warnings,
        mass_bounds=mass_bounds,
    )


def write_depth_profile_artifacts(
    package_root: str | Path,
    summary: DepthProfileSummary,
) -> dict[str, object]:
    """Write depth summary tables/figures and return report artifact metadata."""
    package_root = Path(package_root)
    depth_dir = package_root / "figures/depth"
    tables_dir = package_root / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)

    tic_csv = tables_dir / "depth_tic_by_cycle.csv"
    _write_tic_csv(tic_csv, summary.tic_by_cycle)
    cycle_forensics_csv = tables_dir / "depth_cycle_forensics.csv"
    _write_cycle_forensics_csv(cycle_forensics_csv, summary.cycle_forensics)
    cycle_forensics_json = tables_dir / "depth_cycle_forensics.json"
    _write_cycle_forensics_json(cycle_forensics_json, summary.cycle_forensics)
    tic_png = depth_dir / "tic_by_cycle.png"
    write_line_figure(
        np.arange(summary.tic_by_cycle.size),
        summary.tic_by_cycle,
        tic_png,
        title="Depth Profile TIC by Cycle",
        xlabel="Cycle",
        ylabel="Total ion count",
        yscale="log",
    )

    peaks_csv = tables_dir / "depth_peaks.csv"
    _write_depth_peaks_csv(peaks_csv, summary.top_peaks)
    curves_csv = tables_dir / "depth_peak_curves.csv"
    _write_depth_peak_curves_csv(curves_csv, summary.top_peaks, summary.spectra_by_cycle)

    peak_curve_artifacts: list[dict[str, object]] = []
    cycles = np.arange(summary.spectra_by_cycle.shape[0])
    for peak_number, peak in enumerate(summary.top_peaks, start=1):
        peak_index = int(peak["index"])
        mass = float(peak["mass"])
        curve = summary.spectra_by_cycle[:, peak_index]
        window = None
        if summary.mass_range_amu is not None:
            lo, hi = summary.mass_range_amu
            width = (hi - lo) / summary.mass_axis.size
            window = [lo + peak_index * width, lo + (peak_index + 1) * width]
        title = f"Header-axis histogram bin center {mass:.4f} amu"
        if window is not None:
            closing = "]" if peak_index == summary.mass_axis.size - 1 else ")"
            title += f"\nBin [{window[0]:.6g}, {window[1]:.6g}{closing} amu"
        relative = f"figures/depth/peak_{peak_number:02d}_depth_curve.png"
        write_line_figure(
            cycles,
            curve,
            package_root / relative,
            title=title,
            xlabel="Cycle",
            ylabel="Counts per bin per cycle",
            yscale="log",
        )
        peak_curve_artifacts.append(
            {
                "mass": mass,
                "index": peak_index,
                "intensity": float(peak["intensity"]),
                "path": relative,
                "mass_window": window,
                "upper_bound_inclusive": peak_index == summary.mass_axis.size - 1,
                "mass_axis_source": "raw_header_linear_histogram",
                "integration_method": "single_histogram_bin",
            }
        )

    representative_image_artifacts: list[dict[str, object]] = []
    for cycle_index, image in sorted(summary.representative_cycle_images.items()):
        relative = f"figures/depth/cycle_{cycle_index:03d}_tic.png"
        write_image_figure(
            image,
            package_root / relative,
            title=f"Depth Profile TIC Cycle {cycle_index}",
            colorbar_label="Counts per pixel",
        )
        representative_image_artifacts.append(
            {
                "cycle": int(cycle_index),
                "path": relative,
                "total_ion_count": int(summary.tic_by_cycle[cycle_index]),
            }
        )

    return {
        "depth_tic": "figures/depth/tic_by_cycle.png",
        "depth_tic_csv": "tables/depth_tic_by_cycle.csv",
        "depth_cycle_forensics_csv": "tables/depth_cycle_forensics.csv",
        "depth_cycle_forensics_json": "tables/depth_cycle_forensics.json",
        "depth_peaks_csv": "tables/depth_peaks.csv",
        "depth_peak_curves_csv": "tables/depth_peak_curves.csv",
        "depth_peak_curves": peak_curve_artifacts,
        "depth_representative_images": representative_image_artifacts,
        "depth_segmentation": summary.segmentation,
    }


def _build_cycle_record_windows(
    raw_path: Path, metadata: DatasetMetadata
) -> tuple[list[tuple[int, int]], dict[str, object], list[str]]:
    file_size = raw_path.stat().st_size
    data_size = max(0, file_size - HEADER_SIZE)
    total_records = data_size // RECORD_SIZE
    n_cycles = max(1, int(metadata.n_cycles))
    system_event_count = _count_system_events(raw_path)
    warnings: list[str] = []

    marker_records = _find_frame_end_marker_records(raw_path)
    marker_windows = _build_marker_record_windows(
        raw_path,
        total_records=total_records,
        n_cycles=n_cycles,
        marker_records=marker_records,
    )
    if marker_windows is not None:
        windows = marker_windows
        segmentation = {
            "status": "measured",
            "strategy": "phi_length_marker_frame_boundaries_v1",
            "declared_cycles": n_cycles,
            "cycle_windows": len(windows),
            "total_records": int(total_records),
            "system_event_count": int(system_event_count),
            "frame_end_marker_count": len(marker_records),
            "first_frame_end_marker_record": int(marker_records[0]),
            "last_frame_end_marker_record": int(marker_records[-1]),
            "basis": (
                "PHI frame-end Length_(s) markers in the RAW data stream; each accepted "
                "marker is bracketed by a valid frame-end ion event and the next frame start."
            ),
        }
        return windows, segmentation, warnings

    windows = [
        (cycle_index * total_records // n_cycles, (cycle_index + 1) * total_records // n_cycles)
        for cycle_index in range(n_cycles)
    ]
    if not marker_records:
        fallback_reason = "no PHI frame-end markers were found"
        fallback_reason_code = "frame_end_markers_missing"
    elif len(marker_records) not in {n_cycles, max(0, n_cycles - 1)}:
        fallback_reason = (
            f"{len(marker_records)} PHI frame-end markers do not match "
            f"{n_cycles} declared cycles"
        )
        fallback_reason_code = "frame_end_marker_count_mismatch"
    else:
        fallback_reason = "PHI frame-end markers could not be validated as cycle boundaries"
        fallback_reason_code = "frame_end_marker_validation_failed"
    warnings.append(
        "Depth cycle boundaries are estimated, not measured because "
        f"{fallback_reason}; RAW records were divided uniformly using the "
        "header-declared cycle count. Per-cycle curves and volumes may not reflect "
        "the true acquisition boundaries."
    )
    if system_event_count not in {0, max(0, n_cycles - 1), n_cycles}:
        warnings.append(
            f"System event marker count ({system_event_count}) did not map one-to-one "
            f"to the {n_cycles} declared cycles."
        )

    segmentation = {
        "status": "estimated",
        "strategy": "header_cycles_record_windows_v1",
        "declared_cycles": n_cycles,
        "cycle_windows": len(windows),
        "total_records": int(total_records),
        "system_event_count": int(system_event_count),
        "frame_end_marker_count": len(marker_records),
        "fallback_reason": fallback_reason_code,
        "basis": (
            "Header Cycles field with uniformly divided, record-aligned windows; system "
            "events were counted and retained as QC evidence pending TOF-DR reference "
            "export comparison."
        ),
    }
    return windows, segmentation, warnings


def _tofdr_display_channel_bounds(
    fields: dict[str, str],
    metadata: DatasetMetadata,
) -> tuple[int, int, int] | None:
    if metadata.calibration is None:
        return None
    raw_value = fields.get("Time Per Channel (pSec)")
    if raw_value is None:
        return None
    try:
        time_per_channel = int(float(str(raw_value).split(",", 1)[0].strip()))
    except ValueError:
        return None
    if time_per_channel <= 0:
        return None

    low_mass, high_mass = metadata.mass_range_amu
    low_tick = float(metadata.calibration.mass_to_time_ticks(low_mass))
    high_tick = float(metadata.calibration.mass_to_time_ticks(high_mass))
    low_channel = int(np.floor(low_tick / time_per_channel)) + 1
    high_channel = int(np.floor(high_tick / time_per_channel)) - 1
    if high_channel < low_channel:
        return None
    return low_channel, high_channel, time_per_channel


def _filter_tofdr_display_channels(
    ticks: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    display_channel_bounds: tuple[int, int, int] | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if display_channel_bounds is None or ticks.size == 0:
        return ticks, xs, ys
    low_channel, high_channel, time_per_channel = display_channel_bounds
    # int64 floor division keeps the hot path on one pass; the previous
    # uint64 round-trip only affected negative ticks, which the low-channel
    # bound rejects either way.
    channels = ticks // np.int64(time_per_channel)
    valid = (channels >= low_channel) & (channels <= high_channel)
    return ticks[valid], xs[valid], ys[valid]


def _find_frame_end_marker_records(raw_path: Path) -> list[int]:
    return list(find_phi_frame_marker_records(raw_path))


def _find_frame_marker_residue_records(raw_path: Path) -> tuple[int, ...]:
    residue_records: list[int] = []
    total_records = max(0, raw_path.stat().st_size - HEADER_SIZE) // RECORD_SIZE
    for marker_record in _find_frame_end_marker_records(raw_path):
        residue_record = marker_record + _PHI_MARKER_POSTLUDE_FALSE_RECORD_OFFSET
        if residue_record >= total_records:
            continue
        pairs = _read_record_pairs(raw_path, residue_record, residue_record + 1)
        if pairs.size == 0:
            continue
        pixel_word = int(pairs[0, 1])
        if pixel_word != _PHI_MARKER_POSTLUDE_FALSE_PIXEL_WORD:
            continue
        if bool(_valid_ion_mask(pairs)[0]):
            residue_records.append(int(residue_record))
    return tuple(residue_records)


def _build_marker_record_windows(
    raw_path: Path,
    *,
    total_records: int,
    n_cycles: int,
    marker_records: Sequence[int],
) -> list[tuple[int, int]] | None:
    if not marker_records or len(marker_records) not in {n_cycles, max(0, n_cycles - 1)}:
        return None

    first_valid = _find_next_valid_ion_record(raw_path, 0, total_records)
    if first_valid is None:
        return None

    windows: list[tuple[int, int]] = []
    current_start = first_valid
    for marker_record in marker_records:
        last_valid = _find_last_valid_ion_record(raw_path, marker_record)
        if last_valid is None:
            return None
        end_record = last_valid + 1
        if end_record <= current_start:
            return None
        windows.append((int(current_start), int(end_record)))

        next_valid = _find_next_valid_ion_record(raw_path, marker_record, total_records)
        current_start = total_records if next_valid is None else next_valid

    if len(marker_records) == n_cycles - 1 and current_start < total_records:
        windows.append((int(current_start), int(total_records)))

    if len(windows) != n_cycles:
        return None
    return windows


def _find_last_valid_ion_record(raw_path: Path, marker_record: int) -> int | None:
    start = max(0, marker_record - _MARKER_SEARCH_CONTEXT_RECORDS)
    pairs = _read_record_pairs(raw_path, start, marker_record)
    if pairs.size == 0:
        return None
    valid = _valid_ion_mask(pairs)
    indices = np.flatnonzero(valid)
    if indices.size == 0:
        return None
    return int(start + indices[-1])


def _find_next_valid_ion_record(
    raw_path: Path,
    start_record: int,
    total_records: int,
) -> int | None:
    end_record = min(total_records, start_record + _MARKER_SEARCH_CONTEXT_RECORDS)
    pairs = _read_record_pairs(raw_path, start_record, end_record)
    if pairs.size == 0:
        return None
    valid = _valid_ion_mask(pairs)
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


def _valid_ion_mask(pairs: np.ndarray) -> np.ndarray:
    time_words = pairs[:, 0]
    pixel_words = pairs[:, 1]
    _status, _tick, _x, _y, _pix_ok, is_ion = decode_record_words(time_words, pixel_words)
    return is_ion


def _count_system_events(raw_path: Path) -> int:
    count = 0
    with raw_path.open("rb") as handle:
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
            words = np.frombuffer(block, dtype="<u4").reshape(-1, 2)
            statuses, _tick, _x, _y, _pix_ok, is_ion = decode_record_words(
                words[:, 0], words[:, 1]
            )
            count += int(np.count_nonzero(~is_ion))
    return count


def _read_record_window(
    raw_path: Path,
    start_record: int,
    end_record: int,
    *,
    excluded_record_windows: tuple[tuple[int, int], ...] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    start_byte = HEADER_SIZE + start_record * RECORD_SIZE
    byte_count = max(0, (end_record - start_record) * RECORD_SIZE)
    if byte_count == 0:
        return (
            np.array([], dtype=np.uint32),
            np.array([], dtype=np.uint16),
            np.array([], dtype=np.uint16),
        )

    ticks_parts: list[np.ndarray] = []
    xs_parts: list[np.ndarray] = []
    ys_parts: list[np.ndarray] = []
    remaining = byte_count
    with raw_path.open("rb") as handle:
        handle.seek(start_byte)
        while remaining > 0:
            chunk = handle.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            usable = (len(chunk) // RECORD_SIZE) * RECORD_SIZE
            if usable == 0:
                continue
            chunk_start_record = start_record + (byte_count - remaining - len(chunk)) // RECORD_SIZE
            ticks, xs, ys = parse_events_numpy(
                chunk[:usable],
                record_start=chunk_start_record,
                excluded_record_windows=excluded_record_windows,
            )
            ticks_parts.append(ticks)
            xs_parts.append(xs)
            ys_parts.append(ys)

    return (
        np.concatenate(ticks_parts) if ticks_parts else np.array([], dtype=np.uint32),
        np.concatenate(xs_parts) if xs_parts else np.array([], dtype=np.uint16),
        np.concatenate(ys_parts) if ys_parts else np.array([], dtype=np.uint16),
    )


def _select_representative_cycles(
    n_cycles: int, explicit: Sequence[int] | None = None
) -> list[int]:
    if n_cycles <= 0:
        return []
    if explicit is not None:
        return sorted({int(cycle) for cycle in explicit if 0 <= int(cycle) < n_cycles})
    return sorted({0, n_cycles // 2, n_cycles - 1})


def _build_promoted_guard_records(
    guard_records: tuple[int, ...],
    cycle_count: int,
) -> dict[int, list[int]]:
    promoted: dict[int, list[int]] = {}
    for source_cycle, record in enumerate(guard_records):
        target_cycle = source_cycle + 1
        if target_cycle >= cycle_count:
            continue
        promoted.setdefault(target_cycle, []).append(int(record))
    return promoted


def _merge_cycle_forensics(
    layout_cycles: object,
    cycle_windows: list[tuple[int, int]],
    tic_by_cycle: np.ndarray,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    layout_rows = layout_cycles if isinstance(layout_cycles, list) else []
    for cycle_index, (start_record, end_record) in enumerate(cycle_windows):
        row: dict[str, object] = {
            "cycle": int(cycle_index),
            "analysis_start_record": int(start_record),
            "analysis_end_record": int(end_record),
            "analysis_record_count": int(end_record - start_record),
            "total_ion_count": int(tic_by_cycle[cycle_index]),
        }
        if cycle_index < len(layout_rows) and isinstance(layout_rows[cycle_index], dict):
            for key, value in layout_rows[cycle_index].items():
                row[f"layout_{key}"] = value
        rows.append(row)
    return rows


def _write_tic_csv(path: Path, tic_by_cycle: np.ndarray) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["cycle", "total_ion_count"])
        for cycle_index, value in enumerate(tic_by_cycle):
            writer.writerow([cycle_index, int(value)])


def _write_cycle_forensics_csv(path: Path, cycle_forensics: list[dict[str, object]]) -> None:
    if not cycle_forensics:
        path.write_text("", encoding="utf-8")
        return
    fieldnames: list[str] = []
    for row in cycle_forensics:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(cycle_forensics)


def _write_cycle_forensics_json(path: Path, cycle_forensics: list[dict[str, object]]) -> None:
    path.write_text(
        json.dumps(cycle_forensics, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _write_depth_peaks_csv(path: Path, peaks: list[dict[str, float | int]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["mass", "intensity", "index"])
        for peak in peaks:
            writer.writerow([float(peak["mass"]), float(peak["intensity"]), int(peak["index"])])


def _write_depth_peak_curves_csv(
    path: Path,
    peaks: list[dict[str, float | int]],
    spectra_by_cycle: np.ndarray,
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        headers = ["cycle"] + [f"mass_{float(peak['mass']):.6f}" for peak in peaks]
        writer.writerow(headers)
        for cycle_index in range(spectra_by_cycle.shape[0]):
            row = [cycle_index]
            for peak in peaks:
                row.append(int(spectra_by_cycle[cycle_index, int(peak["index"])]))
            writer.writerow(row)


@dataclass(frozen=True)
class DepthWindowCurves:
    """Event-level per-cycle counts for a batch of mass windows (one pass).

    The interactive summary grid (500 linear bins) is far too coarse for
    narrow integration windows at low mass -- on a 0-1850 amu range each bin
    spans ~3.7 amu, so a +/-0.25 Da window swallows neighbouring species and
    the curve shape is wrong. This pass integrates raw events per cycle with
    the exact window boundaries, matching the vendor depth-export semantics.
    """

    labels: tuple[str, ...]
    counts_by_cycle: dict[str, np.ndarray]
    tic_by_cycle: np.ndarray
    sputter_interval_s: float
    segmentation: dict[str, object] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    # Optional full-cycle projections share the very same event masks as curves.
    images_by_label: dict[str, np.ndarray] = field(default_factory=dict)
    tic_image: np.ndarray | None = None
    invalid_spatial_by_label: dict[str, int] = field(default_factory=dict)
    invalid_spatial_tic: int = 0


def _validated_depth_windows(
    windows: Sequence[tuple[str, float, float]],
    *, allow_empty: bool = False,
) -> list[tuple[str, float, float]]:
    result = [(str(label), float(lo), float(hi)) for label, lo, hi in windows]
    if not result and not allow_empty:
        raise ValueError("at least one window is required")
    if len({label for label, _, _ in result}) != len(result):
        raise ValueError("window labels must be unique")
    for label, lo, hi in result:
        if not np.isfinite([lo, hi]).all():
            raise ValueError(f"window {label!r} needs finite bounds")
        if not hi > lo:
            raise ValueError(f"window {label!r} has hi <= lo")
    return result


def summarize_calibrated_depth_windows(
    raw_path: str | Path,
    windows: Sequence[tuple[str, float, float]],
    *,
    calibration: Mapping | None = None,
    progress_cb: ProgressCallback | None = None,
    should_cancel: CancelCheck | None = None,
    accumulate_images: bool = False,
    include_tic_image: bool = False,
    allow_surface_images: bool = False,
) -> tuple[DepthWindowCurves, dict]:
    """Integrate displayed windows on the original RAW axis in one streaming pass.

    Calibration is a snapshot of the complete RAW-to-display transform. Exact
    inclusive boundary arithmetic is shared with the volume pipeline. Returned
    counts contain no logarithmic plotting offset, resampling, or normalization.
    The accompanying evidence records both axes so callers can audit the result.
    """
    from tof_sims_studio.pipeline.manual_calibration import fit_from_calibration, source_window

    raise_if_cancelled(should_cancel)
    display_windows = _validated_depth_windows(windows, allow_empty=include_tic_image)
    if calibration is not None and (
        not isinstance(calibration, Mapping)
        or calibration.get("status") not in {"applied", "not_applied"}
    ):
        raise ValueError("depth calibration must declare applied or not_applied status")
    calibration_snapshot = (
        deepcopy(dict(calibration)) if calibration is not None else {"status": "not_applied"}
    )
    fit = fit_from_calibration(calibration_snapshot)
    source_windows = [
        (label, *source_window(lo=lo, hi=hi, fit=fit))
        for label, lo, hi in display_windows
    ]
    result = summarize_depth_windows(
        raw_path, source_windows,
        progress_cb=cancellable_progress(should_cancel, forward=progress_cb),
        accumulate_images=accumulate_images,
        include_tic_image=include_tic_image,
        allow_surface_images=allow_surface_images,
    )
    raise_if_cancelled(should_cancel)
    evidence = {
        "integration": {
            "method": "inclusive_raw_event_mass_bounds",
            "display_windows": {label: [lo, hi] for label, lo, hi in display_windows},
            "source_windows": {label: [lo, hi] for label, lo, hi in source_windows},
            "calibration": calibration_snapshot,
        },
        "cycle_indices": list(range(len(result.tic_by_cycle))),
        "tic_by_cycle": result.tic_by_cycle.tolist(),
        "sputter_interval_s": result.sputter_interval_s,
        "segmentation": deepcopy(result.segmentation),
        "warnings": list(result.warnings),
    }
    return result, evidence


def summarize_depth_windows(
    raw_path: str | Path,
    windows: Sequence[tuple[str, float, float]],
    *,
    progress_cb: ProgressCallback | None = None,
    accumulate_images: bool = False,
    include_tic_image: bool = False,
    allow_surface_images: bool = False,
) -> DepthWindowCurves:
    """Stream the depth RAW once and integrate every window per cycle.

    ``windows`` is a sequence of ``(label, lo_mass, hi_mass)`` tuples. All
    curves come from a single event-level pass, so adding more windows costs
    no extra I/O.
    """
    windows = _validated_depth_windows(windows, allow_empty=include_tic_image)
    raw_path = Path(raw_path)
    fields = PhiRawReader().read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    metadata.source_path = str(raw_path)
    if not metadata.is_depth_profile and not (
        allow_surface_images and (accumulate_images or include_tic_image)
    ):
        raise ValueError("summarize_depth_windows requires a depth profile RAW file")
    if metadata.calibration is None:
        raise ValueError(f"No mass calibration found in header: {raw_path}")
    calibration = metadata.calibration
    low_mass, high_mass = metadata.mass_range_amu

    display_channel_bounds = _tofdr_display_channel_bounds(fields, metadata)
    if metadata.is_depth_profile:
        cycle_windows, segmentation, warnings = _build_cycle_record_windows(raw_path, metadata)
    else:
        # A surface acquisition has no depth segmentation. Its complete record
        # range is one XY plane, processed in bounded chunks below even when the
        # dense mass cube would exceed the reader's memory budget.
        total_records = max(0, raw_path.stat().st_size - HEADER_SIZE) // RECORD_SIZE
        cycle_windows = [(0, total_records)]
        segmentation = {
            "status": "not_applicable", "strategy": "full_surface_record_range_v1",
            "declared_cycles": int(metadata.n_cycles), "cycle_windows": 1,
            "total_records": total_records,
            "basis": "All records in the surface acquisition contribute to one XY sum image.",
        }
        warnings = []
    excluded_record_windows = find_phi_frame_trailer_windows(raw_path)
    marker_residue_records = _find_frame_marker_residue_records(raw_path)
    promoted_guard_records = _build_promoted_guard_records(
        find_phi_frame_guard_records(raw_path), len(cycle_windows)
    ) if metadata.is_depth_profile else {}
    cycle_excluded_record_windows = (
        excluded_record_windows
        + tuple(
            (record, record + 1)
            for records in promoted_guard_records.values()
            for record in records
        )
        + tuple((record, record + 1) for record in marker_residue_records)
    )

    n_cycles = len(cycle_windows)
    counts = {label: np.zeros(n_cycles, dtype=np.uint64) for label, _, _ in windows}
    tic = np.zeros(n_cycles, dtype=np.uint64)
    height, width = metadata.image_shape
    if accumulate_images or include_tic_image:
        if not 0 < height * width <= 1_048_576 or min(height, width) <= 0:
            raise ValueError("RAW image dimensions exceed the supported projection size")
    images = {
        label: np.zeros((height, width), dtype=np.uint64) for label, _, _ in windows
    } if accumulate_images else {}
    tic_image = np.zeros((height, width), dtype=np.uint64) if include_tic_image else None
    invalid_spatial = {label: 0 for label in images}
    invalid_spatial_tic = 0

    def accumulate(image, selected, valid_spatial, indices):
        valid = selected & valid_spatial
        image += np.bincount(indices[valid], minlength=height * width).reshape(
            height, width,
        ).astype(np.uint64)
        return int(np.count_nonzero(selected & ~valid_spatial))

    if metadata.is_depth_profile:
        processing_windows = [(index, start, end) for index, (start, end) in enumerate(cycle_windows)]
    else:
        records_per_chunk = max(1, CHUNK_SIZE // RECORD_SIZE)
        processing_windows = [
            (0, start, min(start + records_per_chunk, cycle_windows[0][1]))
            for start in range(0, cycle_windows[0][1], records_per_chunk)
        ]

    for pass_index, (cycle_index, start_record, end_record) in enumerate(processing_windows):
        ticks, xs, ys = _read_record_window(
            raw_path,
            start_record,
            end_record,
            excluded_record_windows=cycle_excluded_record_windows,
        )
        if cycle_index in promoted_guard_records:
            parts_t, parts_x, parts_y = [ticks], [xs], [ys]
            for guard_record in promoted_guard_records[cycle_index]:
                gt, gx, gy = _read_record_window(
                    raw_path, guard_record, guard_record + 1,
                    excluded_record_windows=excluded_record_windows,
                )
                parts_t.append(gt)
                parts_x.append(gx)
                parts_y.append(gy)
            ticks = np.concatenate(parts_t)
            xs = np.concatenate(parts_x)
            ys = np.concatenate(parts_y)
        ticks, xs, ys = _filter_tofdr_display_channels(ticks, xs, ys, display_channel_bounds)
        if ticks.size:
            # Event-level masses: no ordering assumption (TDC ticks are a
            # sawtooth across shots), just a vectorized transform + masks.
            masses = np.asarray(calibration.time_to_mass(ticks), dtype=np.float64)
            in_range = (masses >= low_mass) & (masses <= high_mass)
            tic[cycle_index] += np.uint64(np.count_nonzero(in_range))
            if accumulate_images or include_tic_image:
                valid_spatial = (xs < width) & (ys < height)
                indices = ys.astype(np.int64) * width + xs.astype(np.int64)
                if tic_image is not None:
                    invalid_spatial_tic += accumulate(tic_image, in_range, valid_spatial, indices)
            for label, lo, hi in windows:
                selected = (masses >= lo) & (masses <= hi)
                counts[label][cycle_index] += np.uint64(np.count_nonzero(selected))
                if accumulate_images:
                    invalid_spatial[label] += accumulate(images[label], selected, valid_spatial, indices)
        if progress_cb:
            progress_cb((pass_index + 1) / len(processing_windows))

    return DepthWindowCurves(
        labels=tuple(label for label, _, _ in windows),
        counts_by_cycle=counts,
        tic_by_cycle=tic,
        sputter_interval_s=float(fields.get("SputterInterval", "0") or 0),
        segmentation=segmentation,
        warnings=warnings,
        images_by_label=images,
        tic_image=tic_image,
        invalid_spatial_by_label=invalid_spatial,
        invalid_spatial_tic=invalid_spatial_tic,
    )
