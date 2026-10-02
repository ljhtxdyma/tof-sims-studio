"""Pipeline helpers for peak formula annotation artifacts."""
from __future__ import annotations

import csv
import itertools
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from tof_sims_studio.config import CHUNK_SIZE, HEADER_SIZE, RECORD_SIZE
from tof_sims_studio.core.analysis.mass_grid import SqrtMassGrid
from tof_sims_studio.core.analysis.peak_detection import detect_peaks
from tof_sims_studio.core.annotation import AnnotatedPeak, annotate_peaks
from tof_sims_studio.core.cancellation import CancelCheck, raise_if_cancelled
from tof_sims_studio.core.peaklist import PeakList, build_peak_list
from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.core.annotation.isotope_pattern import label_isotope_satellites
from tof_sims_studio.core.annotation.isotopes import isotope_table_source
from tof_sims_studio.core.annotation.tofdr_learning import learning_asset_summary
from tof_sims_studio.core.annotation.tofdr_reference import (
    ReferenceSpectrumMatch,
    match_reference_spectra,
    reference_library_summary,
)
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.event_parser import parse_events_numpy
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.spectrum_builder import SpectrumBuilder

# A lock-mass calibration whose robust RMS residual exceeds this is treated as a
# failed fit (mismatched anchors) and rejected in favour of the raw header
# calibration. TOF-DR accepts a calibration at roughly <1 mamu deviation; this
# ppm bound is the equivalent "clearly better than the header" gate -- above it a
# calibration tends to mis-assign organic peaks (e.g. an implausible Al3H4- in a
# negative organic spectrum), so the header is the safer choice.
_MAX_CALIBRATION_RMS_PPM = 60.0


@dataclass(frozen=True)
class TotalSpectrumSummary:
    mass_axis: np.ndarray
    intensity: np.ndarray
    metadata: DatasetMetadata
    n_events: int


@dataclass(frozen=True)
class InteractiveAnnotation:
    """In-memory result of calibrating + annotating a total spectrum, for the GUI."""

    mass_axis: np.ndarray
    intensity: np.ndarray
    peaks: list[dict[str, object]]
    calibration: dict[str, object]
    polarity: str
    peak_list: PeakList | None = None


def annotate_total_spectrum(
    raw_path: str | Path,
    *,
    polarity: str | None = None,
    snr: float = 3.0,
    top_n_peaks: int | None = None,
    annotate_top_n: int | None = 300,
    n_mass_bins: int | None = None,
    max_candidates_per_peak: int = 5,
    should_cancel: CancelCheck | None = None,
) -> InteractiveAnnotation:
    """High-resolution total spectrum -> lock-mass calibration -> formula annotation.

    Detects *every* significant peak on a sqrt-mass adaptive grid (no top-N cap by
    default) and keeps them all in the :class:`PeakList`. Formula enumeration is
    the expensive step (~60 ms/peak), so by default only the ``annotate_top_n``
    most intense peaks are auto-annotated; the rest stay detected-but-unassigned
    for on-demand or manual annotation. ``top_n_peaks`` instead truncates the list
    itself. Returns everything in memory for the interactive GUI.

    ``should_cancel`` is polled during the RAW stream and once per annotated
    peak; cancellation raises ``AnalysisCancelled``.
    """
    raw_path = Path(raw_path)
    summary = build_total_spectrum_summary(
        raw_path,
        n_mass_bins=n_mass_bins,
        use_sqrt_grid=n_mass_bins is None,
        should_cancel=should_cancel,
    )
    return annotate_spectrum_summary(
        summary,
        polarity=polarity,
        snr=snr,
        top_n_peaks=top_n_peaks,
        annotate_top_n=annotate_top_n,
        max_candidates_per_peak=max_candidates_per_peak,
        should_cancel=should_cancel,
    )


