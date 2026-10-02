"""Automatic peak identification and top-N ranking for a spectrum.

Takes a spectrum -- from a TOF-DR ASC export or from an already-built RAW total
spectrum -- runs the shipping detection + lock-mass + formula-assignment chain,
then reports the strongest peaks with their masses and assignments.

The heavy lifting is deliberately not reimplemented here: detection is
``core.analysis.peak_detection``, calibration and formula ranking are
``pipeline.peak_annotation``. This module only supplies the spectrum, chooses the
polarity, and orders the result.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from tof_sims_studio.core.analysis.top_peaks import RankedPeak, rank_top_peaks
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.io.tofdr_asc_spectrum import AscSpectrum, read_tofdr_asc_spectrum
from tof_sims_studio.pipeline.peak_annotation import (
    TotalSpectrumSummary,
    annotate_spectrum_summary,
)

DEFAULT_TOP_N = 20


def _peak_to_mapping(peak: object) -> dict[str, object]:
    """Flatten a PeakList entry into the mapping the ranker consumes."""
    return {
        field: getattr(peak, field, None)
        for field in (
            "mass",
            "apex_mass",
            "intensity",
            "area",
            "fwhm_da",
            "resolution",
            "snr",
            "formula",
            "ion_label",
            "confidence",
            "mass_error_ppm",
        )
    }


@dataclass(frozen=True)
class TopPeakReport:
    """Ranked peaks plus the context needed to judge them."""

    source_path: str
    polarity: str
    polarity_source: str
    top_n: int
    peaks: list[RankedPeak]
    n_detected: int
    n_assigned: int
    total_counts: int
    calibration: dict[str, object]
    bin_width_da: float = float('nan')
    resolution_capped: bool = False

    @property
    def calibration_status(self) -> str:
        return str(self.calibration.get("status", "unknown"))


def _metadata_for_spectrum(
    source_path: str, polarity: str, mass_range: tuple[float, float]
) -> DatasetMetadata:
    """Minimal metadata: the annotation chain only reads ``polarity`` from it."""
    return DatasetMetadata(
        source_path=source_path,
        instrument="TOF-DR ASC export",
        polarity=polarity,
        pixel_size_um=0.0,
        image_shape=(0, 0),
        mass_range_amu=(float(mass_range[0]), float(mass_range[1])),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )


def _resolve_polarity(
    requested: str | None, hint: str | None
) -> tuple[str, str]:
    """Return (polarity, where it came from).

    An explicit request always wins. Otherwise the vendor filename hint is used,
    and failing that the chain's own default -- but the source is reported either
    way, because formula assignment is polarity-dependent and a silently wrong
    ion mode would produce confident nonsense.
    """
    if requested:
        normalised = requested.strip().lower()
        if normalised in ("pos", "positive", "+"):
            return "Positive", "requested"
        if normalised in ("neg", "negative", "-"):
            return "Negative", "requested"
        raise ValueError(f"unknown polarity: {requested!r} (use positive or negative)")
    if hint:
        return hint, "filename"
    return "Positive", "default"


def top_peaks_from_spectrum(
    mass_axis: np.ndarray,
    intensity: np.ndarray,
    *,
    source_path: str,
    polarity: str | None = None,
    polarity_hint: str | None = None,
    top_n: int = DEFAULT_TOP_N,
    snr: float = 3.0,
    metric: str = "intensity",
    annotate_top_n: int | None = 300,
    total_counts: int | None = None,
    recalibrate: bool = False,
    bin_width_da: float = float("nan"),
    resolution_capped: bool = False,
) -> TopPeakReport:
    """Detect, calibrate, assign and rank the peaks of one spectrum."""
    mass_axis = np.asarray(mass_axis, dtype=np.float64)
    intensity = np.asarray(intensity, dtype=np.float64)
    resolved, polarity_source = _resolve_polarity(polarity, polarity_hint)

    mass_range = (
        (float(mass_axis.min()), float(mass_axis.max()))
        if mass_axis.size
        else (0.0, 1.0)
    )
    summary = TotalSpectrumSummary(
        mass_axis=mass_axis,
        intensity=intensity,
        metadata=_metadata_for_spectrum(source_path, resolved, mass_range),
        n_events=int(total_counts if total_counts is not None else intensity.sum()),
    )
    # Annotate at least the peaks that can reach the report, otherwise the tail of
    # the top-N would be blank purely because enumeration stopped early.
    annotate_budget = (
        None if annotate_top_n is None else max(int(annotate_top_n), int(top_n))
    )
    annotation = annotate_spectrum_summary(
        summary,
        polarity=resolved,
        snr=snr,
        annotate_top_n=annotate_budget,
        recalibrate=recalibrate,
    )

    # InteractiveAnnotation.peaks carries only mass/intensity/assignment; the
    # PeakList additionally keeps area, FWHM, resolution and S/N, so rank from
    # there when it is available and fall back to the dicts otherwise.
    source = (
        [_peak_to_mapping(peak) for peak in annotation.peak_list.peaks]
        if annotation.peak_list is not None and annotation.peak_list.peaks
        else annotation.peaks
    )
    ranked = rank_top_peaks(source, top_n=top_n, metric=metric)
    return TopPeakReport(
        source_path=source_path,
        polarity=annotation.polarity or resolved,
        polarity_source=polarity_source,
        top_n=top_n,
        peaks=ranked,
        n_detected=len(source),
        n_assigned=sum(1 for peak in ranked if peak.assigned),
        total_counts=int(summary.n_events),
        calibration=dict(annotation.calibration or {}),
        bin_width_da=float(bin_width_da),
        resolution_capped=bool(resolution_capped),
    )


def top_peaks_from_asc(
    path: str | Path,
    *,
    polarity: str | None = None,
    top_n: int = DEFAULT_TOP_N,
    snr: float = 3.0,
    metric: str = "intensity",
    recalibrate: bool = False,
) -> TopPeakReport:
    """Read a TOF-DR per-channel ASC export and report its strongest peaks.

    ``recalibrate`` defaults to False: the export already carries TOF-DR's own
    calibrated masses, and re-fitting on top of them measurably degrades mass
    accuracy (see :func:`annotate_spectrum_summary`).
    """
    spectrum: AscSpectrum = read_tofdr_asc_spectrum(path)
    return top_peaks_from_spectrum(
        spectrum.mass_axis,
        spectrum.intensity,
        source_path=spectrum.source_path,
        polarity=polarity,
        polarity_hint=spectrum.polarity_hint,
        top_n=top_n,
        snr=snr,
        metric=metric,
        total_counts=spectrum.total_counts,
        recalibrate=recalibrate,
        bin_width_da=spectrum.bin_width_da,
        resolution_capped=spectrum.resolution_capped,
    )


_CSV_COLUMNS = (
    "rank",
    "mass_mz",
    "apex_mass_mz",
    "intensity_counts",
    "area_counts",
    "fwhm_da",
    "resolution",
    "snr",
    "formula",
    "ion_label",
    "confidence",
    "mass_error_ppm",
)


def write_top_peaks_csv(report: TopPeakReport, path: str | Path) -> Path:
    """Write the ranked peaks as CSV; unassigned peaks keep empty label cells."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(_CSV_COLUMNS)
        for peak in report.peaks:
            writer.writerow(
                [
                    peak.rank,
                    f"{peak.mass:.5f}",
                    f"{peak.apex_mass:.5f}",
                    f"{peak.intensity:.0f}",
                    f"{peak.area:.0f}",
                    f"{peak.fwhm_da:.5f}",
                    f"{peak.resolution:.0f}",
                    f"{peak.snr:.1f}",
                    peak.formula,
                    peak.ion_label,
                    peak.confidence,
                    "" if peak.mass_error_ppm is None else f"{peak.mass_error_ppm:.1f}",
                ]
            )
    return path


def format_top_peaks_table(report: TopPeakReport) -> str:
    """Render the report as a fixed-width table for terminal output."""
    header = (
        f"{'#':>3}  {'m/z':>12}  {'counts':>12}  {'S/N':>7}  "
        f"{'FWHM':>7}  {'ion':<14}{'conf':<5}{'ppm':>8}"
    )
    lines = [header, "-" * len(header)]
    for peak in report.peaks:
        ppm = "" if peak.mass_error_ppm is None else f"{peak.mass_error_ppm:+.1f}"
        label = peak.ion_label or peak.formula or "-"
        lines.append(
            f"{peak.rank:>3}  {peak.mass:>12.5f}  {peak.intensity:>12,.0f}  "
            f"{peak.snr:>7.1f}  {peak.fwhm_da:>7.4f}  {label:<14}"
            f"{peak.confidence or '-':<5}{ppm:>8}"
        )
    return "\n".join(lines)
