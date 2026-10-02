from types import SimpleNamespace
import json

import pytest

from tof_sims_studio import APP_AUTHOR, APP_COPYRIGHT
import tof_sims_studio.pipeline.batch as batch
from tof_sims_studio.pipeline.batch import discover_raw_files, run_batch_auto_analysis


def test_discover_raw_files_from_folder_is_sorted_and_unique(tmp_path):
    input_root = tmp_path / "input"
    input_root.mkdir()
    (input_root / "b.RAW").write_bytes(b"b")
    (input_root / "a.raw").write_bytes(b"a")
    (input_root / "ignore.txt").write_text("ignore", encoding="utf-8")

    files = discover_raw_files([input_root, input_root / "a.raw"])

    assert [path.name for path in files] == ["a.raw", "b.RAW"]


def test_run_batch_auto_analysis_writes_summary(monkeypatch, tmp_path):
    input_root = tmp_path / "input"
    input_root.mkdir()
    first = input_root / "a.raw"
    second = input_root / "b.raw"
    first.write_bytes(b"a")
    second.write_bytes(b"b")

    def fake_run_auto_analysis(raw_path, *, output_root, **_kwargs):
        package_root = output_root / f"analysis_{raw_path.stem}"
        package_root.mkdir(parents=True)
        (package_root / "report.html").write_text("<html></html>", encoding="utf-8")
        return SimpleNamespace(
            package=SimpleNamespace(root=package_root, report="report.html"),
            status=SimpleNamespace(value="completed"),
            warnings=[],
        )

    monkeypatch.setattr(batch, "run_auto_analysis", fake_run_auto_analysis)

    result = run_batch_auto_analysis([input_root], output_root=tmp_path / "out")

    assert result.status == "completed"
    assert result.failed_count == 0
    assert result.manifest_path.exists()
    assert result.report_path.exists()
    assert result.summary_csv_path.exists()
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["software_author"] == APP_AUTHOR
    assert manifest["copyright"] == APP_COPYRIGHT
    assert [item.input_path.name for item in result.items] == ["a.raw", "b.raw"]
    assert "results/analysis_a/report.html" in result.report_path.read_text(encoding="utf-8")


def test_run_batch_auto_analysis_records_failures_and_continues(monkeypatch, tmp_path):
    input_root = tmp_path / "input"
    input_root.mkdir()
    (input_root / "a.raw").write_bytes(b"a")
    (input_root / "b.raw").write_bytes(b"b")

    def fake_run_auto_analysis(raw_path, *, output_root, **_kwargs):
        if raw_path.name == "a.raw":
            raise RuntimeError("bad raw")
        package_root = output_root / f"analysis_{raw_path.stem}"
        package_root.mkdir(parents=True)
        (package_root / "report.html").write_text("<html></html>", encoding="utf-8")
        return SimpleNamespace(
            package=SimpleNamespace(root=package_root, report="report.html"),
            status=SimpleNamespace(value="completed_with_warnings"),
            warnings=[{"message": "warn"}],
        )

    monkeypatch.setattr(batch, "run_auto_analysis", fake_run_auto_analysis)

    result = run_batch_auto_analysis([input_root], output_root=tmp_path / "out")

    assert result.status == "completed_with_warnings"
    assert result.failed_count == 1
    assert result.items[0].status == "failed"
    assert result.items[0].error == "bad raw"
    assert result.items[1].warning_count == 1


def test_run_batch_auto_analysis_rejects_empty_inputs(tmp_path):
    with pytest.raises(ValueError, match="No RAW files"):
        run_batch_auto_analysis([tmp_path], output_root=tmp_path / "out")
