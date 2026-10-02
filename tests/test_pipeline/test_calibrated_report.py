"""A manual report exports the reviewed revision, never an automatic replacement."""
import csv
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from threading import Event

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.pipeline import calibrated_report as module
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.qc.models import QCSummary


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    source = tmp_path / "sample.raw"
    source.write_bytes(b"trusted sample fixture")
    qc = QCSummary(
        file_path=str(source), file_size_bytes=source.stat().st_size, data_type="spectrum",
        header_ok=True, record_alignment_ok=True, sampled_records=1, valid_event_fraction=1.,
        metadata={"header_trusted": True, "metadata_defaulted": False}, warnings=[],
    )
    monkeypatch.setattr(module, "run_phi_raw_qc", lambda *a: qc)
    peaks = PeakList()
    peak = peaks.add_manual_peak(2.01, intensity=8.)
    peak.candidates = (("H2+", "D", 1200.),)
    peak.lo_mass, peak.hi_mass = 1.99, 2.03
    calibration = {
        "status": "applied", "source": "manual", "sqrt_slope": 1.001,
        "sqrt_intercept": .002, "rms_residual_ppm": 4.5,
        "matched_lock_count": 2, "matched_locks": [
            {"label": "first", "observed_mass": 1., "exact_mass": 1.006009,
             "calibrated_mass": 1.006009, "fit_residual_ppm": 0.},
            {"label": "second", "observed_mass": 4., "exact_mass": 4.016016,
             "calibrated_mass": 4.016016, "fit_residual_ppm": 0.},
        ], "provenance": {"source": str(source), "anchor_source": "analyst_supplied"},
        "warnings": ["two_point_fit_has_no_independent_residual_check"],
    }
    annotation = InteractiveAnnotation(
        mass_axis=np.array([1.006009, 2.01, 4.016016]), intensity=np.array([0., 8., 3.]),
        peaks=[{"mass": 2.01, "intensity": 8., "formula": "", "mass_error_ppm": float("nan")}],
        calibration=calibration, polarity="Positive", peak_list=peaks,
    )

    def artifact(path, **kwargs):
        Path(path).write_bytes(b"generated artifact")
        return Path(path)

    monkeypatch.setattr(module, "write_spectrum_figure", lambda m, i, path, **k: artifact(path))
    monkeypatch.setattr(module, "export_static_report_pdf", artifact)
    monkeypatch.setattr(module, "export_static_report_pptx", artifact)
    # Real HTML renderer checks method/source/calibration claims from package QC.
    return source, annotation, tmp_path / "reports"


def _read_json(root, path):
    return json.loads((root / path).read_text(encoding="utf-8"))


