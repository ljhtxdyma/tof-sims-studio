"""Automated unattended PHI RAW analysis pipeline."""
from __future__ import annotations

import csv
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import platform
import sys
import tempfile

import numpy as np

from tof_sims_studio.core.analysis.clustering import run_kmeans
from tof_sims_studio.core.analysis.pca import run_pca
from tof_sims_studio.core.analysis.peak_search import find_peaks
from tof_sims_studio.core.cancellation import (
    AnalysisCancelled,
    CancelCheck,
    cancellable_progress,
    raise_if_cancelled,
)
from tof_sims_studio.core.data_model import (
    POLARITY_FALLBACK,
    polarity_from_phi_fields,
)
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.io.raw_test_info import write_raw_test_info_artifacts
from tof_sims_studio.core.peaklist import peak_window_from_mapping
from tof_sims_studio.validation.module_gate import require_modules_approved_for_new_pipeline
from tof_sims_studio.validation import compare_result_package_to_reference
from tof_sims_studio.pipeline.figures import write_image_figure, write_spectrum_figure
from tof_sims_studio.pipeline.depth_profile import (
    summarize_depth_profile,
    write_depth_profile_artifacts,
)
from tof_sims_studio.core.analysis.peak_detection import detect_peaks
from tof_sims_studio.pipeline.peak_annotation import (
    build_total_spectrum_summary,
    write_peak_annotation_artifacts,
)
from tof_sims_studio.pipeline.depth_images import integrate_depth_images
from tof_sims_studio.pipeline.multivariate import (
    MAX_IMAGE_VALUES,
    MAX_INPUT_VALUES,
    validate_multivariate_input,
)
from tof_sims_studio.pipeline.report_volume import (
    build_report_ion_volume,
    load_report_calibration,
    report_volume_warnings,
)
from tof_sims_studio.qc import run_phi_raw_qc
from tof_sims_studio.reporting import (
    export_static_report_pdf,
    export_static_report_pptx,
    render_html_report,
)
from tof_sims_studio.results import PackageStatus, Provenance, ResultPackage, ResultPackageWriter
from tof_sims_studio.results.naming import report_package_name


_AUTO_ANALYZE_PIPELINE_VERSION = "auto_default_v1"
_DEFAULT_PCA_COMPONENTS = 3
_DEFAULT_KMEANS_CLUSTERS = 5
_PEAK_DETECTION_METHOD = "scipy_find_peaks"
# Peaks annotated for the report tables. Bounded so wide-range organic samples
# (thousands of peaks) stay tractable; ion images stay limited to top_n_peaks.
_REPORT_ANNOTATION_CAP = 150
_ANNOTATION_METHOD = "tof_sims_studio_annotation_v2_tofdr_peak_id"

# Fixed milestones and completed work within each phase, not elapsed time.
ReportProgress = Callable[[float, str], None]


def _report_progress(callback: ReportProgress | None, fraction: float, stage: str) -> None:
    if callback is not None:
        callback(float(fraction), stage)


def _phase_progress(
    callback: ReportProgress | None, start: float, stop: float, stage: str,
) -> Callable[[float], None] | None:
    if callback is None:
        return None

    def forward(fraction: float) -> None:
        _report_progress(callback, start + (stop - start) * max(0.0, min(1.0, fraction)), stage)

    return forward


@dataclass(frozen=True)
class AutoAnalysisResult:
    package: ResultPackage
    status: PackageStatus
    warnings: list[dict[str, str]]