def annotate_spectrum_summary(
    summary: TotalSpectrumSummary,
    *,
    polarity: str | None = None,
    snr: float = 3.0,
    top_n_peaks: int | None = None,
    annotate_top_n: int | None = 300,
    max_candidates_per_peak: int = 5,
    recalibrate: bool = True,
    should_cancel: CancelCheck | None = None,
) -> InteractiveAnnotation:
    """Calibrate and annotate an already-built total spectrum summary.

    This is the in-memory half of :func:`annotate_total_spectrum`. Callers that
    already streamed a RAW file can reuse its :class:`TotalSpectrumSummary`
    instead of scanning the source a second time.

    Set ``recalibrate=False`` when the incoming mass axis is already calibrated
    (a vendor ASC export, for example). Fitting a second lock-mass transform on
    top of one that has already been applied moves the axis away from truth --
    measured on a TOF-DR per-channel export, the median absolute error of six
    hydrocarbon fragments went from 21 ppm to 40 ppm. The reported calibration
    then carries ``status='skipped'`` so the result never claims a fit it did
    not perform.
    """
    mass_axis = summary.mass_axis
    intensity = summary.intensity.astype(np.float64)
    resolved_polarity = polarity or summary.metadata.polarity or "Positive"

    raise_if_cancelled(should_cancel)
    detected = detect_peaks(mass_axis, intensity, snr=snr)
    if top_n_peaks is not None and len(detected) > top_n_peaks:
        detected = sorted(detected, key=lambda d: d.intensity, reverse=True)[:top_n_peaks]
        detected.sort(key=lambda d: d.mass)

    detected_dicts = [
        {
            "mass": float(d.mass),
            "intensity": float(d.intensity),
            "index": int(d.index),
            "area": float(d.area),
            "fwhm_da": float(d.fwhm_da),
            "snr": float(d.snr),
            "resolution": float(d.resolution),
            "apex_mass": float(d.apex_mass),
        }
        for d in detected
    ]
    if recalibrate:
        calibrated_peaks, calibration = _apply_lock_mass_calibration(
            detected_dicts, polarity=resolved_polarity
        )
        calibrated_axis = _calibrated_mass_axis(mass_axis, calibration)
        calibrated_detected = [
            replace(
                d,
                mass=float(cp.get("mass", d.mass)),
                apex_mass=float(cp.get("mass", d.apex_mass)),
            )
            for d, cp in zip(detected, calibrated_peaks)
        ]
    else:
        calibrated_peaks = detected_dicts
        calibration = {
            "status": "skipped",
            "reason": "incoming mass axis is already calibrated",
        }
        calibrated_axis = mass_axis
        calibrated_detected = list(detected)
    # Annotate only the strongest N peaks (enumeration is the cost); the rest are
    # kept in the list as detected-but-unassigned. All peaks stay in the PeakList.
    raise_if_cancelled(should_cancel)
    if annotate_top_n is not None and len(calibrated_peaks) > annotate_top_n:
        order = sorted(
            range(len(calibrated_peaks)),
            key=lambda i: float(calibrated_peaks[i].get("intensity", 0.0)),
            reverse=True,
        )
        chosen = sorted(order[:annotate_top_n])
    else:
        chosen = list(range(len(calibrated_peaks)))
    sub_annotated = annotate_peaks(
        [calibrated_peaks[i] for i in chosen],
        polarity=resolved_polarity,
        mass_axis=calibrated_axis,
        spectrum=intensity,
        max_candidates_per_peak=max_candidates_per_peak,
        should_cancel=should_cancel,
    )
    annotated_by_index = dict(zip(chosen, sub_annotated))
    annotated = [
        annotated_by_index.get(i, AnnotatedPeak(peak=dict(calibrated_peaks[i]), candidates=()))
        for i in range(len(calibrated_peaks))
    ]
    peak_list = build_peak_list(calibrated_detected, annotated)

    peaks: list[dict[str, object]] = []
    for entry in annotated:
        peak = dict(entry.peak)
        best = entry.best_candidate
        peaks.append(
            {
                "mass": float(peak.get("mass", 0.0)),
                "intensity": float(peak.get("intensity", 0.0)),
                "index": int(peak.get("index", 0)),
                "formula": best.formula if best is not None else "",
                "ion_label": best.ion_label if best is not None else "",
                "confidence": best.confidence if best is not None else "",
                "mass_error_ppm": (
                    float(best.mass_error_ppm) if best is not None else float("nan")
                ),
                "candidates": tuple(
                    (
                        candidate.ion_label or candidate.formula,
                        candidate.confidence,
                        float(candidate.mass_error_ppm),
                    )
                    for candidate in entry.candidates
                ),
            }
        )
    # Recognise 13C/65Cu/37Cl/81Br satellites of stronger parents and show them as
    # the parent's isotope (e.g. "65Cu") instead of a spurious independent formula.
    peaks = label_isotope_satellites(peaks)
    for peak in peaks:
        if peak.get("isotope_of"):
            peak["ion_label"] = peak.get("satellite_label", peak.get("ion_label", ""))
    peaks.sort(key=lambda entry: entry["intensity"], reverse=True)
    return InteractiveAnnotation(
        mass_axis=calibrated_axis,
        intensity=intensity,
        peaks=peaks,
        calibration=calibration,
        polarity=resolved_polarity,
        peak_list=peak_list,
    )


def choose_annotation_mass_bins(
    mass_range_amu: tuple[float, float],
    *,
    target_bin_width_da: float = 0.005,
    max_bins: int = 600_000,
    min_bins: int = 2_000,
) -> int:
    """Pick the high-resolution total-spectrum bin count for annotation.

    The bin width drives peak-centroid precision, which in turn drives lock-mass
    calibration quality. A wide mass range (e.g. organic [0, 1850] amu) must still
    reach the ~5 mDa target; the cap is set high enough that ranges up to ~3000 amu
    keep target resolution. The total spectrum is a single 1-D array, so even
    ~370k bins costs only a few MB.
    """
    low, high = mass_range_amu
    span = max(float(high) - float(low), target_bin_width_da)
    bins = int(np.ceil(span / target_bin_width_da))
    return int(min(max(bins, min_bins), max_bins))


def build_total_spectrum_summary(
    raw_path: str | Path,
    *,
    n_mass_bins: int | None = None,
    use_sqrt_grid: bool = False,
    should_cancel: CancelCheck | None = None,
) -> TotalSpectrumSummary:
    """Build a high-resolution total spectrum directly from RAW events.

    With ``use_sqrt_grid`` the spectrum is binned on a resolution-adaptive
    sqrt-mass grid (sub-mDa, finer at low mass) so isobaric peaks stay separable;
    otherwise the historical linear grid is used. ``should_cancel`` is polled
    once per streamed chunk; cancellation raises ``AnalysisCancelled``.
    """
    raw_path = Path(raw_path)
    reader = PhiRawReader()
    fields = reader.read_header(raw_path)
    metadata = DatasetMetadata.from_phi_raw(fields)
    metadata.source_path = str(raw_path)
    if metadata.calibration is None:
        raise ValueError(f"No mass calibration found in header: {raw_path}")

    grid = SqrtMassGrid(metadata.mass_range_amu) if use_sqrt_grid else None
    bins = (
        grid.n_bins
        if grid is not None
        else int(n_mass_bins)
        if n_mass_bins is not None
        else choose_annotation_mass_bins(metadata.mass_range_amu)
    )
    builder = SpectrumBuilder(
        calibration=metadata.calibration,
        image_shape=metadata.image_shape,
        mass_range_amu=metadata.mass_range_amu,
        n_mass_bins=bins,
        grid=grid,
    )
    total = np.zeros(builder.n_mass_bins, dtype=np.uint64)
    n_events = 0
    excluded_record_windows = find_phi_frame_trailer_windows(raw_path)
    # Depth-profile DAT/ASC parity established one additional PHI false-ion
    # signature in the marker postlude. Reuse that forensic implementation
    # rather than duplicating its vendor-specific offset/pixel-word rules here.
    from tof_sims_studio.pipeline.depth_profile import (
        _filter_tofdr_display_channels,
        _find_frame_marker_residue_records,
        _tofdr_display_channel_bounds,
    )

    marker_residue_records = _find_frame_marker_residue_records(raw_path)
    excluded_record_windows += tuple(
        (record, record + 1) for record in marker_residue_records
    )
    display_channel_bounds = _tofdr_display_channel_bounds(fields, metadata)
    record_start = 0

    with raw_path.open("rb") as handle:
        handle.seek(HEADER_SIZE)
        carry = bytearray()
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
            ticks, xs, ys = parse_events_numpy(
                data,
                record_start=record_start,
                excluded_record_windows=excluded_record_windows,
            )
            record_start += len(data) // RECORD_SIZE
            ticks, xs, ys = _filter_tofdr_display_channels(
                ticks,
                xs,
                ys,
                display_channel_bounds,
            )
            bin_indices, _, _ = builder.bin_events(ticks, xs, ys)
            if bin_indices.size:
                total += np.bincount(bin_indices, minlength=bins).astype(np.uint64)
                n_events += int(bin_indices.size)

    return TotalSpectrumSummary(
        mass_axis=builder.mass_axis,
        intensity=total,
        metadata=metadata,
        n_events=n_events,
    )


