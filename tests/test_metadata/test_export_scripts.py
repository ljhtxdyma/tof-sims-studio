"""Keep maintenance exports auditable and separate from source data."""
from __future__ import annotations

import csv
from pathlib import Path
import struct
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts import batch_calibrate_export, export_all_asc


def _raw(path: Path, polarity: str | None = "Positive") -> Path:
    fields = ["Acquire Type=Spectrum", "Raster Resolution=2",
              "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
              "Time Resolution (ps)=1.0", "Time Per Channel (pSec)=100"]
    if polarity is not None:
        fields.append(f"Polarity={polarity}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\n".join(fields).encode().ljust(20000, b"\0") +
                     struct.pack("<II", (0x20 << 26) | 1000000, 0))
    return path


def _manifest(directory):
    with (directory / "quality_manifest.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.mark.parametrize("calibration", ["", "garbage", "(12,C,12)",
    "(nan,C,12),(16,O,16)", "(12,C,0),(16,O,16)"])
def test_missing_or_insufficient_header_anchors_are_unknown(calibration):
    assert export_all_asc._estimate_rms_ppm({"Calibration": calibration}) is None


def test_header_anchor_rms_is_evidence_not_an_accuracy_rating():
    rms = export_all_asc._estimate_rms_ppm({"Calibration": "(12.00012,C,12),(16.00016,O,16)"})
    assert rms == pytest.approx(10.0)


def test_header_export_without_anchors_has_unknown_quality_and_preserves_source(tmp_path):
    raw = _raw(tmp_path / "input.raw")
    original = raw.read_bytes()
    output = tmp_path / "exports"
    assert export_all_asc.main(["--raw", str(raw), "--output-dir", str(output)]) == 0
    record, = _manifest(output)
    assert record["quality"] == "UNKNOWN"
    assert record["rms_ppm"] == ""
    assert record["polarity"] == "Positive"
    assert record["calibration_source"] == "raw_header"
    assert record["counts"] == "1"
    assert raw.read_bytes() == original


def test_duplicate_stems_have_distinct_output_files(tmp_path):
    first = _raw(tmp_path / "one/same.raw")
    second = _raw(tmp_path / "two/same.raw")
    output = tmp_path / "exports"
    assert export_all_asc.main(["--raw", str(first), "--raw", str(second),
                                "--output-dir", str(output)]) == 0
    records = _manifest(output)
    assert len(records) == 2
    assert len({record["output"] for record in records}) == 2
    assert all(Path(record["output"]).is_file() for record in records)


def test_existing_output_directory_is_never_overwritten(tmp_path):
    raw = _raw(tmp_path / "input.raw")
    output = tmp_path / "exports"
    output.mkdir()
    sentinel = output / "quality_manifest.csv"
    sentinel.write_text("previous run", encoding="utf-8")
    assert export_all_asc.main(["--raw", str(raw), "--output-dir", str(output)]) == 1
    assert sentinel.read_text(encoding="utf-8") == "previous run"
    assert list(output.iterdir()) == [sentinel]


def test_default_output_is_a_fresh_validation_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(export_all_asc, "REPO_ROOT", tmp_path)
    first = export_all_asc._create_output_dir(None, "header")
    second = export_all_asc._create_output_dir(None, "header")
    assert first != second
    assert first.parent == second.parent == tmp_path / ".validation/asc_exports"
    assert not (tmp_path / "Examples").exists()


def test_failure_is_recorded_and_returns_nonzero_without_discarding_success(tmp_path):
    raw = _raw(tmp_path / "input.raw")
    missing = tmp_path / "missing.raw"
    output = tmp_path / "exports"
    assert export_all_asc.main(["--raw", str(missing), "--raw", str(raw),
                                "--output-dir", str(output)]) == 1
    failed, passed = _manifest(output)
    assert failed["result"] == "FAIL" and failed["error"]
    assert passed["result"] == "EXPORTED"
    assert Path(passed["output"]).exists()


@pytest.mark.parametrize("polarity", ["Positive", None])
def test_calibrated_export_checks_actual_header_before_histogram(tmp_path, monkeypatch, polarity):
    from tof_sims_studio.pipeline import cross_section

    raw = _raw(tmp_path / "misleading_Neg_filename.raw", polarity)
    def unexpected(*args, **kwargs):
        pytest.fail("unsupported polarity must stop before histogram construction")
    monkeypatch.setattr(cross_section, "_build_tick_histogram", unexpected)
    output = tmp_path / "exports"
    assert batch_calibrate_export.main(["--raw", str(raw), "--output-dir", str(output)]) == 1
    record, = _manifest(output)
    assert "validated negative-ion" in record["error"]
    assert not list(output.glob("*.asc"))


def test_calibrated_export_uses_public_calibration_result(tmp_path, monkeypatch):
    calls = []
    raw = tmp_path / "input.raw"
    output = tmp_path / "output.asc"
    def calibrate(path):
        calls.append(path)
        return SimpleNamespace(slope=0.01, intercept=0.0, rms_residual_ppm=30.0, n_fit_peaks=4)
    def write(path, target, *, calibration_override):
        assert (path, target, calibration_override) == (raw, output, (0.01, 0.0))
        return SimpleNamespace(channel_rows=3, total_counts=5)
    monkeypatch.setattr("tof_sims_studio.pipeline.cross_section.calibrate_cross_section_raw", calibrate)
    monkeypatch.setattr("tof_sims_studio.validation.tofdr_asc_writer.write_tofdr_asc", write)
    result = batch_calibrate_export._export_calibrated(raw, output)
    assert calls == [raw]
    assert result["quality"] == "FIT_ACCEPTED"
    assert result["fit_peaks"] == 4


@pytest.mark.parametrize("residual", [float("nan"), float("inf"), 2000.0])
def test_calibrated_export_rejects_unusable_fit_residual(tmp_path, monkeypatch, residual):
    monkeypatch.setattr("tof_sims_studio.pipeline.cross_section.calibrate_cross_section_raw",
                        lambda path: SimpleNamespace(rms_residual_ppm=residual))
    with pytest.raises(ValueError, match="outside export limit"):
        batch_calibrate_export._export_calibrated(tmp_path / "input.raw", tmp_path / "output.asc")


@pytest.mark.parametrize("script", ["export_all_asc.py", "batch_calibrate_export.py"])
def test_explicit_cli_failure_has_nonzero_exit_outside_checkout(tmp_path, script):
    root = Path(__file__).resolve().parents[2]
    output = tmp_path / "exports"
    result = subprocess.run([sys.executable, str(root / "scripts" / script), "--raw",
                             str(tmp_path / "missing.raw"), "--output-dir", str(output)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stdout + result.stderr
    record, = _manifest(output)
    assert record["result"] == "FAIL"