def run_auto_analysis(
    raw_path: str | Path,
    *,
    output_root: str | Path,
    n_mass_bins: int = 500,
    top_n_peaks: int = 10,
    reference_root: str | Path | None = None,
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> AutoAnalysisResult:
    """Run an unattended analysis pipeline on a PHI RAW file.

    ``should_cancel`` is polled between pipeline stages and inside the long
    streaming/annotation passes; cancellation raises ``AnalysisCancelled`` so a
    partial package is never reported as completed.
    """
    raw_path = Path(raw_path)
    output_root = Path(output_root)
    require_modules_approved_for_new_pipeline(("event_parser", "spectrum_builder"))
    _ensure_output_root_chain_safe(output_root)

    _report_progress(progress_cb, 0.02, "report.qc")
    qc = run_phi_raw_qc(raw_path)
    _validate_supported_qc(qc)
    raise_if_cancelled(should_cancel)
    package_root = _reserve_next_package_root(
        output_root / report_package_name(raw_path.stem, prefix="analysis")
    )

    package = ResultPackage.create(
        root=package_root,
        project_name=raw_path.stem,
        input_files=[raw_path],
        data_type=qc.data_type,
        pipeline_version=_AUTO_ANALYZE_PIPELINE_VERSION,
    )
    writer = ResultPackageWriter(package)
    writer.initialize()
    _report_progress(progress_cb, 0.06, "report.preparing")

    mass_range = _coerce_mass_range(qc.metadata.get("mass_range_amu", []))
    writer.write_parameters(
        {
            "mass_binning": {
                "n_bins": n_mass_bins,
                "range_amu": mass_range,
            },
            "peak_detection": {
                "method": _PEAK_DETECTION_METHOD,
                "top_n_peaks": top_n_peaks,
                "min_height_fraction": 0.005,
            },
            "peak_annotation": {
                "method": _ANNOTATION_METHOD,
                "candidate_model": "tofdr_fragment_library_plus_curated_ions_and_hcno_permutation",
                "raw_event_high_resolution_total_spectrum": True,
            },
            "analysis": {
                "pca_components": _DEFAULT_PCA_COMPONENTS,
                "kmeans_clusters": _DEFAULT_KMEANS_CLUSTERS,
            },
        }
    )

    writer.write_json("qc/qc_summary.json", qc.to_dict())
    from tof_sims_studio.plugins import plugin_health_report
    writer.write_json("qc/plugin_health.json", plugin_health_report(use_cache=True))

    warnings: list[dict[str, str]] = [
        {"level": "warning", "message": warning}
        for warning in qc.warnings
    ]
    report_artifacts: dict[str, object]
    plugin_entries = [
        {"id": "scipy.signal.find_peaks", "version": _dependency_version("scipy")},
        {"id": "pyteomics.mass", "version": _dependency_version("pyteomics")},
    ]

    if qc.data_type == "depth_profile":
        report_artifacts = _run_depth_profile_outputs(
            writer,
            package.root,
            raw_path,
            n_mass_bins=n_mass_bins,
            top_n_peaks=top_n_peaks,
            should_cancel=should_cancel,
            progress_cb=progress_cb,
        )
        warnings.extend(
            {"level": "warning", "message": message}
            for message in report_artifacts.pop("_warnings", [])
        )
    else:
        report_artifacts = _run_spectrum_outputs(
            writer,
            package.root,
            raw_path,
            n_mass_bins=n_mass_bins,
            top_n_peaks=top_n_peaks,
            warnings=warnings,
            should_cancel=should_cancel,
            progress_cb=progress_cb,
        )
        plugin_entries.extend(report_artifacts.pop("_executed_plugins", []))

    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.82, "report.metadata")
    report_artifacts.update(write_raw_test_info_artifacts(package.root, raw_path))

    _report_progress(progress_cb, 0.84, "report.reference")
    comparison = _compare_reference_exports(
        writer,
        raw_path,
        package.root,
        reference_root=reference_root,
    )
    if comparison is not None and comparison.status != "passed":
        warnings.append(
            {
                "level": "warning",
                "message": f"Reference comparison status: {comparison.status}",
            }
        )

    _report_progress(progress_cb, 0.87, "report.provenance")
    writer.write_provenance(
        Provenance(
            parser="phi_raw_v1",
            input_file_hash=_sha256_for_file(raw_path),
            kernels={
                "event_parser": "numpy_reference",
                "binning": "numpy_bincount",
            },
            plugins=plugin_entries,
            runtime={
                "python": ".".join([str(part) for part in sys.version_info[:3]]),
                "platform": platform.platform(),
            },
        )
    )

    export_manifest = package.manifest_dict(
        PackageStatus.COMPLETED_WITH_WARNINGS
        if warnings
        else PackageStatus.COMPLETED
    )
    raise_if_cancelled(should_cancel)
    _write_static_report_exports(
        package.root,
        package.project_name,
        export_manifest,
        report_artifacts,
        warnings,
        should_cancel=should_cancel,
        progress_cb=progress_cb,
    )

    status = (
        PackageStatus.COMPLETED_WITH_WARNINGS
        if warnings
        else PackageStatus.COMPLETED
    )
    writer.write_warnings(warnings)
    manifest = package.manifest_dict(status)

    # Each analysis route already publishes its complete volume list. Reuse
    # the same artifacts for all formats instead of appending napari twice.
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.97, "report.html")
    render_html_report(
        package.root / package.report,
        title=package.project_name,
        manifest=manifest,
        qc_summary=qc.to_dict(),
        artifacts=report_artifacts,
        warnings=warnings,
    )

    writer.write_manifest(status)

    return AutoAnalysisResult(package=package, status=status, warnings=warnings)


def _ensure_output_root_chain_safe(output_root: Path) -> None:
    current = output_root
    while True:
        if current.exists() or current.is_symlink():
            if _is_symlink_or_junction(current):
                raise ValueError("output_root must not contain symlinks or junctions")
        parent = current.parent
        if parent == current:
            break
        current = parent


def _is_symlink_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        return bool(getattr(path, "is_junction", lambda: False)())
    except OSError:
        return True


def _validate_supported_qc(qc) -> None:
    reasons = []
    if qc.data_type not in {"spectrum", "depth_profile"}:
        reasons.append(f"unsupported data_type={qc.data_type!r}")
    if not qc.header_ok:
        reasons.append("header is not trusted")
    if not qc.record_alignment_ok:
        reasons.append("raw records are not aligned")
    if qc.metadata.get("metadata_defaulted") is True:
        reasons.append("metadata was defaulted")
    if qc.metadata.get("header_trusted") is not True:
        reasons.append("header_trusted is not true")

    if reasons:
        raise ValueError(
            "Auto analysis only supports trusted PHI RAW spectrum/depth_profile inputs: "
            + "; ".join(reasons)
        )


def _reserve_next_package_root(base_root: Path) -> Path:
    for suffix in range(0, 1000):
        candidate = (
            base_root
            if suffix == 0
            else base_root.with_name(f"{base_root.name}_{suffix:03d}")
        )
        if candidate.exists() or candidate.is_symlink():
            if _is_symlink_or_junction(candidate):
                raise ValueError("analysis package root must not be a symlink or junction")
            continue

        try:
            candidate.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            if _is_symlink_or_junction(candidate):
                raise ValueError("analysis package root must not be a symlink or junction")
            continue

        return candidate

    raise ValueError("Could not reserve a unique analysis package root")