def _parabolic_apex_mass(
    mass_axis: np.ndarray,
    intensity: np.ndarray,
    idx: int,
) -> float:
    """Refine a peak centre to sub-bin precision with a 3-point parabola fit."""
    if idx <= 0 or idx >= intensity.size - 1:
        return float(mass_axis[idx])
    a = float(intensity[idx - 1])
    b = float(intensity[idx])
    c = float(intensity[idx + 1])
    denom = a - 2.0 * b + c
    if denom == 0.0:
        return float(mass_axis[idx])
    delta = 0.5 * (a - c) / denom
    delta = max(min(delta, 1.0), -1.0)
    step = float(mass_axis[idx + 1] - mass_axis[idx])
    return float(mass_axis[idx] + delta * step)


def write_peak_annotation_artifacts(
    package_root: Path,
    peaks: list[dict[str, object]],
    *,
    polarity: str,
    mass_axis: np.ndarray,
    spectrum: np.ndarray,
    source: str,
    max_candidates_per_peak: int = 5,
    canonical_top_n: int | None = None,
    should_cancel: CancelCheck | None = None,
) -> dict[str, object]:
    """Calibrate, annotate, and write report artifacts.

    All ``peaks`` are annotated for the rich annotation tables; ``canonical_top_n``
    (if set) limits the ``_canonical_peaks`` list -- the one that drives the
    per-peak ion images -- to the strongest N, so a rich peak table never forces
    hundreds of ion-image renders.
    """
    calibrated_peaks, calibration = _apply_lock_mass_calibration(peaks, polarity=polarity)
    annotation_mass_axis = _calibrated_mass_axis(mass_axis, calibration)
    annotated = annotate_peaks(
        calibrated_peaks,
        polarity=polarity,
        mass_axis=annotation_mass_axis,
        spectrum=spectrum,
        max_candidates_per_peak=max_candidates_per_peak,
        should_cancel=should_cancel,
    )
    annotated_csv = package_root / "tables/annotated_peaks.csv"
    candidates_csv = package_root / "tables/formula_candidates.csv"
    reference_matches_csv = package_root / "tables/reference_spectrum_matches.csv"
    qc_json = package_root / "qc/peak_annotation.json"
    learning_assets = learning_asset_summary()
    reference_library = reference_library_summary()
    reference_matches = match_reference_spectra(
        annotation_mass_axis,
        spectrum,
        polarity=polarity,
        top_n_matches=5,
    )

    _write_annotated_peaks_csv(annotated_csv, annotated)
    _write_formula_candidates_csv(candidates_csv, annotated)
    _write_reference_spectrum_matches_csv(reference_matches_csv, reference_matches)
    unmatched_peak_count = sum(1 for entry in annotated if entry.best_candidate is None)
    confidence_counts: dict[str, int] = {}
    for entry in annotated:
        best = entry.best_candidate
        if best is not None:
            confidence_counts[best.confidence] = confidence_counts.get(best.confidence, 0) + 1
    qc_json.parent.mkdir(parents=True, exist_ok=True)
    qc_json.write_text(
        _annotation_qc_json(
            annotated,
            mass_axis=annotation_mass_axis,
            source=source,
            polarity=polarity,
            calibration=calibration,
            learning_assets=learning_assets,
            reference_library=reference_library,
            reference_matches=reference_matches,
        ),
        encoding="utf-8",
    )

    canonical_peaks: list[dict[str, object]] = []
    for entry in annotated:
        peak = dict(entry.peak)
        best = entry.best_candidate
        peak["best_formula"] = best.formula if best is not None else ""
        peak["best_ion_label"] = best.ion_label if best is not None else ""
        peak["confidence"] = best.confidence if best is not None else ""
        peak["mass_error_ppm"] = best.mass_error_ppm if best is not None else ""
        canonical_peaks.append(peak)
    # The canonical list drives per-peak ion images; cap it to the strongest N so a
    # rich annotation table does not trigger hundreds of renders.
    if canonical_top_n is not None and len(canonical_peaks) > canonical_top_n:
        canonical_peaks = sorted(
            canonical_peaks,
            key=lambda p: float(p.get("intensity", 0.0) or 0.0),
            reverse=True,
        )[:canonical_top_n]

    return {
        "annotated_peaks": "tables/annotated_peaks.csv",
        "formula_candidates": "tables/formula_candidates.csv",
        "reference_spectrum_matches": "tables/reference_spectrum_matches.csv",
        "peak_annotation_qc": "qc/peak_annotation.json",
        "annotation_source": source,
        "annotated_peak_count": len(annotated),
        "unmatched_peak_count": unmatched_peak_count,
        "annotation_confidence_counts": confidence_counts,
        "tofdr_learning_assets": learning_assets,
        "tofdr_reference_library": reference_library,
        "reference_match_count": len(reference_matches),
        # Unified, lock-mass-calibrated peak list that drives peaks.csv and the
        # ion images so every user-facing artifact uses the same accurate masses.
        # Caller pops this key before the dict reaches the report artifacts.
        "_canonical_peaks": canonical_peaks,
    }


