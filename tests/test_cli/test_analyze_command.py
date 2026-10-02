import json
import subprocess
import sys


def test_cli_analyze_reports_pipeline_errors_without_traceback(monkeypatch, tmp_path, capsys):
    import tof_sims_studio.cli as cli
    import tof_sims_studio.pipeline as pipeline

    def fake_run_auto_analysis(*_args, **_kwargs):
        raise ValueError("unsupported data_type='unknown'")

    monkeypatch.setattr(pipeline, "run_auto_analysis", fake_run_auto_analysis)

    code = cli.main(["analyze", str(tmp_path / "bad.raw"), "--out", str(tmp_path / "out")])

    captured = capsys.readouterr()
    assert code == 1
    assert "Error: unsupported data_type='unknown'" in captured.err
    assert "Traceback" not in captured.err


def test_cli_top_level_help_does_not_launch_gui():
    cmd = [sys.executable, "-m", "tof_sims_studio", "--help"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
    assert "analyze" in result.stdout


def test_cli_module_help_runs_main():
    cmd = [sys.executable, "-m", "tof_sims_studio.cli", "--help"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
    assert "analyze" in result.stdout


def test_cli_analyze_help_includes_reference_root():
    cmd = [sys.executable, "-m", "tof_sims_studio", "analyze", "--help"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    assert "--reference-root" in result.stdout


def test_cli_analyze_batch_help_exits_without_gui():
    cmd = [sys.executable, "-m", "tof_sims_studio", "analyze-batch", "--help"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    assert "--recursive" in result.stdout
    assert "--stop-on-error" in result.stdout


def test_cli_help_includes_inspect_format():
    cmd = [sys.executable, "-m", "tof_sims_studio", "--help"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    assert "inspect-format" in result.stdout


def test_cli_unknown_command_exits_without_gui():
    cmd = [sys.executable, "-m", "tof_sims_studio", "not-a-command"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 2
    assert "invalid choice" in result.stderr or "usage:" in result.stderr


def test_cli_plugins_json_exits_without_gui():
    cmd = [sys.executable, "-m", "tof_sims_studio", "plugins", "--json"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload
    assert any(entry["plugin_id"] == "format.pyimzml" for entry in payload)


def test_cli_inspect_format_routes_imzml_without_gui(tmp_path):
    path = tmp_path / "sample.imzML"
    path.write_text("<imzML />", encoding="utf-8")
    cmd = [sys.executable, "-m", "tof_sims_studio", "inspect-format", str(path), "--json"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload
    assert payload[0]["plugin_id"] == "format.pyimzml"
    assert payload[0]["supported_extension"] is True


def test_cli_analyze_missing_args_exits_without_gui():
    cmd = [sys.executable, "-m", "tof_sims_studio", "analyze"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)

    assert result.returncode == 2
    assert "raw_path" in result.stderr or "--out" in result.stderr


def test_cli_analyze_creates_result_package(sample_raw_small, tmp_path):
    cmd = [
        sys.executable,
        "-m",
        "tof_sims_studio",
        "analyze",
        str(sample_raw_small),
        "--out",
        str(tmp_path),
        "--n-mass-bins",
        "200",
        "--top-n-peaks",
        "3",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stderr
    assert "report.html" in result.stdout

    packages = list(tmp_path.glob("analysis_*"))
    assert len(packages) == 1

    report_path = packages[0] / "report.html"
    assert report_path.exists()

    manifest = json.loads((packages[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["data_type"] == "spectrum"
    assert manifest["status"] in {"completed", "completed_with_warnings"}