def test_current_manual_revision_preserved_in_all_evidence(inputs, monkeypatch):
    source, annotation, output = inputs

    def forbidden(*args, **kwargs):
        pytest.fail("report must not rerun fitting/detection/annotation/automatic analysis")

    monkeypatch.setattr("tof_sims_studio.pipeline.auto_analyze.run_auto_analysis", forbidden)
    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum", forbidden)
    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation._apply_lock_mass_calibration", forbidden)
    monkeypatch.setattr("tof_sims_studio.core.analysis.peak_detection.detect_peaks", forbidden)
    history = [{"operation": "manual_calibration_apply", "generation": 2}]
    result = module.run_calibrated_report(source, annotation=annotation, output_root=output,
                                           operation_history=history)
    root = result.package.root
    expected_calibration = annotation.calibration
    manifest = _read_json(root, "manifest.json")
    assert manifest["pipeline_version"] == "manual_calibrated_spectrum_v1"
    assert manifest["mass_calibration"] == expected_calibration
    assert manifest["input_files"] == [str(source)]
    assert manifest["operation_history"] == history
    assert manifest["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert _read_json(root, "parameters.json")["analysis_rerun"] is False
    assert _read_json(root, "parameters.json")["mass_calibration"] == expected_calibration
    assert _read_json(root, "metadata/calibration.json") == expected_calibration
    assert _read_json(root, "qc/peak_annotation.json")["mass_calibration"] == expected_calibration
    assert _read_json(root, "tables/peak_list.json")["peaks"][0]["lo_mass"] == 1.99
    assert _read_json(root, "tables/annotation.json")["peaks"][0]["mass_error_ppm"] is None
    assert np.array_equal(np.loadtxt(root / "tables/total_spectrum.csv", delimiter=",", skiprows=1),
                          np.column_stack([annotation.mass_axis, annotation.intensity]))
    with (root / "tables/formula_candidates.csv").open(encoding="utf-8", newline="") as handle:
        candidates = list(csv.DictReader(handle))
    assert candidates[0]["ion_label"] == "H2+"
    assert candidates[0]["confidence"] == "D"
    with (root / "tables/calibration_anchors.csv").open(encoding="utf-8", newline="") as handle:
        anchors = list(csv.DictReader(handle))
    assert [row["label"] for row in anchors] == ["first", "second"]
    html = (root / "report.html").read_text(encoding="utf-8")
    assert "manual calibration" in html
    assert "2 anchor masses" in html
    assert "PCA/K-Means/MCR performed" not in html
    assert "outside this export" in html
    assert set(manifest["artifacts"]).isdisjoint({"tic", "depth_tic", "pca_explained_variance"})


@pytest.mark.parametrize("change,message", [
    ({"status": "preview"}, "current applied manual"),
    ({"source": "automatic"}, "current applied manual"),
    ({"sqrt_slope": -1.}, "slope must be positive"),
    ({"provenance": {"source": "different.raw"}}, "source does not match"),
    ({"matched_locks": []}, "anchor evidence"),
])
def test_invalid_calibration_does_not_create_package(inputs, change, message):
    source, annotation, output = inputs
    annotation = replace(annotation, calibration={**annotation.calibration, **change})
    with pytest.raises(ValueError, match=message):
        module.run_calibrated_report(source, annotation=annotation, output_root=output)
    assert not output.exists()


@pytest.mark.parametrize("mass,intensity", [([2., 1.], [3., 4.]), ([1., 2.], [3.]),
                                           ([1., 2.], [3., -1.]), ([1., float("nan")], [3., 4.])])
def test_invalid_spectrum_is_rejected(inputs, mass, intensity):
    source, annotation, output = inputs
    annotation = replace(annotation, mass_axis=np.array(mass), intensity=np.array(intensity))
    with pytest.raises(ValueError, match="finite increasing"):
        module.run_calibrated_report(source, annotation=annotation, output_root=output)
    assert not output.exists()


def test_cancel_before_work_leaves_no_package(inputs):
    source, annotation, output = inputs
    with pytest.raises(AnalysisCancelled):
        module.run_calibrated_report(source, annotation=annotation, output_root=output,
                                     should_cancel=lambda: True)
    assert not output.exists()


def test_cancel_during_export_never_marks_package_completed(inputs, monkeypatch):
    source, annotation, output = inputs
    cancel = Event()
    monkeypatch.setattr(module, "export_static_report_pdf", lambda *a, **k: cancel.set())
    with pytest.raises(AnalysisCancelled):
        module.run_calibrated_report(source, annotation=annotation, output_root=output,
                                     should_cancel=cancel.is_set)
    root = next(output.iterdir())
    assert not (root / "manifest.json").exists()
    assert not (root / "report.html").exists()


def test_exporter_cancellation_is_not_swallowed(inputs, monkeypatch):
    source, annotation, output = inputs

    def cancel(*a, **k):
        raise AnalysisCancelled()

    monkeypatch.setattr(module, "export_static_report_pdf", cancel)
    with pytest.raises(AnalysisCancelled):
        module.run_calibrated_report(source, annotation=annotation, output_root=output)
    assert not list(output.glob("*/manifest.json"))


def test_optional_export_failure_is_visible_and_html_remains_available(inputs, monkeypatch):
    source, annotation, output = inputs

    def fail(*a, **k):
        raise RuntimeError("PDF unavailable")

    monkeypatch.setattr(module, "export_static_report_pdf", fail)
    result = module.run_calibrated_report(source, annotation=annotation, output_root=output)
    assert any("PDF export skipped: PDF unavailable" in w["message"] for w in result.warnings)
    assert (result.package.root / "report.html").is_file()
    assert (result.package.root / "report.pptx").is_file()


def test_reports_reserve_unique_roots_and_do_not_replace_previous(inputs):
    source, annotation, output = inputs
    first = module.run_calibrated_report(source, annotation=annotation, output_root=output)
    manifest = (first.package.root / "manifest.json").read_bytes()
    second = module.run_calibrated_report(source, annotation=annotation, output_root=output)
    assert first.package.root != second.package.root
    assert (first.package.root / "manifest.json").read_bytes() == manifest


def test_unsupported_raw_qc_cannot_be_certified_by_manual_annotation(inputs, monkeypatch):
    source, annotation, output = inputs
    qc = module.run_phi_raw_qc(source)
    monkeypatch.setattr(module, "run_phi_raw_qc", lambda *a: replace(qc, header_ok=False))
    with pytest.raises(ValueError, match="header is not trusted"):
        module.run_calibrated_report(source, annotation=annotation, output_root=output)
    assert not output.exists()


@pytest.mark.parametrize("reviewed", [False, True])
def test_manual_and_reviewed_reports_accept_long_legal_source_names(inputs, monkeypatch, reviewed):
    source, annotation, _ = inputs
    original = source.read_bytes()
    parent = Path("\\\\?\\" + str(source.parent.resolve())) if os.name == "nt" else source.parent
    long_source = parent / ("b" * 251 + ".raw")
    long_source.write_bytes(original)
    annotation.calibration["provenance"]["source"] = str(long_source)
    qc = module.run_phi_raw_qc(source)
    monkeypatch.setattr(module, "run_phi_raw_qc", lambda *a: replace(qc, file_path=str(long_source)))
    exporter = module.run_reviewed_report if reviewed else module.run_calibrated_report
    result = exporter(long_source, annotation=annotation, output_root=parent / "long_reports")
    root = result.package.root
    assert len(root.name.encode("utf-8")) <= 120
    assert root.name.startswith("reviewed_" if reviewed else "manual_")
    manifest = _read_json(root, "manifest.json")
    assert manifest["project_name"] == long_source.stem
    assert manifest["input_files"] == [str(long_source)]
    assert manifest["source_sha256"] == hashlib.sha256(original).hexdigest()
    parameters = _read_json(root, "parameters.json")
    assert parameters["source_file"] == str(long_source)
    assert parameters["mass_calibration"]["provenance"]["source"] == str(long_source)
    assert (root / "report.html").is_file()
    np.testing.assert_array_equal(
        np.loadtxt(root / "tables/total_spectrum.csv", delimiter=",", skiprows=1),
        np.column_stack([annotation.mass_axis, annotation.intensity]),
    )
    assert long_source.read_bytes() == source.read_bytes() == original