def _coerce_mass_range(values: object) -> list[float]:
    if (
        isinstance(values, (list, tuple))
        and len(values) == 2
        and all(isinstance(v, (int, float)) for v in values)
    ):
        return [float(values[0]), float(values[1])]
    return [0.0, 0.0]


def _sha256_for_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1_048_576), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _dependency_version(distribution_name: str) -> str:
    try:
        return version(distribution_name)
    except PackageNotFoundError:
        return "unknown"


def _compare_reference_exports(
    writer: ResultPackageWriter,
    raw_path: Path,
    package_root: Path,
    *,
    reference_root: str | Path | None,
):
    resolved = _resolve_reference_root(raw_path, reference_root)
    if resolved is None:
        return None
    comparison = compare_result_package_to_reference(package_root, resolved)
    writer.write_json("qc/reference_comparison.json", comparison.to_dict())
    return comparison


def _resolve_reference_root(
    raw_path: Path,
    reference_root: str | Path | None,
) -> Path | None:
    if reference_root is None:
        candidate = Path("reference_exports") / raw_path.stem
        return candidate if candidate.exists() else None

    root = Path(reference_root)
    sample_root = root / raw_path.stem
    if sample_root.exists():
        return sample_root
    return root


def _write_static_report_exports(
    package_root: Path,
    title: str,
    manifest: dict[str, object],
    artifacts: dict[str, object],
    warnings: list[dict[str, str]],
    *,
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> None:
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.90, "report.pdf")
    try:
        export_static_report_pdf(
            package_root / "report.pdf",
            title=title,
            manifest=manifest,
            artifacts=artifacts,
            warnings=warnings,
            package_root=package_root,
        )
    except AnalysisCancelled:
        raise
    except Exception as exc:  # pragma: no cover - optional exporter fallback
        warnings.append({"level": "warning", "message": f"PDF export skipped: {exc}"})

    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.94, "report.pptx")
    try:
        export_static_report_pptx(
            package_root / "report.pptx",
            title=title,
            manifest=manifest,
            artifacts=artifacts,
            warnings=warnings,
            package_root=package_root,
        )
    except AnalysisCancelled:
        raise
    except Exception as exc:  # pragma: no cover - optional exporter fallback
        warnings.append({"level": "warning", "message": f"PPTX export skipped: {exc}"})