def _write_annotated_peaks_csv(path: Path, annotated: list[AnnotatedPeak]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "peak_rank",
                "mass",
                "uncalibrated_mass",
                "calibrated_mass",
                "centroid_mass",
                "intensity",
                "index",
                "snr",
                "fwhm_da",
                "resolution",
                "area",
                "best_formula",
                "best_ion_label",
                "confidence",
                "score",
                "isotope_score",
                "exact_mass",
                "mass_error_da",
                "mass_error_ppm",
                "candidate_count",
                "source",
                "plausibility",
                "evidence_tags",
            ]
        )
        for rank, entry in enumerate(annotated, start=1):
            peak = entry.peak
            best = entry.best_candidate
            writer.writerow(
                [
                    rank,
                    _float_or_blank(peak.get("mass")),
                    _float_or_blank(peak.get("uncalibrated_mass")),
                    _float_or_blank(peak.get("calibrated_mass")),
                    _float_or_blank(peak.get("centroid_mass", peak.get("mass"))),
                    _float_or_blank(peak.get("intensity")),
                    _int_or_blank(peak.get("index")),
                    _float_or_blank(peak.get("snr")),
                    # Two producers feed this writer: core.analysis.peak_detection
                    # emits "fwhm_da", core.analysis.peak_search emits "fwhm". The
                    # column read only the latter, so every annotated row shipped a
                    # blank width. Accept both, like ui.peak_review_panel does.
                    _float_or_blank(peak.get("fwhm_da", peak.get("fwhm"))),
                    _float_or_blank(peak.get("resolution")),
                    _float_or_blank(peak.get("area")),
                    best.formula if best else "(unmatched)",
                    best.ion_label if best else "(unmatched)",
                    best.confidence if best else "none",
                    best.score if best else "",
                    best.isotope_score if best and best.isotope_score is not None else "",
                    best.exact_mass if best else "",
                    best.mass_error_da if best else "",
                    best.mass_error_ppm if best else "",
                    len(entry.candidates),
                    best.source if best else "unmatched",
                    best.plausibility if best else "",
                    "; ".join(best.evidence_tags) if best else "",
                ]
            )


def _write_formula_candidates_csv(path: Path, annotated: list[AnnotatedPeak]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "peak_rank",
                "candidate_rank",
                "formula",
                "ion_label",
                "confidence",
                "score",
                "source",
                "family",
                "exact_mass",
                "measured_mass",
                "mass_error_da",
                "mass_error_ppm",
                "isotope_score",
                "plausibility",
                "evidence_tags",
                "notes",
            ]
        )
        for peak_rank, entry in enumerate(annotated, start=1):
            for candidate_rank, candidate in enumerate(entry.candidates, start=1):
                writer.writerow(
                    [
                        peak_rank,
                        candidate_rank,
                        candidate.formula,
                        candidate.ion_label,
                        candidate.confidence,
                        candidate.score,
                        candidate.source,
                        candidate.family,
                        candidate.exact_mass,
                        candidate.measured_mass,
                        candidate.mass_error_da,
                        candidate.mass_error_ppm,
                        candidate.isotope_score if candidate.isotope_score is not None else "",
                        candidate.plausibility,
                        "; ".join(candidate.evidence_tags),
                        "; ".join(candidate.notes),
                    ]
                )


def _write_reference_spectrum_matches_csv(
    path: Path,
    matches: tuple[ReferenceSpectrumMatch, ...],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "rank",
                "identifier",
                "comment",
                "score",
                "matched_peak_count",
                "technique",
                "matched_masses",
                "path",
                "structure_path",
            ]
        )
        for rank, match in enumerate(matches, start=1):
            writer.writerow(
                [
                    rank,
                    match.identifier,
                    match.comment,
                    match.score,
                    match.matched_peak_count,
                    match.technique,
                    "; ".join(f"{mass:.5f}" for mass in match.matched_masses),
                    match.path,
                    match.structure_path or "",
                ]
            )


def _annotation_qc_json(
    annotated: list[AnnotatedPeak],
    *,
    mass_axis: np.ndarray,
    source: str,
    polarity: str,
    calibration: dict[str, object],
    learning_assets: dict[str, object],
    reference_library: dict[str, object],
    reference_matches: tuple[ReferenceSpectrumMatch, ...],
) -> str:
    import json

    bin_width = 0.0
    if mass_axis.size >= 2:
        bin_width = float(np.median(np.abs(np.diff(mass_axis))))
    confidence_counts: dict[str, int] = {}
    unmatched = 0
    for entry in annotated:
        best = entry.best_candidate
        if best is None:
            unmatched += 1
            continue
        confidence_counts[best.confidence] = confidence_counts.get(best.confidence, 0) + 1

    payload = {
        "method": "tof_sims_studio_annotation_v2_tofdr_peak_id",
        "source": source,
        "polarity": polarity,
        "mass_calibration": calibration,
        "isotope_table_source": isotope_table_source(),
        "tofdr_learning_assets": learning_assets,
        "tofdr_reference_library": reference_library,
        "reference_spectrum_matches": [match.to_dict() for match in reference_matches],
        "mass_bin_width_da": bin_width,
        "peak_count": len(annotated),
        "unmatched_peak_count": unmatched,
        "confidence_counts": confidence_counts,
        "notes": [
            "Formula assignments are ranked candidates, not definitive identifications.",
            "High confidence requires calibrated mass accuracy and supporting isotope/library evidence.",
            "Peak ID candidates include the bundled PHI TOF-DR fragment mass table plus curated ions and HCNO permutation candidates.",
            "Isotope evidence is estimated from the PHI TOF-DR TraceMetalsElements isotope table when available.",
        ],
    }
    if bin_width > 0.05:
        payload["notes"].append(
            "Mass grid is coarse for formula-grade assignment; candidate confidence is limited."
        )
    if isinstance(calibration, dict) and calibration.get("status") == "applied":
        rms_ppm = calibration.get("rms_residual_ppm")
        if isinstance(rms_ppm, (int, float)) and np.isfinite(rms_ppm):
            payload["notes"].append(
                f"Lock-mass calibration applied (sqrt-mass / flight-time model); "
                f"residual RMS ~{rms_ppm:.1f} ppm over "
                f"{calibration.get('matched_lock_count')} anchor masses."
            )
        excluded = calibration.get("excluded_locks") or []
        if excluded:
            labels = ", ".join(str(entry.get("label")) for entry in excluded)
            payload["notes"].append(
                "Lock masses excluded from the calibration fit as residual outliers "
                f"({labels}); intense peaks can show detector-saturation mass bias, "
                "so their reported mass error is preserved rather than forced to zero."
            )
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


