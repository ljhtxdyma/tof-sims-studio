"""The standalone renderer must preserve the report's scientific contract."""
import csv
import hashlib
import json
import struct

import pytest

from scripts import render_volume_offscreen as script
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.report_volume import build_report_ion_volume
from tof_sims_studio.reporting import volume_render


def _package(tmp_path, calibration, *, window=True, raw=None):
    package = tmp_path / "report package"
    (package / "tables").mkdir(parents=True)
    (package / "qc").mkdir()
    if raw is None:
        raw = tmp_path / "input.raw"
        raw.write_bytes(b"read-only synthetic input")
    digest = hashlib.sha256(raw.read_bytes()).hexdigest()
    (package / "manifest.json").write_text(json.dumps({"input_files": [str(raw)]}), "utf-8")
    (package / "provenance.json").write_text(json.dumps({"input_file_hash": digest}), "utf-8")
    peak = {"mass": 204.0, "intensity": 7.0, "formula": "C", "ion_label": "C+"}
    if window:
        peak.update(lo_mass=203.0, hi_mass=205.0)
    with (package / "tables/peaks.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=peak)
        writer.writeheader()
        writer.writerow(peak)
    if calibration is not None:
        (package / "qc/peak_annotation.json").write_text(
            json.dumps({"mass_calibration": calibration, "source": str(raw),
                        "source_sha256": digest}), encoding="utf-8")
    return package


def _neighboring_raw(path):
    header = "\n".join([
        "AcquisitionType: Phased Profile", "NoFrames: 1", "NoSputCycles: 1",
        "FramesPerCycle: 1", "Acquire Type=Phased Profile", "Polarity=Positive",
        "Cycles=1", "Raster Resolution=4", "SystemEx=nanoTOF3+",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Ion Species=Bi",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    events = b"".join(struct.pack("<II", (0x20 << 26) |
                      int(calibration.mass_to_time_ticks(mass)), x)
                      for mass, x in [(51.0, 0), (54.0, 1)])
    barrier = struct.pack("<II", 0x20 << 26, 0x40000000) + b"Length_(s):15    "
    path.write_bytes(header.ljust(20000, b"\0") + events + barrier)
    return path


@pytest.mark.parametrize("window", [True, False])
def test_script_uses_published_fit_and_exact_window(tmp_path, monkeypatch, window):
    calibration = {"status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0}
    raw = _neighboring_raw(tmp_path / "neighbors.raw")
    package = _package(tmp_path, calibration, window=window, raw=raw)
    before = raw.read_bytes()

    def render_without_gl(raw_path, package_root, *, peaks, **kwargs):
        # Exercise the real numerical route while replacing only the graphical
        # renderer. This proves script dispatch/data preservation, not GL output.
        assert package_root == package
        assert kwargs["turntable_frames"] == 36
        peak, = peaks
        assert peak["best_ion_label"] == "C+"
        assert peak["best_formula"] == "C"
        result, evidence = build_report_ion_volume(
            raw_path, peak, calibration=kwargs["calibration"], max_cycles=kwargs["max_cycles"])
        assert result.volume[0, 0, 0] == 1
        assert result.volume[0, 0, 1] == 0
        assert result.volume.sum() == 1
        return [{"mass": peak["mass"], "status": "rendered", "total_counts": 1, **evidence}]

    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts", render_without_gl)
    assert script.main([str(raw), str(package)]) == 0
    record, = json.loads((package / "tables/ion_volumes_napari.json").read_text("utf-8"))
    integration = record["integration"]
    display = [203.0, 205.0] if window else [203.75, 204.25]
    assert integration["display_window"] == display
    assert integration["source_window"] == pytest.approx([value / 4 for value in display])
    assert integration["method"] == "inclusive_raw_event_mass_bounds"
    assert integration["calibration"] == calibration
    assert record["tic_by_cycle"] == [1]
    assert record["source_validation"]["source_sha256"] == hashlib.sha256(before).hexdigest()
    assert raw.read_bytes() == before


@pytest.mark.parametrize("calibration", [
    None, {}, {"status": "applied"}, {"status": "unknown"},
    {"status": "applied", "sqrt_slope": 0.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": float("nan")},
])
def test_missing_or_invalid_calibration_fails_before_renderer(tmp_path, monkeypatch, calibration):
    package = _package(tmp_path, calibration)
    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts",
                        lambda *args, **kwargs: pytest.fail("renderer must not run"))
    assert script.main([str(tmp_path / "missing.raw"), str(package)]) == 1
    assert not (package / "tables/ion_volumes_napari.json").exists()


@pytest.mark.parametrize("records, expected", [
    ([], 1), ([{"status": "empty"}], 1), ([{"status": "failed", "error": "bad window"}], 1),
    ([{"status": "rendered"}, {"status": "failed", "error": "bad fit"}], 1),
    ([{"status": "rendered"}], 0),
])
def test_explicit_uncalibrated_status_and_render_failures(tmp_path, monkeypatch, records, expected):
    package = _package(tmp_path, {"status": "not_applied"})

    def fake_renderer(*args, **kwargs):
        assert kwargs["calibration"] == {"status": "not_applied"}
        return records

    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts", fake_renderer)
    assert script.main([str(tmp_path / "input.raw"), str(package)]) == expected
    saved = json.loads((package / "tables/ion_volumes_napari.json").read_text("utf-8"))
    assert [{key: value for key, value in row.items() if key != "source_validation"}
            for row in saved] == records


def test_peak_loader_preserves_incomplete_window_and_calibration_markers(tmp_path):
    table = tmp_path / "peaks.csv"
    table.write_text("mass,intensity,lo_mass,hi_mass,uncalibrated_mass,calibrated_mass\n"
                     "204,1,203,,51,204\n", encoding="utf-8")
    peak, = script._read_peaks(table)
    assert peak["lo_mass"] == 203.0
    assert "hi_mass" not in peak  # The shared validator must reject a one-ended window.
    assert peak["uncalibrated_mass"] == 51.0
    assert peak["calibrated_mass"] == 204.0


@pytest.mark.parametrize("damage", [
    "wrong_requested_path", "changed_raw_bytes", "missing_hashes", "invalid_hash",
    "wrong_hash", "wrong_qc_source", "missing_qc_source", "wrong_manifest",
    "inconsistent_provenance", "missing_path_evidence",
])
def test_source_gate_rejects_unverifiable_or_mixed_package_before_writes(tmp_path, monkeypatch, damage):
    package = _package(tmp_path, {"status": "not_applied"})
    raw = tmp_path / "input.raw"
    qc_path = package / "qc/peak_annotation.json"
    qc = json.loads(qc_path.read_text("utf-8"))
    if damage == "wrong_requested_path":
        raw = tmp_path / "another.raw"
        raw.write_bytes((tmp_path / "input.raw").read_bytes())
    elif damage == "changed_raw_bytes":
        raw.write_bytes(b"a different acquisition")
    elif damage == "missing_hashes":
        qc.pop("source_sha256")
        (package / "provenance.json").unlink()
    elif damage == "invalid_hash":
        qc["source_sha256"] = "not-a-hash"
    elif damage == "wrong_hash":
        qc["source_sha256"] = "0" * 64
        (package / "provenance.json").unlink()
    elif damage == "wrong_qc_source":
        qc["source"] = str(tmp_path / "other.raw")
    elif damage == "missing_qc_source":
        qc.pop("source")
    elif damage == "wrong_manifest":
        (package / "manifest.json").write_text(json.dumps({"input_files": ["other.raw"]}), "utf-8")
    elif damage == "inconsistent_provenance":
        (package / "provenance.json").write_text(json.dumps({"input_file_hash": "0" * 64}), "utf-8")
    else:
        qc["source"] = "raw_event_high_resolution_total_spectrum"
        (package / "manifest.json").unlink()
    qc_path.write_text(json.dumps(qc), "utf-8")
    previous = package / "tables/ion_volumes_napari.json"
    previous.write_text("preserved previous artifacts", "utf-8")
    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts",
                        lambda *args, **kwargs: pytest.fail("renderer must not run"))
    assert script.main([str(raw), str(package)]) == 1
    assert previous.read_text("utf-8") == "preserved previous artifacts"
    assert not (package / "figures").exists()


@pytest.mark.parametrize("source", ["raw_event_high_resolution_total_spectrum",
                                    "pipeline_binned_total_spectrum"])
def test_automatic_report_uses_manifest_path_and_provenance_hash(tmp_path, monkeypatch, source):
    package = _package(tmp_path, {"status": "not_applied"})
    qc_path = package / "qc/peak_annotation.json"
    qc = json.loads(qc_path.read_text("utf-8"))
    qc.pop("source_sha256")
    qc["source"] = source
    qc_path.write_text(json.dumps(qc), "utf-8")
    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts",
                        lambda *args, **kwargs: [{"status": "rendered"}])
    assert script.main([str(tmp_path / "input.raw"), str(package)]) == 0