def _run_spectrum_outputs(
    writer: ResultPackageWriter,
    package_root: Path,
    raw_path: Path,
    *,
    n_mass_bins: int,
    top_n_peaks: int,
    warnings: list[dict[str, str]],
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> dict[str, object]:
    _report_progress(progress_cb, 0.08, "report.spectrum")
    try:
        read_progress = cancellable_progress(
            should_cancel, _phase_progress(progress_cb, 0.08, 0.28, "report.spectrum"),
        )
        kwargs = {"progress_cb": read_progress} if read_progress is not None else {}
        dataset = PhiRawReader().read(raw_path, n_mass_bins=n_mass_bins, **kwargs)
    except ValueError as exc:
        if "use the streaming total-spectrum pipeline instead" not in str(exc):
            raise
        return _run_streaming_spectrum_outputs(
            writer,
            package_root,
            raw_path,
            top_n_peaks=top_n_peaks,
            warnings=warnings,
            should_cancel=should_cancel,
            progress_cb=progress_cb,
        )

    raise_if_cancelled(should_cancel)
    tic_image = dataset.get_tic_image(cycle=0)
    write_image_figure(
        tic_image,
        package_root / "figures/overview/tic.png",
        title="Total Ion Count (TIC)",
        colorbar_label="Counts per pixel",
    )

    total_spectrum = dataset.spectra_cube[0].sum(axis=(0, 1))
    write_spectrum_figure(
        dataset.mass_axis,
        total_spectrum,
        package_root / "figures/overview/total_spectrum.png",
        title="Total Spectrum",
        ylabel="Counts per bin",
    )
    _write_total_spectrum_csv(
        package_root / "tables/total_spectrum.csv",
        dataset.mass_axis,
        total_spectrum,
    )

    peaks = find_peaks(dataset, min_height_fraction=0.005)
    top_peaks = sorted(peaks, key=lambda entry: entry["intensity"], reverse=True)[
        :top_n_peaks
    ]
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.30, "report.annotation")
    annotation_artifacts, annotation_warnings = _write_annotation_outputs(
        package_root,
        raw_path,
        fallback_mass_axis=dataset.mass_axis,
        fallback_spectrum=total_spectrum,
        fallback_peaks=top_peaks,
        top_n_peaks=top_n_peaks,
        polarity=getattr(getattr(dataset, "metadata", None), "polarity", "Positive"),
        should_cancel=should_cancel,
    )
    warnings.extend({"level": "warning", "message": message} for message in annotation_warnings)

    # Unify: drive peaks.csv and the ion images from the same lock-mass-calibrated
    # peak list used for annotation (falling back to binned peaks if the
    # high-resolution annotation could not run). Pop the private key first so it
    # never leaks into the report artifacts.
    canonical_peaks = annotation_artifacts.pop("_canonical_peaks", None) or top_peaks
    _write_peaks_csv(package_root / "tables/peaks.csv", canonical_peaks)

    ion_images = _write_ion_image_artifacts(
        package_root, dataset, canonical_peaks, raw_path=raw_path, should_cancel=should_cancel,
        progress_cb=progress_cb,
    )
    writer.write_json("tables/ion_images.json", ion_images)

    # Depth-profile datasets additionally get 3D ion-volume figures: the
    # streaming per-cycle volume for the strongest peaks, rendered as an
    # orthogonal 3-view montage (XY projection / XZ / YZ slices).
    if bool(getattr(getattr(dataset, "metadata", None), "is_depth_profile", False)):
        volume_artifacts = _write_ion_volume_artifacts(
            package_root, raw_path, canonical_peaks,
            calibration=load_report_calibration(package_root), should_cancel=should_cancel,
            progress_cb=progress_cb,
        )
        writer.write_json("tables/ion_volumes.json", volume_artifacts)
        annotation_artifacts["ion_volume_renders"] = volume_artifacts
        warnings.extend({"level": "warning", "message": message}
                        for message in report_volume_warnings(volume_artifacts))

    executed_plugins: list[dict[str, str]] = []
    pca_renders: list[dict] = []
    kmeans_render: dict | None = None
    cycle_values = int(np.prod(dataset.spectra_cube.shape[1:], dtype=np.int64))
    optional_analysis = {
        "schema": "tof-sims-studio-report-optional-analysis-v1",
        "policy": {
            "validator": "tof_sims_studio.pipeline.multivariate.validate_multivariate_input",
            "max_input_values": MAX_INPUT_VALUES,
            "max_image_values": MAX_IMAGE_VALUES,
            "sampling": "none",
        },
        "input": {"cycle": 0, "shape": list(dataset.spectra_cube.shape[1:]),
                  "spectral_values": cycle_values,
                  "float64_matrix_bytes_estimate": cycle_values * 8},
        "analyses": {},
    }
    # Optional report fits share the interactive resource gate. A bounded RAW
    # cube can still create several gigabytes of float64 preprocessing/SVD
    # work; skipping the fit must preserve the exact spectrum and ion images.
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.68, "report.pca")
    stage = "input_validation"
    try:
        validate_multivariate_input(dataset, "pca", _DEFAULT_PCA_COMPONENTS, 0)
        stage = "execution"
        pca_result = run_pca(dataset, n_components=_DEFAULT_PCA_COMPONENTS)
        pca_renders = _write_pca_results(package_root, pca_result)
        optional_analysis["analyses"]["pca"] = {
            "status": "completed", "count": _DEFAULT_PCA_COMPONENTS,
        }
        executed_plugins.append(
            {
                "id": "sklearn.decomposition.PCA",
                "version": _dependency_version("scikit-learn"),
            }
        )
    except AnalysisCancelled:
        raise
    except Exception as exc:  # pragma: no cover - optional enhancement
        optional_analysis["analyses"]["pca"] = {
            "status": "skipped", "count": _DEFAULT_PCA_COMPONENTS,
            "stage": stage, "reason": str(exc),
        }
        warnings.append({"level": "warning", "message": f"PCA skipped: {exc}"})

    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.74, "report.kmeans")
    stage = "input_validation"
    try:
        validate_multivariate_input(dataset, "kmeans", _DEFAULT_KMEANS_CLUSTERS, 0)
        stage = "execution"
        kmeans_result = run_kmeans(dataset, n_clusters=_DEFAULT_KMEANS_CLUSTERS)
        kmeans_render = _write_kmeans_results(package_root, kmeans_result)
        optional_analysis["analyses"]["kmeans"] = {
            "status": "completed", "count": _DEFAULT_KMEANS_CLUSTERS,
        }
        executed_plugins.append(
            {
                "id": "sklearn.cluster.KMeans",
                "version": _dependency_version("scikit-learn"),
            }
        )
    except AnalysisCancelled:
        raise
    except Exception as exc:  # pragma: no cover - optional enhancement
        optional_analysis["analyses"]["kmeans"] = {
            "status": "skipped", "count": _DEFAULT_KMEANS_CLUSTERS,
            "stage": stage, "reason": str(exc),
        }
        warnings.append({"level": "warning", "message": f"KMeans skipped: {exc}"})
    raise_if_cancelled(should_cancel)
    writer.write_json("qc/optional_analysis.json", optional_analysis)

    return {
        "tic": "figures/overview/tic.png",
        "total_spectrum": "figures/overview/total_spectrum.png",
        "peaks": "tables/peaks.csv",
        "ion_image_renders": ion_images,
        "ion_images_json": "tables/ion_images.json",
        "optional_analysis_json": "qc/optional_analysis.json",
        **({"pca_renders": pca_renders,
            "pca_explained_variance": "tables/pca_explained_variance.csv"} if pca_renders else {}),
        **({"kmeans_render": kmeans_render,
            "kmeans_labels_csv": "tables/kmeans_labels.csv"} if kmeans_render is not None else {}),
        "_executed_plugins": executed_plugins,
        **annotation_artifacts,
    }