def _apply_lock_mass_calibration(
    peaks: list[dict[str, object]],
    *,
    polarity: str,
    exclude_strong_frac: float = 0.5,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    peak_list = [dict(peak) for peak in peaks]
    pairs, match_excluded = _match_lock_masses(peak_list, polarity=polarity)

    # The few dominant peaks (e.g. the Ga primary-beam monomers) are detector
    # dead-time distorted, so their centroids are biased and they corrupt the
    # lock-mass fit. Drop anchors whose peak is above exclude_strong_frac of the
    # max intensity (every peak is still calibrated against the fit, and the
    # dropped anchors are reported in excluded_locks for provenance). The
    # threshold is self-limiting -- only a handful of peaks can exceed half the
    # maximum -- and we keep them if dropping would starve the anchors (<3).
    intensity_excluded_pairs: list[dict[str, object]] = []
    if exclude_strong_frac is not None and pairs:
        max_intensity = max(
            (float(p.get("intensity", 0.0)) for p in peak_list), default=0.0
        )
        if max_intensity > 0.0:
            ceiling = max_intensity * float(exclude_strong_frac)
            kept = [
                pr for pr in pairs if float(pr.get("peak_intensity", 0.0)) <= ceiling
            ]
            if len(kept) >= 3:
                intensity_excluded_pairs = [
                    pr for pr in pairs if float(pr.get("peak_intensity", 0.0)) > ceiling
                ]
                pairs = kept

    if len(pairs) < 3:
        return peak_list, {
            "status": "not_applied",
            "reason": "fewer_than_three_lock_masses",
            "matched_lock_count": len(pairs),
            "matched_locks": pairs,
            "excluded_locks": _match_excluded_records(match_excluded),
        }

    observed = np.array([pair["observed_mass"] for pair in pairs], dtype=np.float64)
    exact = np.array([pair["exact_mass"] for pair in pairs], dtype=np.float64)

    # TOF physics: flight time t = A*sqrt(m) + B, so for any imperfect header
    # calibration sqrt(m_true) is an *exact* linear function of sqrt(m_observed):
    #   sqrt(m_true) = p * sqrt(m_observed) + q.
    #
    # Robust consensus (RANSAC) over that sqrt-mass model: MAD trimming fails once
    # half the anchors are mismatched -- e.g. inorganic locks (Si, K, Ca, Cl, Ga)
    # grabbing nearby organic peaks ~50-90 mDa away in an organic sample -- which
    # left organic-sample fits stranded at hundreds of ppm. RANSAC keeps the
    # largest set of anchors that agree on one calibration line (within a ppm
    # tolerance that is tight at every mass). Excluded anchors are reported, not
    # hidden, and every peak is still calibrated against the consensus curve.
    excluded_locks: list[dict[str, object]] = []
    consensus = _ransac_sqrt_calibration(observed, exact)
    if consensus is not None:
        slope, intercept, inlier_mask = consensus
        if not bool(np.all(inlier_mask)):
            predicted = (
                np.clip(slope * np.sqrt(np.clip(observed, 0.0, None)) + intercept, 0.0, None) ** 2
            )
            for k, keep_pair in enumerate(inlier_mask):
                if not bool(keep_pair):
                    excluded_locks.append(
                        _lock_residual_record(pairs[k], float(exact[k] - predicted[k]))
                    )
            observed = observed[inlier_mask]
            exact = exact[inlier_mask]
            pairs = [pairs[k] for k in range(len(pairs)) if bool(inlier_mask[k])]
        slope, intercept, residuals = _fit_sqrt_mass_calibration(observed, exact)
    else:
        slope, intercept, residuals = _fit_sqrt_mass_calibration(observed, exact)

    max_abs_residual = float(np.max(np.abs(residuals))) if residuals.size else float("inf")
    rms_residual = float(np.sqrt(np.mean(residuals ** 2))) if residuals.size else float("inf")
    rms_residual_ppm = (
        float(np.sqrt(np.mean((residuals / exact * 1_000_000) ** 2)))
        if residuals.size
        else float("inf")
    )
    # QC. A genuine TOF lock-mass calibration sits at single-to-low-double-digit
    # ppm; a fit with hundreds of ppm RMS means the anchors are mismatched or the
    # header is too nonlinear for a 2-parameter sqrt correction, and the curve, if
    # applied, would corrupt the whole spectrum -- demonstrably *worse* than the
    # raw header calibration. Reject it and fall back to the header instead.
    qc_geometry_failed = (
        not (0.95 <= slope <= 1.05) or abs(intercept) > 0.2 or max_abs_residual > 0.05
    )
    if qc_geometry_failed or rms_residual_ppm > _MAX_CALIBRATION_RMS_PPM:
        return peak_list, {
            "status": "not_applied",
            "reason": (
                "lock_mass_fit_failed_qc"
                if qc_geometry_failed
                else "lock_mass_rms_exceeds_limit"
            ),
            "model": "linear_sqrt_mass",
            "matched_lock_count": len(pairs),
            "sqrt_slope": float(slope),
            "sqrt_intercept": float(intercept),
            "max_abs_residual_da": max_abs_residual,
            "rms_residual_ppm": rms_residual_ppm,
            "matched_locks": pairs,
            "excluded_locks": excluded_locks
            + _match_excluded_records(match_excluded, slope, intercept),
        }

    for peak in peak_list:
        uncalibrated = _peak_mass(peak)
        calibrated = _apply_sqrt_mass_calibration(uncalibrated, slope, intercept)
        peak["uncalibrated_mass"] = uncalibrated
        peak["calibrated_mass"] = calibrated
        peak["centroid_mass"] = calibrated
        peak["mass"] = calibrated

    for pair, residual in zip(pairs, residuals):
        record = _lock_residual_record(pair, float(residual))
        pair["fit_residual_da"] = record["fit_residual_da"]
        pair["fit_residual_ppm"] = record["fit_residual_ppm"]

    excluded_locks = excluded_locks + _match_excluded_records(
        match_excluded, slope, intercept
    )
    # Report the dominant (dead-time-distorted) anchors dropped by intensity, with
    # their residual against the final fit, so the saturation bias stays visible.
    for pair in intensity_excluded_pairs:
        predicted = _apply_sqrt_mass_calibration(
            float(pair["observed_mass"]), slope, intercept
        )
        record = _lock_residual_record(
            pair, float(pair["exact_mass"]) - float(predicted)
        )
        record["reason"] = "dominant_peak_intensity_excluded"
        excluded_locks.append(record)

    return peak_list, {
        "status": "applied",
        "model": "linear_sqrt_mass",
        "sqrt_slope": float(slope),
        "sqrt_intercept": float(intercept),
        "max_abs_residual_da": max_abs_residual,
        "rms_residual_da": rms_residual,
        "rms_residual_ppm": rms_residual_ppm,
        "matched_lock_count": len(pairs),
        "matched_locks": pairs,
        "excluded_lock_count": len(excluded_locks),
        "excluded_locks": excluded_locks,
    }


def _match_excluded_records(
    records: list[dict[str, object]],
    slope: float | None = None,
    intercept: float | None = None,
) -> list[dict[str, object]]:
    """Format coarse-matched-but-fine-rejected anchors as excluded-lock records.

    When the final calibration is known the residual is reported against it (so
    the user sees how far the rejected peak sits from its reference mass); before
    a fit is accepted the raw header error is used.
    """
    out: list[dict[str, object]] = []
    for record in records:
        observed = float(record["observed_mass"])
        exact = float(record["exact_mass"])
        if slope is not None and intercept is not None:
            residual = exact - _apply_sqrt_mass_calibration(observed, slope, intercept)
        else:
            residual = exact - observed
        out.append(
            {
                **record,
                "fit_residual_da": float(residual),
                "fit_residual_ppm": (
                    float(residual / exact * 1_000_000) if exact else 0.0
                ),
            }
        )
    return out


def _lock_residual_record(pair: dict[str, object], residual: float) -> dict[str, object]:
    exact_mass = float(pair["exact_mass"])
    return {
        **pair,
        "fit_residual_da": float(residual),
        "fit_residual_ppm": (
            float(residual / exact_mass * 1_000_000) if exact_mass else 0.0
        ),
    }


def _ransac_sqrt_calibration(
    observed: np.ndarray,
    exact: np.ndarray,
    *,
    ppm_tol: float = 40.0,
    min_inliers: int = 3,
) -> tuple[float, float, np.ndarray] | None:
    """Robust consensus calibration via RANSAC over the sqrt-mass model.

    MAD trimming fails when half the lock anchors are mismatched (e.g. inorganic
    locks grabbing organic peaks in an organic sample). Instead, fit the 2-point
    sqrt model for every anchor pair, count inliers within ``ppm_tol`` (a ppm
    tolerance is tight at every mass, unlike an absolute-Da window), and keep the
    largest consensus set (ties broken by lowest RMS). Returns
    ``(slope, intercept, inlier_mask)`` of the best consensus, or ``None``.
    """
    obs = np.asarray(observed, dtype=np.float64)
    exa = np.asarray(exact, dtype=np.float64)
    n = obs.size
    if n < 2 or n != exa.size:
        return None
    best: tuple[tuple[int, float], float, float, np.ndarray] | None = None
    for i, j in itertools.combinations(range(n), 2):
        try:
            slope, intercept, _ = _fit_sqrt_mass_calibration(obs[[i, j]], exa[[i, j]])
        except (np.linalg.LinAlgError, ValueError):
            continue
        if not np.isfinite(slope) or not (0.95 <= slope <= 1.05):
            continue
        predicted = np.clip(slope * np.sqrt(np.clip(obs, 0.0, None)) + intercept, 0.0, None) ** 2
        with np.errstate(divide="ignore", invalid="ignore"):
            ppm = np.where(exa > 0.0, np.abs((predicted - exa) / exa) * 1.0e6, np.inf)
        mask = ppm <= ppm_tol
        if int(mask.sum()) < 2:
            continue
        fit_slope, fit_intercept, residuals = _fit_sqrt_mass_calibration(obs[mask], exa[mask])
        rms = float(np.sqrt(np.mean((residuals / exa[mask] * 1.0e6) ** 2)))
        key = (int(mask.sum()), -rms)
        if best is None or key > best[0]:
            best = (key, fit_slope, fit_intercept, mask)
    if best is None or int(best[3].sum()) < min_inliers:
        return None
    return best[1], best[2], best[3]


def _fit_sqrt_mass_calibration(
    observed: np.ndarray,
    exact: np.ndarray,
) -> tuple[float, float, np.ndarray]:
    """Fit sqrt(m_exact) = slope * sqrt(m_observed) + intercept.

    Returns (slope, intercept, residuals_in_da) where residuals are evaluated in
    real mass units so the QC thresholds stay physically meaningful.
    """
    sqrt_observed = np.sqrt(np.clip(observed, 0.0, None))
    sqrt_exact = np.sqrt(np.clip(exact, 0.0, None))
    slope, intercept = np.polyfit(sqrt_observed, sqrt_exact, 1)
    predicted_mass = np.clip(slope * sqrt_observed + intercept, 0.0, None) ** 2
    residuals = exact - predicted_mass
    return float(slope), float(intercept), residuals


def _apply_sqrt_mass_calibration(mass: float, slope: float, intercept: float) -> float:
    root = slope * np.sqrt(max(float(mass), 0.0)) + intercept
    return float(max(root, 0.0) ** 2)


def _calibrated_mass_axis(
    mass_axis: np.ndarray,
    calibration: dict[str, object],
) -> np.ndarray:
    axis = np.asarray(mass_axis, dtype=np.float64)
    if calibration.get("status") != "applied":
        return axis
    try:
        slope = float(calibration["sqrt_slope"])
        intercept = float(calibration["sqrt_intercept"])
    except (KeyError, TypeError, ValueError):
        return axis
    root = np.clip(slope * np.sqrt(np.clip(axis, 0.0, None)) + intercept, 0.0, None)
    return root ** 2


def _associate_locks(
    peaks: list[dict[str, object]],
    locks: list[dict[str, object]],
    *,
    predict_observed,
    window_fn,
    min_intensity_frac: float,
) -> list[dict[str, object]]:
    """Pair each reference species to the spectrum peak CLOSEST to its predicted
    observed position, within ``window_fn(exact_mass)``.

    Closest pairings win and each peak/lock is used at most once. Choosing the
    nearest peak -- rather than the strongest peak in a wide window -- is the key
    TOF-DR behaviour that avoids isobaric grabs (e.g. a C2H3 lock at 27.02 grabbing
    the stronger Al peak at 26.98 one bin over)."""
    if not peaks:
        return []
    max_intensity = max((float(p.get("intensity", 0.0)) for p in peaks), default=0.0)
    floor = max_intensity * float(min_intensity_frac)
    peak_rows = [
        (_peak_mass(p), float(p.get("intensity", 0.0)), int(p.get("index", i)), i)
        for i, p in enumerate(peaks)
    ]
    candidates: list[tuple[float, int, int, dict[str, object]]] = []
    for li, lock in enumerate(locks):
        exact = float(lock["exact_mass"])
        target = float(predict_observed(exact))
        window = float(window_fn(exact))
        for pmass, pint, pidx, pi in peak_rows:
            if pint < floor:
                continue
            delta = pmass - target
            if abs(delta) > window:
                continue
            pair = {
                "label": lock["label"],
                "exact_mass": exact,
                "observed_mass": pmass,
                "uncorrected_error_da": pmass - exact,
                "peak_index": pidx,
                "peak_intensity": pint,
            }
            # Closeness to the predicted position dominates; lock priority only
            # breaks near-ties between two equally close peaks.
            rank = abs(delta) + float(lock["priority"]) * 1.0e-4
            candidates.append((rank, li, pi, pair))
    candidates.sort(key=lambda item: item[0])
    used_peaks: set[int] = set()
    used_locks: set[int] = set()
    pairs: list[dict[str, object]] = []
    for _, li, pi, pair in candidates:
        if li in used_locks or pi in used_peaks:
            continue
        used_locks.add(li)
        used_peaks.add(pi)
        pairs.append(pair)
    pairs.sort(key=lambda pair: float(pair["exact_mass"]))
    return pairs


def _match_lock_masses(
    peaks: list[dict[str, object]],
    *,
    polarity: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """TOF-DR-style two-pass lock-mass association.

    Pass 1 (coarse) pairs each reference species to the nearest sufficiently
    intense peak in a moderate window and fits a rough sqrt-mass calibration.
    Pass 2 (fine) predicts where each species *should* appear under that coarse
    calibration and re-matches inside a tight window -- the TOF-DR "bracket the
    reference peak, avoid isobaric interference" step. This stops a low-mass lock
    grabbing an isobar one bin over, which previously produced hundreds-of-ppm
    fits that silently corrupted whole spectra.
    """
    locks = _lock_mass_table(polarity)
    if len(peaks) < 3:
        return [], []
    coarse = _associate_locks(
        peaks,
        locks,
        predict_observed=lambda exact: exact,
        window_fn=lambda exact: max(0.05, exact * 0.004),
        min_intensity_frac=0.002,
    )
    if len(coarse) < 3:
        return coarse, []
    # Robust coarse fit. In an organic sample every inorganic lock grabs a nearby
    # organic peak, so ~half the coarse matches are spurious -- MAD trimming fails
    # at that outlier fraction (the median sits between the two clusters). RANSAC
    # keeps the largest set of anchors that agree on one sqrt-mass line (the
    # hydrocarbon consensus), so the curve used to predict fine-match positions is
    # not corrupted. MAD trimming remains the fallback when RANSAC finds no
    # consensus (e.g. very few, already-clean anchors).
    obs = np.array([p["observed_mass"] for p in coarse], dtype=np.float64)
    exact = np.array([p["exact_mass"] for p in coarse], dtype=np.float64)
    slope = intercept = None
    consensus = _ransac_sqrt_calibration(obs, exact, ppm_tol=60.0)
    if consensus is not None:
        slope, intercept, _inliers = consensus
    else:
        for _ in range(4):
            if obs.size < 3:
                break
            try:
                slope, intercept, residuals = _fit_sqrt_mass_calibration(obs, exact)
            except (np.linalg.LinAlgError, ValueError):
                return coarse, []
            if not np.isfinite(slope) or slope <= 0:
                return coarse, []
            mad = float(np.median(np.abs(residuals - np.median(residuals))))
            threshold = max(3.0 * 1.4826 * mad, 0.004)
            keep = np.abs(residuals) <= threshold
            if bool(np.all(keep)) or int(np.count_nonzero(keep)) < 3:
                break
            obs, exact = obs[keep], exact[keep]
    if slope is None:
        return coarse, []

    def predict_observed(exact_mass: float) -> float:
        root = (np.sqrt(max(exact_mass, 0.0)) - intercept) / slope
        return float(max(root, 0.0) ** 2)

    fine = _associate_locks(
        peaks,
        locks,
        predict_observed=predict_observed,
        window_fn=lambda exact: max(0.012, exact * 0.00015),
        min_intensity_frac=0.002,
    )
    matched = fine if len(fine) >= 3 else coarse
    matched_labels = {pair["label"] for pair in matched}
    # Reference species that were associated in the coarse pass but dropped by the
    # tight fine pass (a biased/isobaric peak that does not fit the consensus
    # curve). Reported as excluded locks so the rejection stays visible for QC.
    rejected = [
        {**pair, "reason": "excluded_by_mass_deviation"}
        for pair in coarse
        if pair["label"] not in matched_labels
    ]
    return matched, rejected


def _lock_mass_table(polarity: str) -> list[dict[str, object]]:
    common = [
        ("12C", 12.0, 0.06),
        ("14N", formula_mass("N"), 0.05),
        ("16O", formula_mass("O"), 0.05),
        ("23Na", formula_mass("Na"), 0.05),
        ("27Al", formula_mass("Al"), 0.00),
        ("28Si", formula_mass("Si"), 0.05),
        ("29Si", 28.97650, 0.08),
        ("30Si", 29.97377, 0.08),
        ("39K", formula_mass("K"), 0.05),
        ("40Ca", formula_mass("Ca"), 0.08),
        ("69Ga", formula_mass("Ga"), 0.00),
        ("71Ga", 70.92470, 0.00),
        ("115In", formula_mass("In"), 0.02),
        ("69Ga2", 137.851147, 0.00),
        ("69Ga71Ga", 139.8502735, 0.00),
        ("71Ga2", 141.8494, 0.00),
    ]
    # Negative-ion anchors: halides/heteroatoms plus the dominant organic anions
    # (CH-, C2-, C2H-, CN-, C3-, C4H-) so organic spectra calibrate across the low
    # and mid mass range in negative polarity, where there are no metal cations.
    negative_extra = [
        ("CH", formula_mass("CH"), 0.06),
        ("OH", formula_mass("OH"), 0.06),
        ("C2", formula_mass("C2"), 0.06),
        ("C2H", formula_mass("C2H"), 0.06),
        ("CN", formula_mass("CN"), 0.05),
        ("C3", formula_mass("C3"), 0.07),
        ("C4H", formula_mass("C4H"), 0.06),
        ("19F", formula_mass("F"), 0.05),
        ("35Cl", formula_mass("Cl"), 0.05),
        ("37Cl", 36.96590, 0.05),
        ("31P", formula_mass("P"), 0.05),
        ("32S", formula_mass("S"), 0.05),
    ]
    # Organic / silicone (PDMS) positive-ion calibration anchors. They span the
    # mid/high mass range the inorganic anchors miss, so organic samples calibrate
    # across the whole spectrum instead of extrapolating from a few low-mass metal
    # peaks. PDMS ions are ubiquitous in TOF-SIMS and have no inorganic isobars at
    # their exact masses.
    positive_extra = [
        ("CH3", formula_mass("CH3"), 0.06),                # ~15.023
        ("C2H3", formula_mass("C2H3"), 0.05),              # ~27.023
        ("C3H5", formula_mass("C3H5"), 0.05),              # ~41.039
        ("C4H7", formula_mass("C4H7"), 0.05),              # ~55.054
        ("C5H9", formula_mass("C5H9"), 0.06),              # ~69.070
        ("C3H9Si", formula_mass("C3H9Si"), 0.04),          # PDMS, ~73.047
        ("C7H7", formula_mass("C7H7"), 0.05),              # tropylium, ~91.054
        ("C5H15OSi2", formula_mass("C5H15OSi2"), 0.04),    # PDMS, ~147.066
        ("C5H15O3Si3", formula_mass("C5H15O3Si3"), 0.04),  # PDMS, ~207.033
    ]
    if str(polarity).lower().startswith("neg"):
        rows = common + negative_extra
    else:
        rows = common + positive_extra
    # These are NEUTRAL monoisotopic masses, deliberately, even though the peaks
    # being anchored are singly charged ions. Physically an ion is lighter (cation)
    # or heavier (anion) by one electron, 0.549 mDa -- 46 ppm at m/z 12. Applying
    # that correction here was measured against three vendor-calibrated TOF-DR
    # exports (two negative, one positive) and made agreement *worse* by 3.7-4.6 ppm
    # median in every one: TOF-DR's own calibrated axis places peaks at neutral
    # masses in both polarities. Anchors and the candidate table in
    # ``rank_formula_candidates`` therefore share that convention, which keeps every
    # reported ppm error self-consistent and comparable with the instrument.
    # See ``ion_mass_from_neutral_mass`` before changing this.
    return [
        {"label": label, "exact_mass": exact_mass, "priority": priority}
        for label, exact_mass, priority in rows
    ]


def _peak_mass(peak: dict[str, object]) -> float:
    value = peak.get("centroid_mass", peak.get("mass"))
    if value is None:
        raise ValueError(f"Peak has no mass field: {peak!r}")
    return float(value)


def _float_or_blank(value: object) -> float | str:
    if value is None:
        return ""
    try:
        return float(value)
    except (TypeError, ValueError):
        return ""


def _int_or_blank(value: object) -> int | str:
    if value is None:
        return ""
    try:
        return int(value)
    except (TypeError, ValueError):
        return ""
