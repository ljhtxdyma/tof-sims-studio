"""Export a captured spectrum/peak revision without rerunning analysis."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import platform
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from tof_sims_studio.core.cancellation import AnalysisCancelled, CancelCheck, raise_if_cancelled
from tof_sims_studio.pipeline.auto_analyze import (
    AutoAnalysisResult,
    ReportProgress,
    _ensure_output_root_chain_safe,
    _phase_progress,
    _report_progress,
    _reserve_next_package_root,
    _validate_supported_qc,
)
from tof_sims_studio.pipeline.figures import write_spectrum_figure
from tof_sims_studio.pipeline.manual_calibration import fit_from_calibration
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.qc import run_phi_raw_qc
from tof_sims_studio.reporting import (
    export_static_report_pdf,
    export_static_report_pptx,
    render_html_report,
)
from tof_sims_studio.results import PackageStatus, Provenance, ResultPackage, ResultPackageWriter
from tof_sims_studio.results.naming import report_package_name

_PIPELINE_VERSION = "manual_calibrated_spectrum_v1"
_SCOPE = "Current manually calibrated spectrum and candidate evidence."
_LIMITATION = "Images, depth profiles and multivariate results are outside this export."
_REVIEWED_PIPELINE_VERSION = "reviewed_peak_spectrum_v1"
_REVIEWED_SCOPE = "Current spectrum and curated peak list with retained candidate evidence."


def _json_safe(value: Any) -> Any:
    """Keep missing numeric evidence JSON-null, never a non-standard NaN token."""
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Path):
        return str(value)
    return value


def _write_rows(path: Path, rows: list[dict], *, should_cancel: CancelCheck | None) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields or ["no_rows"])
        writer.writeheader()
        for index, row in enumerate(rows):
            if index % 1024 == 0:
                raise_if_cancelled(should_cancel)
            writer.writerow({
                k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                for k, v in row.items()
            })


def _source_hash(
    path: Path, should_cancel: CancelCheck | None, progress_cb: ReportProgress | None = None,
) -> str:
    hasher = hashlib.sha256()
    size = path.stat().st_size if progress_cb is not None else 0
    processed = 0
    _report_progress(progress_cb, 0.06, "report.source_hash")
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1_048_576), b""):
            raise_if_cancelled(should_cancel)
            hasher.update(chunk)
            processed += len(chunk)
            if size:
                _report_progress(progress_cb, 0.06 + 0.06 * min(processed / size, 1), "report.source_hash")
    _report_progress(progress_cb, 0.12, "report.source_hash")
    return hasher.hexdigest()


def run_calibrated_report(
    raw_path: str | Path,
    *,
    annotation: InteractiveAnnotation,
    output_root: str | Path,
    should_cancel: CancelCheck | None = None,
    operation_history: Sequence[Mapping[str, Any]] = (),
    progress_cb: ReportProgress | None = None,
) -> AutoAnalysisResult:
    """Package the supplied manual revision, preserving its spectrum and evidence.

    The caller captures one annotation/history revision before scheduling. This
    function does not fit, detect peaks, rank candidates, or infer spatial data.
    A completed manifest is written only after the final cancellation checkpoint.
    """
    return _run_spectrum_report(
        raw_path, annotation=annotation, output_root=output_root,
        should_cancel=should_cancel, operation_history=operation_history, reviewed=False,
        progress_cb=progress_cb,
    )


def run_reviewed_report(
    raw_path: str | Path,
    *,
    annotation: InteractiveAnnotation,
    output_root: str | Path,
    should_cancel: CancelCheck | None = None,
    operation_history: Sequence[Mapping[str, Any]] = (),
    progress_cb: ReportProgress | None = None,
) -> AutoAnalysisResult:
    """Export the caller's captured authoritative PeakList and unchanged samples.

    Automatic/manual applied calibrations and saved unrefitted axes are accepted.
    No fit, detector, annotation, or integration is rerun. The caller must capture
    annotation and history together before scheduling; ``annotation.peaks`` is
    retained separately as the original detector/annotation evidence, never used
    to replace the curated list, including when every peak has been deleted.
    """
    return _run_spectrum_report(
        raw_path, annotation=annotation, output_root=output_root,
        should_cancel=should_cancel, operation_history=operation_history, reviewed=True,
        progress_cb=progress_cb,
    )


def _run_spectrum_report(
    raw_path: str | Path,
    *,
    annotation: InteractiveAnnotation,
    output_root: str | Path,
    should_cancel: CancelCheck | None,
    operation_history: Sequence[Mapping[str, Any]],
    reviewed: bool,
    progress_cb: ReportProgress | None = None,
) -> AutoAnalysisResult:
    raise_if_cancelled(should_cancel)
    raw_path, output_root = Path(raw_path), Path(output_root)
    _ensure_output_root_chain_safe(output_root)
    calibration = annotation.calibration
    manual = calibration.get("status") == "applied" and calibration.get("source") == "manual"
    if not reviewed and not manual:
        raise ValueError("A current applied manual calibration is required")
    if reviewed and calibration.get("status") not in {"applied", "not_applied", "skipped"}:
        raise ValueError("A saved applied, not_applied or skipped calibration state is required")
    if reviewed and annotation.peak_list is None:
        raise ValueError("A current authoritative peak list is required for a reviewed report")
    fit_from_calibration(calibration)
    recorded_source = calibration.get("provenance", {}).get("source")
    if manual and (not recorded_source or Path(recorded_source).resolve() != raw_path.resolve()):
        raise ValueError("Manual calibration source does not match the report input")
    if reviewed and recorded_source and Path(recorded_source).resolve() != raw_path.resolve():
        raise ValueError("Calibration source does not match the report input")
    if manual and len(calibration.get("matched_locks", [])) < 2:
        raise ValueError("Manual calibration anchor evidence is incomplete")
    mass = np.asarray(annotation.mass_axis)
    intensity = np.asarray(annotation.intensity)
    if (mass.ndim != 1 or mass.size < 2 or intensity.shape != mass.shape
            or not np.isfinite(mass).all() or not np.isfinite(intensity).all()
            or np.any(mass < 0) or np.any(np.diff(mass) <= 0) or np.any(intensity < 0)):
        raise ValueError("A finite increasing mass axis and matching nonnegative spectrum are required")
    _report_progress(progress_cb, 0.02, "report.qc")
    qc = run_phi_raw_qc(raw_path)
    _validate_supported_qc(qc)
    source_hash = _source_hash(raw_path, should_cancel, progress_cb)
    raise_if_cancelled(should_cancel)

    pipeline_version = _REVIEWED_PIPELINE_VERSION if reviewed else _PIPELINE_VERSION
    scope = _REVIEWED_SCOPE if reviewed else _SCOPE
    prefix = "reviewed" if reviewed else "manual"
    package_root = _reserve_next_package_root(output_root / report_package_name(raw_path.stem, prefix=prefix))
    package = ResultPackage.create(
        root=package_root, project_name=raw_path.stem, input_files=[raw_path],
        data_type=qc.data_type, pipeline_version=pipeline_version,
    )
    writer = ResultPackageWriter(package)
    writer.initialize()
    _report_progress(progress_cb, 0.14, "report.preparing")
    calibration = _json_safe(calibration)
    history = _json_safe(list(operation_history))
    annotation_rows = _json_safe(annotation.peaks)
    peak_list = (
        _json_safe(annotation.peak_list.to_dict()) if annotation.peak_list is not None
        else {"schema_version": 1, "peaks": annotation_rows}
    )
    peaks = peak_list["peaks"]
    current_rows = peaks if reviewed else annotation_rows
    axis_evidence = {
        "saved_calibration_status": calibration["status"],
        "lock_mass_calibration_applied": calibration["status"] == "applied",
        "calibration_applied_during_report": False,
        "description": (
            "Saved calibrated mass axis preserved; no calibration performed during export."
            if calibration["status"] == "applied" else
            "No lock-mass calibration applied in the captured annotation; saved input axis preserved."
        ),
        "reason": calibration.get("reason"),
    }
    review_evidence = {
        "peak_table_source": "current_reviewed_peak_list",
        "peak_count": len(peaks),
        "original_detected_peak_count": len(annotation_rows),
        "review_markers": "Per-peak provenance, status and locked fields are preserved; not every peak is manually verified.",
        "candidate_evidence": "Retained automatic candidates are distinct from the current manual assignment and confidence.",
        "original_detected_evidence": "tables/original_detected_annotation.json",
        "operation_history": "metadata/operation_history.json",
        "mass_axis": axis_evidence,
    }
    unmatched = sum(not row.get("formula") for row in peaks)
    candidate_rows = [
        {"peak_id": peak.get("peak_id", index + 1), "mass": peak.get("mass"),
         "candidate_rank": rank, "ion_label": candidate[0],
         "confidence": candidate[1], "mass_error_ppm": candidate[2]}
        for index, peak in enumerate(peaks)
        for rank, candidate in enumerate(peak.get("candidates", []), start=1)
    ]
    parameters = {
        "method": scope, "scope": ("current_reviewed_spectrum_evidence" if reviewed
                                   else "manually_calibrated_spectrum_evidence"),
        "source_file": str(raw_path), "source_sha256": source_hash,
        "polarity": annotation.polarity, "mass_calibration": calibration,
        "operation_history": history, "counts_resampled": False,
        "analysis_rerun": False, "limitations": [_LIMITATION],
    }
    if reviewed:
        parameters.update({"peak_table_source": "current_reviewed_peak_list",
                           "mass_axis": axis_evidence, "peak_review": review_evidence})
    writer.write_parameters(parameters)
    writer.write_json("metadata/calibration.json", calibration)
    writer.write_json("metadata/operation_history.json", history)
    writer.write_json("tables/peak_list.json", peak_list)
    writer.write_json("tables/annotation.json", {
        "peaks": current_rows, "calibration": calibration, "polarity": annotation.polarity,
        **({"peak_table_source": "current_reviewed_peak_list"} if reviewed else {}),
    })
    if reviewed:
        writer.write_json("metadata/peak_review.json", review_evidence)
        writer.write_json("tables/original_detected_annotation.json", {
            "peaks": annotation_rows, "calibration": calibration, "polarity": annotation.polarity,
            "peak_table_source": "original_automatic_detection_and_annotation",
            "limitation": "Before manual peak edits; may include deleted peaks and omit manually added peaks.",
        })
        _write_rows(package_root / "tables/original_detected_annotation.csv", annotation_rows,
                    should_cancel=should_cancel)
    _write_rows(package_root / "tables/peaks.csv", peaks, should_cancel=should_cancel)
    _write_rows(package_root / "tables/annotated_peaks.csv", current_rows, should_cancel=should_cancel)
    _write_rows(package_root / "tables/formula_candidates.csv", candidate_rows, should_cancel=should_cancel)
    _write_rows(package_root / "tables/calibration_anchors.csv", calibration.get("matched_locks", []),
                should_cancel=should_cancel)
    _report_progress(progress_cb, 0.20, "report.spectrum")
    spectrum_progress = _phase_progress(progress_cb, 0.20, 0.65, "report.spectrum")
    with (package_root / "tables/total_spectrum.csv").open("w", encoding="utf-8", newline="") as handle:
        table = csv.writer(handle)
        table.writerow(["mass", "intensity"])
        for start in range(0, mass.size, 4096):
            raise_if_cancelled(should_cancel)
            table.writerows(zip(mass[start:start + 4096], intensity[start:start + 4096]))
            if spectrum_progress is not None:
                spectrum_progress(min(start + 4096, mass.size) / mass.size)
    annotation_qc = {
        "source": str(raw_path), "source_sha256": source_hash,
        "method": scope, "mass_calibration": calibration,
        "peak_count": len(peaks), "unmatched_peak_count": unmatched,
        "operation_history": history, "polarity": annotation.polarity,
    }
    if reviewed:
        annotation_qc.update({"peak_table_source": "current_reviewed_peak_list",
                              "original_detected_peak_count": len(annotation_rows),
                              "mass_axis": axis_evidence, "peak_review": review_evidence})
    qc_summary = {**qc.to_dict(), "annotation": annotation_qc}
    writer.write_json("qc/peak_annotation.json", annotation_qc)
    writer.write_json("qc/qc_summary.json", qc_summary)
    _report_progress(progress_cb, 0.82, "report.provenance")
    writer.write_provenance(Provenance(
        parser="phi_raw_v1", input_file_hash=source_hash,
        kernels={"report": pipeline_version, "calibration": (
            "saved_manual_sqrt_mass_fit" if manual else
            "saved_sqrt_mass_fit" if calibration["status"] == "applied" else
            "saved_input_axis_no_lock_mass_fit_applied")},
        runtime={"python": platform.python_version(), "platform": platform.platform(),
                 "mass_calibration": calibration, "operation_history": history},
    ))
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.85, "report.figures")
    write_spectrum_figure(mass, intensity, package_root / "figures/overview/total_spectrum.png",
                          title=("Current reviewed total spectrum" if reviewed
                                 else "Current manually calibrated total spectrum"))
    artifacts = {
        "total_spectrum": "figures/overview/total_spectrum.png", "peaks": "tables/peaks.csv",
        "annotated_peaks": "tables/annotated_peaks.csv", "formula_candidates": "tables/formula_candidates.csv",
        "peak_annotation_qc": "qc/peak_annotation.json", "annotated_peak_count": len(peaks),
        "unmatched_peak_count": unmatched,
    }
    if reviewed:
        artifacts.update({"peak_list": "tables/peak_list.json", "peak_review": "metadata/peak_review.json",
                          "original_detected_annotation": "tables/original_detected_annotation.json"})
    warnings = [{"level": "warning", "message": scope},
                {"level": "warning", "message": _LIMITATION}]
    if reviewed:
        warnings.append({"level": "warning", "message": axis_evidence["description"]})
    warnings.extend({"level": "warning", "message": str(warning)} for warning in qc.warnings)
    warnings.extend({"level": "warning", "message": str(warning)}
                    for warning in calibration.get("warnings", []))
    status = PackageStatus.COMPLETED_WITH_WARNINGS
    # Keep summaries legible; the package manifest retains the full evidence.
    display_manifest = {
        "input_files": [raw_path.name], "pipeline_version": pipeline_version,
        "status": status.value, "anchors": len(calibration.get("matched_locks", [])),
        "sqrt_slope": calibration.get("sqrt_slope"), "sqrt_intercept": calibration.get("sqrt_intercept"),
        "rms_residual_ppm": calibration.get("rms_residual_ppm"),
        "evidence": "metadata/calibration.json; tables/calibration_anchors.csv",
        "created_at": package.created_at, "software_version": package.software_version,
    }
    if reviewed:
        display_manifest.update({"calibration_status": calibration["status"],
                                 "peak_table": "Current curated PeakList (not re-detected)",
                                 "evidence": "metadata/peak_review.json; metadata/calibration.json"})
        if calibration["status"] != "applied":
            # Rejected fit parameters remain in the calibration evidence only.
            for key in ("sqrt_slope", "sqrt_intercept", "rms_residual_ppm"):
                display_manifest.pop(key)
    title = f"{raw_path.stem}: {'reviewed peaks' if reviewed else 'manual calibration'}"
    for extension, exporter in (("pdf", export_static_report_pdf), ("pptx", export_static_report_pptx)):
        raise_if_cancelled(should_cancel)
        _report_progress(progress_cb, 0.90 if extension == "pdf" else 0.94, f"report.{extension}")
        export_manifest, export_warnings = display_manifest, warnings
        if extension == "pptx":
            # The shared exporter uses a large slide-body font. Keep its
            # summary bounded; complete values and warning codes remain in
            # the linked package evidence, HTML and PDF.
            if reviewed:
                export_manifest = {
                    "Current peaks": len(peaks), "Calibration": calibration["status"],
                    "Evidence": "metadata/peak_review.json",
                }
                export_warnings = [
                    {"message": "Current curated spectrum evidence; no analysis rerun."},
                    {"message": axis_evidence["description"]},
                    {"message": "See warnings.json for complete limitations."},
                ]
            else:
                export_manifest = {
                    "Anchors": len(calibration["matched_locks"]),
                    "Fit": "a={:.8g}, b={:.8g}".format(
                        calibration["sqrt_slope"], calibration["sqrt_intercept"],
                    ),
                    "Evidence": "metadata/calibration.json",
                }
                export_warnings = [
                    {"message": "Manual spectrum evidence only."},
                    {"message": "See warnings.json for all fit limitations."},
                ]
        try:
            exporter(package_root / f"report.{extension}", title=title, manifest=export_manifest,
                     artifacts=artifacts, warnings=export_warnings, package_root=package_root)
        except AnalysisCancelled:
            raise
        except Exception as exc:
            warnings.append({"level": "warning", "message": f"{extension.upper()} export skipped: {exc}"})
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.97, "report.html")
    render_html_report(package_root / package.report, title=title, manifest=display_manifest,
                       qc_summary=qc_summary, artifacts=artifacts, warnings=warnings)
    writer.write_warnings(warnings)
    raise_if_cancelled(should_cancel)
    writer.write_json("manifest.json", {
        **package.manifest_dict(status), "method": scope, "artifacts": artifacts,
        "source_sha256": source_hash, "mass_calibration": calibration,
        "operation_history": history, "evidence": {
            "calibration": "metadata/calibration.json", "anchors": "tables/calibration_anchors.csv",
            "history": "metadata/operation_history.json", "peak_list": "tables/peak_list.json",
            "spectrum": "tables/total_spectrum.csv", "parameters": "parameters.json",
            **({"peak_review": "metadata/peak_review.json",
                "original_detected_annotation": "tables/original_detected_annotation.json"}
               if reviewed else {}),
        },
    })
    return AutoAnalysisResult(package=package, status=status, warnings=warnings)