def _run_streaming_spectrum_outputs(
    writer: ResultPackageWriter,
    package_root: Path,
    raw_path: Path,
    *,
    top_n_peaks: int,
    warnings: list[dict[str, str]],
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> dict[str, object]:
    """Stream spectra and exact ion projections when a dense cube is too large."""
    _report_progress(progress_cb, 0.08, "report.spectrum")
    high_res = build_total_spectrum_summary(
        raw_path, use_sqrt_grid=True, should_cancel=should_cancel
    )
    write_spectrum_figure(
        high_res.mass_axis,
        high_res.intensity,
        package_root / "figures/overview/total_spectrum.png",
        title="Streamed Total Spectrum",
        ylabel="Counts per bin",
    )
    _write_total_spectrum_csv(
        package_root / "tables/total_spectrum.csv",
        high_res.mass_axis,
        high_res.intensity,
    )
    _report_progress(progress_cb, 0.30, "report.annotation")
    annotation_artifacts, annotation_warnings = _write_annotation_outputs(
        package_root,
        raw_path,
        fallback_mass_axis=high_res.mass_axis,
        fallback_spectrum=high_res.intensity,
        fallback_peaks=[],
        top_n_peaks=top_n_peaks,
        polarity=high_res.metadata.polarity,
        high_res_summary=high_res,
        should_cancel=should_cancel,
    )
    warnings.extend(
        {"level": "warning", "message": message}
        for message in annotation_warnings
    )
    warnings.append(
        {
            "level": "warning",
            "message": (
                "Dense spectrum cube exceeded the memory limit; total-spectrum and "
                "annotation/ion image outputs were streamed, while PCA and KMeans "
                "were skipped."
            ),
        }
    )
    canonical_peaks = annotation_artifacts.pop("_canonical_peaks", None) or []
    _write_peaks_csv(package_root / "tables/peaks.csv", canonical_peaks)
    ion_images = _write_ion_image_artifacts(
        package_root, None, canonical_peaks, raw_path=raw_path, should_cancel=should_cancel,
        progress_cb=progress_cb,
    )
    writer.write_json("tables/ion_images.json", ion_images)

    # Even when the dense cube exceeded memory, a depth-profile RAW can still
    # produce 3D ion volumes: the streaming volume pass reads only a bounded
    # cycle subsample, never the full cube.
    if bool(getattr(high_res.metadata, "is_depth_profile", False)) and canonical_peaks:
        volume_artifacts = _write_ion_volume_artifacts(
            package_root, raw_path, canonical_peaks,
            calibration=load_report_calibration(package_root), should_cancel=should_cancel,
            progress_cb=progress_cb,
        )
        writer.write_json("tables/ion_volumes.json", volume_artifacts)
        annotation_artifacts["ion_volume_renders"] = volume_artifacts
        warnings.extend({"level": "warning", "message": message}
                        for message in report_volume_warnings(volume_artifacts))

    return {
        "total_spectrum": "figures/overview/total_spectrum.png",
        "peaks": "tables/peaks.csv",
        "ion_image_renders": ion_images,
        "ion_images_json": "tables/ion_images.json",
        "_executed_plugins": [],
        **annotation_artifacts,
    }


def _run_depth_profile_outputs(
    writer: ResultPackageWriter,
    package_root: Path,
    raw_path: Path,
    *,
    n_mass_bins: int,
    top_n_peaks: int,
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> dict[str, object]:
    _report_progress(progress_cb, 0.08, "report.spectrum")
    summary = summarize_depth_profile(
        raw_path,
        n_mass_bins=n_mass_bins,
        top_n_peaks=top_n_peaks,
        # Reuse the per-cycle progress hook as a cancellation point so a depth
        # pass on a multi-hundred-MB RAW stops promptly instead of running to
        # completion after the caller asked to cancel.
        progress_cb=cancellable_progress(
            should_cancel, _phase_progress(progress_cb, 0.08, 0.28, "report.spectrum"),
        ),
    )

    total_spectrum = summary.spectra_by_cycle.sum(axis=0)
    write_spectrum_figure(
        summary.mass_axis,
        total_spectrum,
        package_root / "figures/overview/total_spectrum.png",
        title="Depth Profile Total Spectrum",
        ylabel="Counts per bin (all cycles)",
    )
    _write_total_spectrum_csv(
        package_root / "tables/total_spectrum.csv",
        summary.mass_axis,
        total_spectrum,
    )
    _report_progress(progress_cb, 0.30, "report.annotation")
    annotation_artifacts, annotation_warnings = _write_annotation_outputs(
        package_root,
        raw_path,
        fallback_mass_axis=summary.mass_axis,
        fallback_spectrum=total_spectrum,
        fallback_peaks=summary.top_peaks,
        top_n_peaks=top_n_peaks,
        polarity=_read_raw_polarity(raw_path),
        should_cancel=should_cancel,
    )
    canonical_peaks = annotation_artifacts.pop("_canonical_peaks", None) or summary.top_peaks
    _write_peaks_csv(package_root / "tables/peaks.csv", canonical_peaks)
    ion_images = _write_ion_image_artifacts(
        package_root, None, canonical_peaks, raw_path=raw_path, should_cancel=should_cancel,
        progress_cb=progress_cb,
    )
    writer.write_json("tables/ion_images.json", ion_images)

    _report_progress(progress_cb, 0.66, "report.figures")
    artifacts = write_depth_profile_artifacts(package_root, summary)
    artifacts.update(annotation_artifacts)
    writer.write_json(
        "tables/depth_summary.json",
        {
            "segmentation": summary.segmentation,
            "warnings": summary.warnings,
            "top_peaks": summary.top_peaks,
            "representative_cycles": sorted(summary.representative_cycle_images),
        },
    )

    # 3D ion-volume figures for the strongest peaks: the streaming volume
    # pass reads only a bounded cycle subsample, so this never materializes
    # the dense cube that the depth summary itself avoids.
    volume_artifacts: list[dict] = []
    napari_records: list[dict] = []
    if canonical_peaks:
        calibration = load_report_calibration(package_root)
        volume_artifacts = _write_ion_volume_artifacts(
            package_root, raw_path, canonical_peaks,
            calibration=calibration, should_cancel=should_cancel,
            progress_cb=progress_cb,
        )
        writer.write_json("tables/ion_volumes.json", volume_artifacts)

        # Napari-rendered 3D figures (same viewer the GUI embeds). Requires a
        # GL-capable platform; degrades to no output offscreen, leaving the
        # matplotlib montages above as the 3D record.
        try:
            from tof_sims_studio.reporting.volume_render import (
                render_napari_volume_artifacts,
            )

            napari_records = render_napari_volume_artifacts(
                raw_path, package_root, peaks=canonical_peaks,
                calibration=calibration, should_cancel=should_cancel,
            )
        except AnalysisCancelled:
            raise
        except Exception as exc:  # optional rendering failure remains auditable
            napari_records = [{"status": "failed", "render": "napari", "error": str(exc)}]
        if napari_records:
            writer.write_json("tables/ion_volumes_napari.json", napari_records)

    representative_images = artifacts.get("depth_representative_images", [])
    if representative_images:
        first_image = representative_images[0]
        if isinstance(first_image, dict) and isinstance(first_image.get("path"), str):
            artifacts["tic"] = first_image["path"]

    artifacts["total_spectrum"] = "figures/overview/total_spectrum.png"
    artifacts["peaks"] = "tables/peaks.csv"
    artifacts["ion_image_renders"] = ion_images
    artifacts["ion_images_json"] = "tables/ion_images.json"
    artifacts["_warnings"] = [
        *summary.warnings, *annotation_warnings,
        *report_volume_warnings([*volume_artifacts, *napari_records]),
    ]
    # Both render kinds flow into the report through one key (napari first).
    if volume_artifacts or napari_records:
        artifacts["ion_volume_renders"] = [
            *napari_records,
            *volume_artifacts,
        ]
    return artifacts


def _write_annotation_outputs(
    package_root: Path,
    raw_path: Path,
    *,
    fallback_mass_axis,
    fallback_spectrum,
    fallback_peaks: list[dict],
    top_n_peaks: int,
    polarity: str,
    high_res_summary=None,
    should_cancel: CancelCheck | None = None,
) -> tuple[dict[str, object], list[str]]:
    warnings: list[str] = []
    annotation_mass_axis = fallback_mass_axis
    annotation_spectrum = fallback_spectrum
    annotation_peaks = fallback_peaks
    source = "pipeline_binned_total_spectrum"

    try:
        high_res = high_res_summary or build_total_spectrum_summary(
            raw_path, use_sqrt_grid=True, should_cancel=should_cancel
        )
        detected = detect_peaks(high_res.mass_axis, high_res.intensity, snr=3.0)
        detected.sort(key=lambda d: d.intensity, reverse=True)
        high_res_peaks = [
            {
                "mass": float(d.mass),
                "intensity": float(d.intensity),
                "index": int(d.index),
                "area": float(d.area),
                "fwhm_da": float(d.fwhm_da),
                "snr": float(d.snr),
                "resolution": float(d.resolution),
            }
            for d in detected[:_REPORT_ANNOTATION_CAP]
        ]
        if high_res_peaks:
            annotation_mass_axis = high_res.mass_axis
            annotation_spectrum = high_res.intensity
            annotation_peaks = high_res_peaks
            source = "raw_event_high_resolution_total_spectrum"
            _write_total_spectrum_csv(
                package_root / "tables/high_resolution_total_spectrum.csv",
                high_res.mass_axis,
                high_res.intensity,
            )
        else:
            warnings.append(
                "High-resolution RAW total spectrum produced no annotation peaks; "
                "falling back to pipeline-binned peaks."
            )
    except AnalysisCancelled:
        # Cancellation must unwind, not degrade into a "fall back to binned
        # peaks" warning that would keep the pipeline running.
        raise
    except Exception as exc:  # pragma: no cover - protects fake/raw-invalid tests
        warnings.append(
            "High-resolution RAW annotation spectrum unavailable; "
            f"falling back to pipeline-binned peaks: {exc}"
        )

    raise_if_cancelled(should_cancel)
    artifacts = write_peak_annotation_artifacts(
        package_root,
        annotation_peaks,
        polarity=polarity,
        mass_axis=annotation_mass_axis,
        spectrum=annotation_spectrum,
        source=source,
        canonical_top_n=top_n_peaks,
        should_cancel=should_cancel,
    )
    if source == "raw_event_high_resolution_total_spectrum":
        artifacts["high_resolution_total_spectrum"] = (
            "tables/high_resolution_total_spectrum.csv"
        )
    return artifacts, warnings


def _read_raw_polarity(raw_path: Path) -> str:
    try:
        fields = PhiRawReader().read_header(raw_path)
    except Exception:
        return POLARITY_FALLBACK
    return polarity_from_phi_fields(fields)


def _write_total_spectrum_csv(path: Path, mass_axis, total_spectrum) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["mass", "intensity"])
        for mass, intensity in zip(mass_axis, total_spectrum):
            writer.writerow([float(mass), float(intensity)])


def _write_peaks_csv(path: Path, peaks: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "mass",
                "intensity",
                "index",
                "formula",
                "ion_label",
                "confidence",
                "mass_error_ppm",
            ]
        )
        for peak in peaks:
            writer.writerow(
                [
                    float(peak["mass"]),
                    float(peak["intensity"]),
                    int(peak["index"]),
                    peak.get("best_formula", ""),
                    peak.get("best_ion_label", ""),
                    peak.get("confidence", ""),
                    peak.get("mass_error_ppm", ""),
                ]
            )


