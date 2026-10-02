"""A captured curated list is exported without replacing it with detected peaks."""
import csv
import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.pipeline import calibrated_report as module
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.pipeline.peak_editing import PeakEditSession
from tof_sims_studio.qc.models import QCSummary


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    source = tmp_path / "review sample.raw"
    source.write_bytes(b"synthetic report unit fixture; QC supplied separately")
    qc = QCSummary(
        file_path=str(source), file_size_bytes=source.stat().st_size, data_type="spectrum",
        header_ok=True, record_alignment_ok=True, sampled_records=1, valid_event_fraction=1.,
        metadata={"header_trusted": True, "metadata_defaulted": False}, warnings=[],
    )
    monkeypatch.setattr(module, "run_phi_raw_qc", lambda *a: qc)
    peak_list = PeakList()
    first = peak_list.add_manual_peak(2.01, intensity=8.)
    second = peak_list.add_manual_peak(4., intensity=3.)
    first.provenance = second.provenance = "auto"
    first.candidates = (("H2+", "D", 1200.),)
    annotation = InteractiveAnnotation(
        mass_axis=np.array([1., 2.01, 4.]), intensity=np.array([0., 8., 3.]),
        peaks=deepcopy(peak_list.to_dict()["peaks"]), peak_list=peak_list, polarity="Positive",
        calibration={"status": "applied", "model": "linear_sqrt_mass",
                     "sqrt_slope": 1.001, "sqrt_intercept": .002,
                     "rms_residual_ppm": 4.5, "matched_lock_count": 3,
                     "matched_locks": [{"label": str(i)} for i in range(3)]},
    )
    exports = {}

    def artifact(path, **kwargs):
        exports[Path(path).suffix] = deepcopy(kwargs)
        Path(path).write_bytes(b"exporter unit fixture")
        return Path(path)

    monkeypatch.setattr(module, "write_spectrum_figure", lambda m, i, path, **kw: artifact(path))
    monkeypatch.setattr(module, "export_static_report_pdf", artifact)
    monkeypatch.setattr(module, "export_static_report_pptx", artifact)
    # The HTML renderer remains real so its claims and table sources are checked.
    return source, annotation, tmp_path / "reports", exports


def _json(root, name):
    return json.loads((root / name).read_text(encoding="utf-8"))


