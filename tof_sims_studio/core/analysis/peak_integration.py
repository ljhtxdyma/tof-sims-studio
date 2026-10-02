"""Peak integration and batch peak-integration (the official Job Wizard).

Integrate a predetermined set of peak windows across one or many spectra and
collect the integrals into a table that can be exported to CSV / Excel.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import numpy as np


@dataclass(frozen=True)
class PeakWindow:
    """A named integration window ``[low, high]`` in m/z."""

    label: str
    low: float
    high: float


def _default_summarizer() -> Callable:
    """Total-spectrum builder on the resolution-adaptive sqrt grid (the analytical
    core), so batch integration / cross-sample comparison share the same accurate
    masses as the rest of the pipeline."""
    from functools import partial

    from tof_sims_studio.pipeline.peak_annotation import build_total_spectrum_summary

    return partial(build_total_spectrum_summary, use_sqrt_grid=True)


def _default_detector() -> Callable:
    """Top-N-by-intensity wrapper around the noise-aware ``detect_peaks`` engine."""
    from tof_sims_studio.core.analysis.peak_detection import detect_peaks

    def detector(mass_axis, intensity, *, top_n_peaks: int):
        detected = sorted(
            detect_peaks(mass_axis, intensity, snr=3.0),
            key=lambda d: d.intensity,
            reverse=True,
        )[:top_n_peaks]
        return [{"mass": d.mass, "intensity": d.intensity} for d in detected]

    return detector


def integrate_peak(
    mass_axis: np.ndarray, spectrum: np.ndarray, low: float, high: float
) -> float:
    """Sum the spectrum intensity within the inclusive mass window ``[low, high]``.

    Selection is bin-edge overlap: every bin whose [center-half_step,
    center+half_step] range intersects the window is included, so a window
    narrower than one bin (coarse linear depth grids are ~4 Da/bin) still
    returns the counts that physically landed in the overlapping bin instead
    of silently returning zero.
    """
    axis = np.asarray(mass_axis, dtype=np.float64)
    spec = np.asarray(spectrum, dtype=np.float64)
    mask = (axis >= float(low)) & (axis <= float(high))
    if not bool(mask.any()) and axis.size >= 2:
        half_step = float(np.median(np.abs(np.diff(axis)))) / 2.0
        mask = (axis + half_step >= float(low)) & (axis - half_step <= float(high))
    if not bool(mask.any()):
        return 0.0
    return float(spec[mask].sum())


def integrate_peaks(
    mass_axis: np.ndarray, spectrum: np.ndarray, peaks: Sequence[PeakWindow]
) -> list[dict]:
    """Integrate each peak window; returns ``[{label, low, high, counts}, ...]``."""
    rows: list[dict] = []
    for peak in peaks:
        rows.append(
            {
                "label": peak.label,
                "low": float(peak.low),
                "high": float(peak.high),
                "counts": integrate_peak(mass_axis, spectrum, peak.low, peak.high),
            }
        )
    return rows


@dataclass(frozen=True)
class BatchIntegrationTable:
    """Files x peak-integrals table produced by :func:`batch_integrate_peaks`."""

    peak_labels: tuple[str, ...]
    rows: tuple[dict, ...]

    def to_csv(self, path: str | Path) -> Path:
        path = Path(path)
        fieldnames = ["file", *self.peak_labels]
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in self.rows:
                writer.writerow({key: row.get(key, "") for key in fieldnames})
        return path


def batch_integrate_peaks(
    raw_paths: Sequence,
    peaks: Sequence[PeakWindow],
    *,
    summarizer: Callable | None = None,
) -> BatchIntegrationTable:
    """Integrate a peak list across many spectra (the Job Wizard workflow).

    ``summarizer(path)`` must return an object with ``mass_axis`` and
    ``intensity`` attributes. It defaults to the project's total-spectrum
    builder; inject a custom callable in tests to avoid file IO.
    """
    if summarizer is None:
        summarizer = _default_summarizer()

    labels = tuple(peak.label for peak in peaks)
    rows: list[dict] = []
    for path in raw_paths:
        summary = summarizer(path)
        integrals = integrate_peaks(summary.mass_axis, summary.intensity, peaks)
        row: dict = {"file": str(path)}
        for entry in integrals:
            row[entry["label"]] = entry["counts"]
        rows.append(row)
    return BatchIntegrationTable(peak_labels=labels, rows=tuple(rows))


def consensus_peak_windows(
    masses: Sequence[float], *, tolerance: float, prefix: str = "m/z"
) -> list[PeakWindow]:
    """Cluster peak masses (e.g. from several samples) into consensus windows.

    A cluster's full mass span cannot exceed ``2 * tolerance``. Each output
    window keeps the requested half-width and covers every member of its
    cluster. Its center is the cluster mean, constrained to the interval that
    covers both extreme masses. This prevents a chain of nearby peaks from
    dragging an earlier member outside all windows during sample comparison.
    """
    tolerance = float(tolerance)
    if not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("tolerance must be finite and positive")
    ordered = sorted(float(m) for m in masses)
    if not np.isfinite(ordered).all():
        raise ValueError("peak masses must be finite")
    if not ordered:
        return []
    clusters: list[list[float]] = [[ordered[0]]]
    for mass in ordered[1:]:
        if mass - clusters[-1][0] <= 2.0 * tolerance:
            clusters[-1].append(mass)
        else:
            clusters.append([mass])
    windows = []
    for cluster in clusters:
        center = float(np.clip(np.mean(cluster), cluster[-1] - tolerance, cluster[0] + tolerance))
        # Include floating-point endpoints despite center ± tolerance rounding.
        low = min(center - tolerance, cluster[0])
        high = max(center + tolerance, cluster[-1])
        windows.append(
            PeakWindow(f"{prefix} {center:.3f}", low, high)
        )
    # Table columns are keyed by labels. Preserve familiar three-decimal names
    # unless rounding made distinct clusters collide, then expose enough mass
    # precision to retain every integral instead of silently overwriting it.
    for precision in range(4, 19):
        label_indices: dict[str, list[int]] = {}
        for index, window in enumerate(windows):
            label_indices.setdefault(window.label, []).append(index)
        collisions = [i for indices in label_indices.values() if len(indices) > 1 for i in indices]
        if not collisions:
            break
        # Recheck all labels after each refinement: separate three-decimal
        # groups can collide again at the midpoint when given more precision.
        for index in collisions:
            window = windows[index]
            center = (window.low + window.high) / 2
            label = (f"{prefix} {center:.{precision}f}" if precision < 18
                     else f"{prefix} {center:.17g} [{index + 1}]")
            windows[index] = PeakWindow(label, window.low, window.high)
    return windows


def cross_sample_comparison(
    raw_paths: Sequence,
    *,
    tolerance: float = 0.25,
    top_n: int = 15,
    summarizer: Callable | None = None,
    detector: Callable | None = None,
    normalize: bool = True,
) -> BatchIntegrationTable:
    """Automated cross-sample comparison matrix.

    For each file: build a total spectrum and auto-detect its top peaks; pool the
    detected masses into a consensus peak list; integrate every peak in every
    sample; optionally normalize each sample to its row total. Returns a
    ``BatchIntegrationTable`` (samples x consensus-peaks).

    ``summarizer(path)`` and ``detector(mass_axis, intensity, top_n_peaks=...)``
    default to the project's pipeline functions; inject fakes in tests.
    """
    if summarizer is None:
        summarizer = _default_summarizer()
    if detector is None:
        detector = _default_detector()

    summaries = {str(path): summarizer(path) for path in raw_paths}
    masses: list[float] = []
    for summary in summaries.values():
        for peak in detector(summary.mass_axis, summary.intensity, top_n_peaks=top_n):
            mass = peak["mass"] if isinstance(peak, dict) else getattr(peak, "mass")
            masses.append(float(mass))
    windows = consensus_peak_windows(masses, tolerance=tolerance)
    table = batch_integrate_peaks(
        [str(path) for path in raw_paths],
        windows,
        summarizer=lambda path: summaries[str(path)],
    )
    return normalize_batch_table(table) if normalize else table


def normalize_batch_table(table: BatchIntegrationTable) -> BatchIntegrationTable:
    """Normalize each file's peak counts to a fraction of that file's row total.

    Rows whose peaks sum to zero are left unchanged (all zeros).
    """
    rows = []
    for row in table.rows:
        total = sum(float(row.get(label, 0.0)) for label in table.peak_labels)
        new_row = {"file": row.get("file", "")}
        for label in table.peak_labels:
            value = float(row.get(label, 0.0))
            new_row[label] = value / total if total > 0 else value
        rows.append(new_row)
    return BatchIntegrationTable(peak_labels=table.peak_labels, rows=tuple(rows))
