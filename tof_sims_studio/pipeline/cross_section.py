"""XZ cross-section pipeline for depth-profile RAW files.

Streams a PHI nanoTOF depth-profile RAW, self-calibrates the mass axis (the
header is ``Calibrated: no`` for these datasets), and extracts a per-ion XZ
cross-section ``image[cycle, x]`` over a middle Y-band — the standard 2-D view
for visualizing layer structure in thin-film / device cross-sections.

This module reuses ``core.event_parser.parse_events_numpy`` for event decoding
(RAW parsing stays in core) and ``core.io.phi_raw_reader`` for header reading.
The self-calibration and cross-section extraction are the cross-section-specific
pipeline logic. Rendering (smooth + percentile-normalize) is in
``core.analysis.cross_section``.

Validated against PHI reference depth profiles on 7 negative-ion perovskite-device datasets
(per-cycle correlation ~1.000 for all tracked ions). See
``CROSS_SECTION_METHOD.md`` for the full method specification.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

from tof_sims_studio.config import (
    CHUNK_SIZE,
    HEADER_SIZE,
    RECORD_SIZE,
    TIME_STATUS_ION,
    TIME_TICK_MASK,
    TIME_TICK_WRAP,
)
from tof_sims_studio.core.event_parser import decode_record_words, parse_events_numpy
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows
from tof_sims_studio.core.cancellation import CancelCheck, ProgressCallback, raise_if_cancelled
from tof_sims_studio.core.data_model import polarity_from_phi_fields
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

# Frame-advance marker: (w1>>16)==0xADAD, w0!=0xADADADAD, (w0&0xFFFF)==2.
_FRAME_W1_MASK = 0xADAD
_FRAME_W0_SENTINEL = 0xADADADAD
_FRAME_W0_TAIL = 0x0002
# Calibration histogram bin shift: bin = tick >> _CAL_SHIFT (coarse TOF histogram).
_CAL_SHIFT = 1  # finer bins (2^1 = 2 ticks per bin) for sub-ppm peak centering
# Total_Ion weight for status-33 (overflow) events — reproduces vendor Total_Ion.
_TOTAL_ION_S33_WEIGHT = 0.69
# Reference negative-ion peaks for self-calibration (exact masses, amu).
_NEGATIVE_CAL_PEAKS = [
    12.0,      # C-
    13.00782,  # CH-
    15.99491,  # O-
    17.00274,  # OH-
    24.0,      # C2-
    25.00782,  # C2H-
    34.96885,  # Cl-
    78.91834,  # Br-
    126.90447, # I-
    253.80894, # I2-
]

def _require_supported_calibration_polarity(polarity: str) -> None:
    # CROSS_SECTION_METHOD.md supplies validated negative-ion references only.
    # The former positive list mixed incompatible species and incorrect exact
    # masses. It cannot establish a defensible positive-ion calibration.
    if not polarity.lower().startswith("neg"):
        raise ValueError("Cross-section self-calibration supports validated negative-ion "
                         "data only; positive or unknown polarity requires an independently "
                         "validated CrossSectionCalibration supplied explicitly")


@dataclass(frozen=True)
class TrackedIon:
    """One validated negative-ion window from CROSS_SECTION_METHOD.md §4."""

    label: str
    mass: float
    dlo: float
    dhi: float
    source_status: int = TIME_STATUS_ION


# Single product-side definition of the tracked-ion table used by the
# cross-section method and multi-sample comparison. The tracked reference file
# under cross-section/ mirrors these values and is checked by a test.
CROSS_SECTION_TRACKED_IONS: tuple[TrackedIon, ...] = (
    TrackedIon("I", 126.90447, -0.15, 0.19),
    TrackedIon("Br", 78.91834, -0.12, 0.06),
    TrackedIon("Ag", 106.90509, -0.09, 0.07),
    TrackedIon("InO", 130.89879, -0.09, 0.09),
    TrackedIon("PO2", 62.96358, -0.02, 0.05),
    TrackedIon("C2N", 38.00307, -0.03, 0.04),
    TrackedIon("C2NH", 39.01089, -0.01, 0.06),
    TrackedIon("BO2", 42.99913, -0.02, 0.02),
    TrackedIon("PbI2", 461.78554, -0.25, 0.35),
    TrackedIon("PbI3", 588.68990, -0.15, 0.40, TIME_STATUS_ION + 1),
)
TRACKED_ION_BY_LABEL: dict[str, TrackedIon] = {
    ion.label: ion for ion in CROSS_SECTION_TRACKED_IONS
}


@dataclass(frozen=True)
class CrossSectionCalibration:
    """Result of self-calibrating a depth-profile RAW for cross-section work."""

    slope: float       # sqrt(m) = slope * tick + intercept
    intercept: float
    n_cycles: int
    pixel_size_um: float
    sputter_interval_s: float
    n_fit_peaks: int
    rms_residual_ppm: float


@dataclass(frozen=True)
class DepthIonSeries:
    """Per-cycle depth profile for one ion (the 1-D companion to the XZ image)."""

    label: str
    mass: float
    counts_by_cycle: np.ndarray  # int64 [n_cycles]
    total_counts: int


@dataclass(frozen=True)
class CrossSectionResult:
    """Full output of a cross-section pipeline run for one ion."""

    calibration: CrossSectionCalibration
    series: DepthIonSeries
    xz_raw: np.ndarray             # int64 [n_cycles, width] — raw XZ counts
    ion_label: str
    mass: float
    tolerance: float
    y_band: tuple[int, int]


def _read_header(path: Path) -> dict[str, str]:
    return PhiRawReader().read_header(path)


def _build_tick_histogram(
    raw_path: Path,
    excluded_record_windows: tuple[tuple[int, int], ...] | None = None,
    should_cancel: CancelCheck | None = None,
) -> np.ndarray:
    """Coarse TOF histogram of status-32 ions for self-calibration."""
    nb = (TIME_TICK_MASK + 1) >> _CAL_SHIFT
    hist = np.zeros(nb, dtype=np.int64)
    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = bytearray()
        raw_total_records = 0
        while True:
            # One check per chunk: cheap relative to decoding ~1M records, and it
            # bounds cancellation latency to a single chunk instead of a whole pass.
            raise_if_cancelled(should_cancel)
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
            ticks, _xs, _ys = parse_events_numpy(
                data,
                record_start=record_start,
                excluded_record_windows=excluded_record_windows,
            )
            if ticks.size:
                hist += np.bincount(
                    (ticks.astype(np.int64) & TIME_TICK_MASK) >> _CAL_SHIFT,
                    minlength=nb,
                )
    return hist


def _calibrate_from_histogram(
    hist: np.ndarray,
    a0: float,
    b0: float,
    *,
    polarity: str = "negative",
) -> tuple[float, float, int, float]:
    """Snap reference peaks to the histogram, then least-squares fit sqrt(m)=A*tick+B.

    Returns (A, B, n_fit_peaks, rms_residual_ppm).
    """
    _require_supported_calibration_polarity(polarity)
    kernel = np.ones(41) / 41.0
    smoothed = np.convolve(hist.astype(float), kernel, mode="same")

    if not np.isfinite([a0, b0]).all() or a0 <= 0:
        raise ValueError(
            f"Invalid header Mass/Time coefficient: {a0} (must be > 0 to "
            f"convert reference masses to TOF ticks)."
        )

    def tick_of(m: float) -> float:
        return (np.sqrt(m) - b0) / a0

    points: list[tuple[float, float]] = []
    for mass in _NEGATIVE_CAL_PEAKS:
        expected_bin = int(tick_of(mass)) >> _CAL_SHIFT
        # Tight window: ±0.01 Da (10 mDa) instead of ±0.05 to avoid snapping to shoulder peaks.
        half_width = max(2, int(0.01 / a0 / np.sqrt(mass)) >> _CAL_SHIFT)
        lo = max(0, expected_bin - half_width)
        hi = min(len(smoothed) - 1, expected_bin + half_width)
        if hi <= lo:
            continue
        if not np.any(hist[lo : hi + 1] > 0):
            continue
        peak_bin = lo + int(np.argmax(smoothed[lo : hi + 1]))
        # Parabolic refinement: fit y = ax²+bx+c to (peak_bin-1, peak_bin, peak_bin+1)
        # and solve for the fractional-precision vertex.
        if 0 < peak_bin < len(smoothed) - 1:
            ym, y0, yp = float(smoothed[peak_bin - 1]), float(smoothed[peak_bin]), float(smoothed[peak_bin + 1])
            denom = (ym - 2 * y0 + yp)
            if denom != 0:
                delta = 0.5 * (ym - yp) / denom
                delta = max(min(delta, 0.5), -0.5)
                refined_bin = peak_bin + delta
            else:
                refined_bin = float(peak_bin)
        else:
            refined_bin = float(peak_bin)
        points.append((refined_bin * (1 << _CAL_SHIFT), mass))

    if len(points) < 3:
        raise ValueError(
            f"Cross-section self-calibration failed: only {len(points)} reference "
            f"peaks were located in the TOF histogram (need >= 3 for a reliable "
            f"sqrt(mass)=A*tick+B fit). The RAW header is 'Calibrated: no'; the "
            f"header guess is not accurate enough to use directly."
        )

    pts = np.array(points, dtype=np.float64)
    # RANSAC-style iterative outlier rejection: fit, compute residuals,
    # drop the worst outlier, refit — repeat until all residuals < 200ppm
    # or fewer than 4 points remain.
    a, b = np.polyfit(pts[:, 0], np.sqrt(pts[:, 1]), 1)
    for _ in range(5):
        predicted_sqrt = a * pts[:, 0] + b
        residuals_ppm = np.abs(predicted_sqrt ** 2 - pts[:, 1]) / pts[:, 1] * 1e6
        worst = int(np.argmax(residuals_ppm))
        if residuals_ppm[worst] < 200 or len(pts) <= 4:
            break
        pts = np.delete(pts, worst, axis=0)
        a, b = np.polyfit(pts[:, 0], np.sqrt(pts[:, 1]), 1)

    predicted_sqrt = a * pts[:, 0] + b
    residuals = np.abs(predicted_sqrt ** 2 - pts[:, 1]) / pts[:, 1] * 1e6
    rms = float(np.sqrt(np.mean(residuals ** 2)))
    return float(a), float(b), len(pts), rms


def calibrate_cross_section_raw(
    raw_path: str | Path, *, should_cancel: CancelCheck | None = None
) -> CrossSectionCalibration:
    """Self-calibrate a depth-profile RAW for cross-section work.

    Reads the header, builds a coarse TOF histogram of status-32 ions, snaps
    negative reference peaks, and least-squares fits ``sqrt(m) = A*tick + B``.
    """
    raw_path = Path(raw_path)
    fields = _read_header(raw_path)
    polarity = polarity_from_phi_fields(fields).lower()
    _require_supported_calibration_polarity(polarity)
    a0 = float(fields.get("Mass/Time", "0.3771141")) * 1e-6
    b0 = float(fields.get("MassOffset", "-1.1171510"))
    n_cycles = int(float(fields.get("NoSputCycles") or fields.get("NoFrames") or 1))
    scan_width = float(fields.get("ScanWidthX", "50"))
    image_pixels = int(float(fields.get("ImagePixels", "256")))
    sputter_interval = float(fields.get("SputterInterval", "10"))
    pixel_size = scan_width / image_pixels if image_pixels else 0.0

    excluded = find_phi_frame_trailer_windows(raw_path)
    hist = _build_tick_histogram(
        raw_path, excluded_record_windows=excluded, should_cancel=should_cancel
    )
    # One shared parser: this used to read SecIonPolarity only and default to
    # negative, so a header carrying "Polarity=Positive (+) Ions" but no
    # SecIonPolarity self-calibrated against anion reference peaks.
    a, b, n_peaks, rms = _calibrate_from_histogram(hist, a0, b0, polarity=polarity)

    return CrossSectionCalibration(
        slope=a,
        intercept=b,
        n_cycles=n_cycles,
        pixel_size_um=pixel_size,
        sputter_interval_s=sputter_interval,
        n_fit_peaks=n_peaks,
        rms_residual_ppm=rms,
    )


def _tick_bounds(mass: float, dlo: float, dhi: float, a: float, b: float) -> tuple[int, int]:
    """Convert a mass window [mass+dlo, mass+dhi] to an inclusive tick range."""
    lo = (np.sqrt(max(mass + dlo, 0.0)) - b) / a
    hi = (np.sqrt(max(mass + dhi, 0.0)) - b) / a
    return int(lo), int(hi)


def _is_frame_marker(time_words: np.ndarray, pixel_words: np.ndarray) -> np.ndarray:
    """Boolean mask of frame-advance marker records."""
    return (
        ((pixel_words >> 16) == _FRAME_W1_MASK)
        & (time_words != _FRAME_W0_SENTINEL)
        & ((time_words & 0xFFFF) == _FRAME_W0_TAIL)
    )


def build_cross_section(
    raw_path: str | Path,
    mass: float,
    *,
    tolerance: float = 0.25,
    y_band: tuple[int, int] | None = None,
    calibration: CrossSectionCalibration | None = None,
    image_width: int | None = None,
    ion_label: str = "",
    should_cancel: CancelCheck | None = None,
) -> CrossSectionResult:
    """Stream a depth-profile RAW and build the XZ cross-section for one ion.

    If ``calibration`` is None, self-calibrates first (one extra streaming
    pass). Then streams again, segmenting by frame markers and accumulating
    counts in the target mass window within the Y band.
    """
    raw_path = Path(raw_path)
    if calibration is None:
        calibration = calibrate_cross_section_raw(raw_path, should_cancel=should_cancel)

    a, b = calibration.slope, calibration.intercept
    tlo, thi = _tick_bounds(mass, -tolerance, tolerance, a, b)
    n_cycles = calibration.n_cycles

    fields = _read_header(raw_path)
    image_pixels = int(float(fields.get("ImagePixels", "256")))
    width = image_width or image_pixels
    height = image_pixels

    if y_band is None:
        band_h = max(height // 4, 1)
        y_lo = max((height - band_h) // 2, 0)
        y_hi = min(y_lo + band_h - 1, height - 1)
    else:
        y_lo, y_hi = y_band

    xz = np.zeros((n_cycles, width), dtype=np.int64)
    series = np.zeros(n_cycles, dtype=np.int64)

    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = bytearray()
        frame_base = 0  # running count of markers seen in prior chunks
        while True:
            raise_if_cancelled(should_cancel)
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            carry.extend(chunk)
            usable = (len(carry) // RECORD_SIZE) * RECORD_SIZE
            if usable == 0:
                continue
            data = bytes(carry[:usable])
            del carry[:usable]

            pr = np.frombuffer(data, dtype="<u4").reshape(-1, 2)
            tw = pr[:, 0]
            pw = pr[:, 1]
            markers = _is_frame_marker(tw, pw)
            marker_int = markers.astype(np.int64)
            csum = np.cumsum(marker_int)
            frame = frame_base + csum - marker_int  # cross-chunk cumulative
            frame_base += int(csum[-1]) if csum.size else 0

            status, tick, x, y, _pix_ok, is_ion = decode_record_words(tw, pw)
            # For status 33, add the wrap so the tick window matches high mass.
            effective_tick = tick + np.where(
                status == TIME_STATUS_ION + 1, TIME_TICK_WRAP, 0
            )

            sel = is_ion & (effective_tick >= tlo) & (effective_tick <= thi) & (y >= y_lo) & (y <= y_hi)
            if sel.any():
                fr = np.clip(frame[sel], 0, n_cycles - 1)
                xs = x[sel]
                xs_clipped = np.clip(xs, 0, width - 1)
                np.add.at(xz, (fr, xs_clipped), 1)
                np.add.at(series, fr, 1)

    if frame_base == 0:
        raise ValueError(
            "No frame-advance markers (0xADAD) were found in the RAW stream; "
            "cycle segmentation is impossible. This file may not be a valid "
            "depth-profile RAW."
        )

    return CrossSectionResult(
        calibration=calibration,
        series=DepthIonSeries(
            label=ion_label or f"m/z {mass:.3f}",
            mass=mass,
            counts_by_cycle=series,
            total_counts=int(series.sum()),
        ),
        xz_raw=xz,
        ion_label=ion_label or f"m/z {mass:.3f}",
        mass=mass,
        tolerance=tolerance,
        y_band=(y_lo, y_hi),
    )


def build_depth_ion_profiles(
    raw_path: str | Path,
    ions: Sequence[TrackedIon],
    *,
    calibration: CrossSectionCalibration | None = None,
    should_cancel: CancelCheck | None = None,
    progress_cb: ProgressCallback | None = None,
) -> tuple[CrossSectionCalibration, dict[str, np.ndarray], np.ndarray]:
    """Stream one RAW once and count every tracked ion per cycle over the full image.

    Windows use the validated cross-section tick rules (inclusive tick bounds;
    status-33 ions get the 2^26 wrap). Every pixel contributes, so the series
    are full-image depth profiles suitable for cross-sample comparison — not
    the middle Y-band XZ slice built by :func:`build_cross_section`.

    Returns ``(calibration, counts_by_label, ion_events_by_cycle)`` where the
    last array counts every pixel-valid status-32/33 ion event per cycle
    (without a header mass-range filter).
    """
    raw_path = Path(raw_path)
    if calibration is None:
        calibration = calibrate_cross_section_raw(raw_path, should_cancel=should_cancel)
    if not ions:
        raise ValueError("at least one tracked ion is required")
    labels = [ion.label for ion in ions]
    if len(set(labels)) != len(labels):
        raise ValueError("tracked ion labels must be unique")
    a, b = calibration.slope, calibration.intercept
    bounds = [(ion, *_tick_bounds(ion.mass, ion.dlo, ion.dhi, a, b)) for ion in ions]
    n_cycles = calibration.n_cycles
    counts = {ion.label: np.zeros(n_cycles, dtype=np.int64) for ion in ions}
    ion_events = np.zeros(n_cycles, dtype=np.int64)
    total_bytes = max(raw_path.stat().st_size - HEADER_SIZE, 1)

    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = bytearray()
        frame_base = 0
        while True:
            raise_if_cancelled(should_cancel)
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            carry.extend(chunk)
            usable = (len(carry) // RECORD_SIZE) * RECORD_SIZE
            if usable == 0:
                continue
            data = bytes(carry[:usable])
            del carry[:usable]

            pr = np.frombuffer(data, dtype="<u4").reshape(-1, 2)
            tw = pr[:, 0]
            pw = pr[:, 1]
            markers = _is_frame_marker(tw, pw)
            marker_int = markers.astype(np.int64)
            csum = np.cumsum(marker_int)
            frame = frame_base + csum - marker_int
            frame_base += int(csum[-1]) if csum.size else 0

            status, tick, _x, _y, pix_ok, is_ion = decode_record_words(tw, pw)
            effective_tick = tick + np.where(
                status == TIME_STATUS_ION + 1, TIME_TICK_WRAP, 0
            )
            cycles = np.clip(frame, 0, n_cycles - 1)
            if is_ion.any():
                ion_events += np.bincount(cycles[is_ion], minlength=n_cycles)
            for ion, tlo, thi in bounds:
                selected = (
                    (status == ion.source_status) & pix_ok
                    & (effective_tick >= tlo) & (effective_tick <= thi)
                )
                if selected.any():
                    counts[ion.label] += np.bincount(cycles[selected], minlength=n_cycles)
            if progress_cb is not None:
                progress_cb(min(handle.tell() / total_bytes, 1.0))

    if frame_base == 0:
        raise ValueError(
            "No frame-advance markers (0xADAD) were found in the RAW stream; "
            "cycle segmentation is impossible. This file may not be a valid "
            "depth-profile RAW."
        )
    return calibration, counts, ion_events