def _write_ion_image_artifacts(
    package_root: Path,
    dataset,
    peaks: list[dict[str, float]],
    *,
    raw_path: Path | None = None,
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> list[dict]:
    """Render the canonical displayed windows from calibrated RAW events.

    At most eight windows share each event pass. Original RAW never silently
    falls back to coarse mass bins on an error; non-RAW or modified cubes retain
    the explicitly labelled histogram path. Figures are staged so cancellation
    or integration/render failure cannot publish a partial new image set.
    """
    raise_if_cancelled(should_cancel)
    _report_progress(progress_cb, 0.50, "report.ion_images")
    if not peaks:
        return []
    source = raw_path or getattr(getattr(dataset, "metadata", None), "source_path", None)
    exact = bool(source and Path(source).suffix.lower() == ".raw" and (
        dataset is None or getattr(dataset, "raw_event_compatible", False)
    ))
    if dataset is None and not exact:
        raise ValueError("An original PHI RAW source is required for streamed report images")
    calibration = load_report_calibration(package_root) if exact else None
    rows: list[dict] = []
    package_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ion-images-", dir=package_root) as stage_name:
        stage = Path(stage_name)
        for start in range(0, len(peaks), 8):
            raise_if_cancelled(should_cancel)
            batch = peaks[start:start + 8]
            windows = []
            for offset, peak in enumerate(batch):
                mass = float(peak["mass"])
                window = peak_window_from_mapping(peak) or (mass - 0.1, mass + 0.1)
                windows.append((f"peak-{start + offset + 1}", *window))
            projection = integrate_depth_images(
                source, windows, include_tic=False, calibration=calibration,
                should_cancel=should_cancel,
            ) if exact else None
            for offset, (peak, (label, lo, hi)) in enumerate(zip(batch, windows)):
                raise_if_cancelled(should_cancel)
                index = start + offset + 1
                mass = float(peak["mass"])
                ion_label = str(peak.get("best_ion_label") or peak.get("best_formula") or "")
                if projection is not None:
                    payload = projection["images"][label]
                    image = np.asarray(payload["counts"]).reshape(payload["height"], payload["width"])
                    evidence = {
                        "integration_method": payload["integration_method"],
                        "source_window": payload["source_window"],
                        "total_counts": payload["stats"]["sum"],
                        "max_count": payload["stats"]["max"],
                        "raw_selected_counts": payload["raw_selected_counts"],
                        "invalid_spatial_events": payload["invalid_spatial_events"],
                        "counts_by_cycle": payload["counts_by_cycle"],
                        "all_cycles": True, "aggregation": "sum", "sampled": False,
                        "n_cycles": projection["provenance"]["n_cycles"],
                        "provenance": projection["provenance"],
                    }
                else:
                    image = np.asarray(dataset.get_ion_image(
                        mass=(lo + hi) / 2, tolerance=(hi - lo) / 2, cycle=0,
                    ))
                    evidence = {
                        "integration_method": "dataset_histogram_mass_bins",
                        "source_window": None, "total_counts": float(image.sum()),
                        "max_count": float(image.max()), "all_cycles": False,
                        "cycle": 0, "aggregation": "sum", "sampled": False,
                        "provenance": {
                            "source_path": str(source) if source else None,
                            "raw_event_compatible": False,
                            "warnings": ["Histogram image uses the current dataset mass bins "
                                         "at cycle 0; it is not an exact RAW event projection."],
                        },
                    }
                mass_token = f"{mass:.4f}".replace(".", "p")
                filename = f"peak_{index:02d}_{mass_token}.png"
                relative = f"figures/ion_images/{filename}"
                title = f"{ion_label}  {mass:.4f} amu" if ion_label else f"{mass:.4f} amu"
                write_image_figure(
                    image, stage / filename, title=title,
                    colorbar_label="Counts per pixel" if projection is not None else "Intensity",
                )
                rows.append({
                    "mass": mass, "ion_label": ion_label, "index": int(peak["index"]),
                    **({"peak_id": peak["peak_id"]} if "peak_id" in peak else {}),
                    "index_in_top_n": index, "intensity": float(peak["intensity"]),
                    "integration_lo_mass": float(lo), "integration_hi_mass": float(hi),
                    "display_window": [float(lo), float(hi)],
                    "width": int(image.shape[1]), "height": int(image.shape[0]),
                    "path": relative, **evidence,
                })
            _report_progress(
                progress_cb, 0.50 + 0.14 * (start + len(batch)) / len(peaks), "report.ion_images",
            )
        raise_if_cancelled(should_cancel)
        destination = package_root / "figures/ion_images"
        destination.mkdir(parents=True, exist_ok=True)
        for row in rows:
            (stage / Path(row["path"]).name).replace(package_root / row["path"])
    return rows


def _write_ion_volume_artifacts(
    package_root: Path,
    raw_path: Path,
    peaks: list[dict[str, float]],
    *,
    max_volumes: int = 4,
    max_cycles: int = 80,
    calibration: dict | None = None,
    should_cancel: CancelCheck | None = None,
    progress_cb: ReportProgress | None = None,
) -> list[dict]:
    """Stream per-cycle 3D ion volumes for the strongest peaks and render them.

    Uses the existing ``build_depth_ion_volume`` streaming pass (memory-bounded
    by ``max_cycles`` subsampling), so no dense cube is materialized. Each
    volume is rendered by ``write_volume_figure`` as a 3-view montage and
    recorded in ``tables/ion_volumes.json`` with its provenance.
    """
    from tof_sims_studio.pipeline.figures import write_volume_figure

    artifacts: list[dict] = []
    strongest = sorted(peaks, key=lambda p: float(p["intensity"]), reverse=True)
    _report_progress(progress_cb, 0.68, "report.volumes")
    count = min(len(strongest), max_volumes)
    for index, peak in enumerate(strongest[:max_volumes], start=1):
        mass = float(peak["mass"])
        try:
            result, evidence = build_report_ion_volume(
                raw_path, peak, calibration=calibration, max_cycles=max_cycles,
                should_cancel=should_cancel,
            )
        except AnalysisCancelled:
            raise
        except Exception as exc:
            artifacts.append({"mass": mass, "status": "failed", "error": str(exc)})
            _report_progress(progress_cb, 0.68 + 0.12 * index / count, "report.volumes")
            continue
        if not int(result.volume.sum()):
            artifacts.append({"mass": mass, "status": "empty", "total_counts": 0, **evidence})
            _report_progress(progress_cb, 0.68 + 0.12 * index / count, "report.volumes")
            continue
        ion_label = str(peak.get("best_ion_label") or peak.get("best_formula") or "")
        mass_token = f"{mass:.4f}".replace(".", "p")
        relative = f"figures/volumes/vol_{index:02d}_{mass_token}.png"
        title = f"{ion_label}  {mass:.4f} amu — 3D ion volume" if ion_label else (
            f"{mass:.4f} amu — 3D ion volume"
        )
        cycles_total = (int(result.cycle_indices.max()) + 1
                        if result.cycle_indices.size else 0)
        declared_cycles = evidence.get("segmentation", {}).get("declared_cycles", cycles_total)
        integration = evidence.get("integration", {})
        window = integration.get("display_window")
        scope = f"{result.volume.shape[0]}/{declared_cycles} sampled cycles"
        if isinstance(window, (list, tuple)) and len(window) == 2:
            scope += f"; window [{window[0]:.6g}, {window[1]:.6g}] amu"
            if integration.get("window_source") == "fallback_tolerance":
                scope += " (fallback)"
        title += "\n" + scope
        write_volume_figure(
            result.volume,
            package_root / relative,
            title=title,
            colorbar_label="Counts per voxel",
        )
        artifacts.append(
            {
                "mass": mass,
                "status": "rendered",
                "ion_label": ion_label,
                "intensity": float(peak["intensity"]),
                "cycles_sampled": int(result.volume.shape[0]),
                "cycles_total": cycles_total,
                "render": "volume projections and slices",
                "total_counts": int(result.volume.sum()),
                "path": relative,
                **evidence,
            }
        )
        _report_progress(progress_cb, 0.68 + 0.12 * index / count, "report.volumes")
    return artifacts


def _write_pca_results(package_root: Path, pca_result) -> list[dict]:
    renders = []
    for component in range(pca_result.scores.shape[-1]):
        image = pca_result.scores[0, :, :, component]
        write_image_figure(
            image,
            package_root / f"figures/pca/pc{component + 1}.png",
            title=f"PCA Component {component + 1}",
            colorbar_label="Score",
        )
        renders.append({
            "path": f"figures/pca/pc{component + 1}.png", "component": component + 1,
            "cycle": 0,
            "explained_variance_ratio": float(pca_result.explained_variance_ratio[component]),
        })

    (package_root / "tables").mkdir(parents=True, exist_ok=True)
    with (package_root / "tables/pca_explained_variance.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["component", "explained_variance_ratio"])
        for i, value in enumerate(pca_result.explained_variance_ratio, start=1):
            writer.writerow([i, float(value)])
    return renders


def _write_kmeans_results(package_root: Path, kmeans_result) -> dict:
    write_image_figure(
        kmeans_result.labels[0],
        package_root / "figures/clustering/labels.png",
        title=f"K-Means Labels (k={kmeans_result.n_clusters})",
        cmap="viridis",
        colorbar_label="Cluster label",
    )

    (package_root / "tables").mkdir(parents=True, exist_ok=True)
    with (package_root / "tables/kmeans_labels.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["label"])
        for label in kmeans_result.labels[0].ravel():
            writer.writerow([int(label)])
    return {"path": "figures/clustering/labels.png", "n_clusters": kmeans_result.n_clusters,
            "cycle": 0}