def _csv(root, name):
    with (root / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_reviewed_snapshot_retains_edits_candidates_and_separate_original_evidence(inputs, monkeypatch):
    source, annotation, output, exports = inputs

    def forbidden(*a, **kw):
        pytest.fail("A reviewed export must not rerun detection, fitting, or annotation")

    for target in (
        "tof_sims_studio.pipeline.auto_analyze.run_auto_analysis",
        "tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum",
        "tof_sims_studio.pipeline.peak_annotation.annotate_spectrum_summary",
        "tof_sims_studio.pipeline.peak_annotation._apply_lock_mass_calibration",
        "tof_sims_studio.pipeline.peak_annotation._fit_sqrt_mass_calibration",
        "tof_sims_studio.core.analysis.peak_detection.detect_peaks",
    ):
        monkeypatch.setattr(target, forbidden)
    session = PeakEditSession(annotation, 2, str(source))
    session.execute("update", {"peak_id": 1, "formula": "H2", "ion_label": "reviewed H2+",
                               "lo_mass": 1.99, "hi_mass": 2.03})
    session.execute("flag", {"peak_id": 1})
    session.execute("delete", {"peak_id": 2})
    session.execute("add", {"mass": 3.5, "ion_label": "manual added", "lo_mass": 3.4, "hi_mass": 3.6})
    history = [row.to_dict() for row in session.audit]
    expected = module._json_safe(deepcopy(annotation.peak_list.to_dict()))
    original = module._json_safe(deepcopy(annotation.peaks))
    result = module.run_reviewed_report(source, annotation=annotation, output_root=output,
                                        operation_history=history)
    root = result.package.root
    manifest = _json(root, "manifest.json")
    assert manifest["pipeline_version"] == "reviewed_peak_spectrum_v1"
    assert manifest["mass_calibration"] == annotation.calibration
    assert "source" not in manifest["mass_calibration"]  # Do not invent manual/automatic provenance.
    assert manifest["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert manifest["operation_history"] == history == _json(root, "metadata/operation_history.json")
    assert _json(root, "tables/peak_list.json") == expected
    assert _json(root, "tables/annotation.json")["peaks"] == expected["peaks"]
    assert _json(root, "tables/original_detected_annotation.json")["peaks"] == original
    current_csv = _csv(root, "tables/peaks.csv")
    assert current_csv == _csv(root, "tables/annotated_peaks.csv")
    assert [float(row["mass"]) for row in current_csv] == [2.01, 3.5]
    assert [float(row["mass"]) for row in _csv(root, "tables/original_detected_annotation.csv")] == [2.01, 4.]
    assert current_csv[0]["status"] == "flagged"
    assert current_csv[0]["provenance"] == "manual" and current_csv[0]["locked"] == "True"
    assert current_csv[0]["formula"] == "H2" and current_csv[0]["confidence"] == "manual"
    assert float(current_csv[1]["intensity"]) == float(current_csv[1]["area"]) == 0.
    assert json.loads(current_csv[0]["candidates"]) == expected["peaks"][0]["candidates"]
    assert _csv(root, "tables/formula_candidates.csv")[0]["confidence"] == "D"
    assert _json(root, "parameters.json")["analysis_rerun"] is False
    assert _json(root, "metadata/peak_review.json")["peak_table_source"] == "current_reviewed_peak_list"
    assert module._json_safe(annotation.peak_list.to_dict()) == expected
    assert module._json_safe(annotation.peaks) == original
    assert np.array_equal(np.loadtxt(root / "tables/total_spectrum.csv", delimiter=",", skiprows=1),
                          np.column_stack([annotation.mass_axis, annotation.intensity]))
    html = (root / "report.html").read_text(encoding="utf-8")
    assert "2 peaks in the current reviewed list" in html
    assert "2 peaks detected" not in html
    assert "manual calibration" not in html
    assert exports[".pptx"]["manifest"]["Calibration"] == "applied"


@pytest.mark.parametrize("calibration", [
    {"status": "not_applied", "reason": "lock_mass_fit_failed_qc", "sqrt_slope": -1.,
     "sqrt_intercept": 5., "rms_residual_ppm": 999.},
    {"status": "skipped", "reason": "incoming mass axis is already calibrated"},
    {"status": "not_applied", "source": "manual", "reason": "not accepted"},
])
def test_unapplied_axes_do_not_claim_an_applied_manual_fit(inputs, calibration):
    source, annotation, output, exports = inputs
    annotation = replace(annotation, calibration=calibration)
    result = module.run_reviewed_report(source, annotation=annotation, output_root=output)
    root = result.package.root
    assert _json(root, "metadata/calibration.json") == calibration
    axis = _json(root, "parameters.json")["mass_axis"]
    assert axis["saved_calibration_status"] == calibration["status"]
    assert axis["lock_mass_calibration_applied"] is False
    assert axis["calibration_applied_during_report"] is False
    assert "No lock-mass calibration applied" in axis["description"]
    assert "sqrt_slope" not in exports[".pdf"]["manifest"]
    assert "Fit" not in exports[".pptx"]["manifest"]
    assert not any("export skipped" in row["message"] for row in result.warnings)
    assert "manual calibration" not in (root / "report.html").read_text(encoding="utf-8")


def test_deleting_every_peak_keeps_empty_current_tables_and_original_detection(inputs):
    source, annotation, output, _ = inputs
    annotation.peak_list.peaks.clear()
    result = module.run_reviewed_report(source, annotation=annotation, output_root=output)
    root = result.package.root
    assert _json(root, "tables/peak_list.json")["peaks"] == []
    assert _json(root, "tables/annotation.json")["peaks"] == []
    for name in ("peaks.csv", "annotated_peaks.csv", "formula_candidates.csv"):
        assert _csv(root, "tables/" + name) == []
    assert len(_json(root, "tables/original_detected_annotation.json")["peaks"]) == 2
    assert "0 peaks in the current reviewed list" in (root / "report.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("change,message", [
    ({"calibration": {"status": "preview"}}, "saved applied, not_applied or skipped"),
    ({"calibration": {"status": "applied", "sqrt_slope": -1., "sqrt_intercept": 0.}},
     "slope must be positive"),
    ({"peak_list": None}, "current authoritative peak list"),
    ({"mass_axis": np.array([2., 1., 4.])}, "finite increasing"),
    ({"intensity": np.array([0., np.nan, 3.])}, "finite increasing"),
])
def test_invalid_snapshot_rejected_before_package_creation(inputs, change, message):
    source, annotation, output, _ = inputs
    with pytest.raises(ValueError, match=message):
        module.run_reviewed_report(source, annotation=replace(annotation, **change), output_root=output)
    assert not output.exists()


@pytest.mark.parametrize("provenance,locks,message", [
    ({"source": "different.raw"}, [{}, {}], "source does not match"),
    (None, [{}], "anchor evidence is incomplete"),
])
def test_reviewed_entry_keeps_manual_calibration_validation(inputs, provenance, locks, message):
    source, annotation, output, _ = inputs
    calibration = {**annotation.calibration, "source": "manual", "matched_locks": locks,
                   "provenance": provenance or {"source": str(source)}}
    with pytest.raises(ValueError, match=message):
        module.run_reviewed_report(source, annotation=replace(annotation, calibration=calibration),
                                    output_root=output)
    assert not output.exists()


def test_raw_qc_still_rejects_unsupported_sources(inputs, monkeypatch):
    source, annotation, output, _ = inputs
    qc = module.run_phi_raw_qc(source)
    monkeypatch.setattr(module, "run_phi_raw_qc", lambda *a: replace(qc, header_ok=False))
    with pytest.raises(ValueError, match="header is not trusted"):
        module.run_reviewed_report(source, annotation=annotation, output_root=output)
    assert not output.exists()


def test_cancellation_during_export_never_publishes_completed_manifest(inputs, monkeypatch):
    source, annotation, output, _ = inputs
    cancel = Event()
    monkeypatch.setattr(module, "export_static_report_pdf", lambda *a, **k: cancel.set())
    with pytest.raises(AnalysisCancelled):
        module.run_reviewed_report(source, annotation=annotation, output_root=output,
                                    should_cancel=cancel.is_set)
    root = next(output.iterdir())
    assert not (root / "manifest.json").exists()
    assert not (root / "report.html").exists()
