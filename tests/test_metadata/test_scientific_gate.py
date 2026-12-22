"""The scientific gate must not claim success without real-data slow tests."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from scripts import scientific_gate


def _fake_repo(root):
    for relative in scientific_gate.REQUIRED_ASSETS:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    return root


@pytest.mark.parametrize(
    "line,expected",
    [
        ("35 passed in 12.00s", {"passed": 35, "failed": 0, "skipped": 0, "errors": 0, "deselected": 0}),
        ("34 passed, 1 skipped in 12.00s", {"passed": 34, "failed": 0, "skipped": 1, "errors": 0, "deselected": 0}),
        ("1 failed, 33 passed, 1 skipped, 1 error in 12.00s", {"passed": 33, "failed": 1, "skipped": 1, "errors": 1, "deselected": 0}),
        ("35/3198 tests collected (3163 deselected) in 7.46s", {"passed": 0, "failed": 0, "skipped": 0, "errors": 0, "deselected": 3163}),
    ],
)
def test_parse_pytest_summary(line, expected):
    assert scientific_gate.parse_pytest_summary(line) == expected


def test_missing_assets_fail_before_running_pytest(tmp_path):
    output = tmp_path / "out"
    code = scientific_gate.main([
        "--repo-root", str(tmp_path), "--output-dir", str(output),
    ])
    assert code == 2
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "missing_assets"
    assert summary["missing_assets"]
    assert summary["present_assets"] == []


def test_skipped_slow_tests_fail_unless_explicitly_allowed(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path / "repo")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="34 passed, 1 skipped in 12.00s\n")

    monkeypatch.setattr(scientific_gate.subprocess, "run", fake_run)
    output = tmp_path / "out"
    assert scientific_gate.main(["--repo-root", str(root), "--output-dir", str(output)]) == 1
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "failed"
    assert summary["counts"]["skipped"] == 1
    assert calls[0][0][-3:] == ["-rs", "--basetemp", str(output / "pytest_tmp")]
    assert calls[0][1]["env"]["NUMBA_DISABLE_JIT"] == "1"

    allowed = tmp_path / "out_allowed"
    assert scientific_gate.main([
        "--repo-root", str(root), "--output-dir", str(allowed), "--allow-skipped",
    ]) == 0
    assert json.loads((allowed / "summary.json").read_text(encoding="utf-8"))["status"] == "passed"


def test_all_passed_returns_zero_and_records_counts(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path / "repo")
    monkeypatch.setattr(
        scientific_gate.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="35 passed in 12.00s\n"),
    )
    output = tmp_path / "out"
    assert scientific_gate.main(["--repo-root", str(root), "--output-dir", str(output)]) == 0
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "passed"
    assert summary["counts"]["passed"] == 35
    assert (output / "pytest.log").read_text(encoding="utf-8") == "35 passed in 12.00s\n"


def test_collect_only_never_records_a_gate_pass(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path / "repo")
    monkeypatch.setattr(
        scientific_gate.subprocess, "run",
        lambda *a, **k: SimpleNamespace(
            returncode=0, stdout="35/3198 tests collected (3163 deselected) in 7.46s\n",
        ),
    )
    output = tmp_path / "out"
    assert scientific_gate.main([
        "--repo-root", str(root), "--output-dir", str(output), "--collect-only",
    ]) == 0
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "collected"
    assert summary["collect_only"] is True
    assert "--collect-only" in summary["command"]
    assert summary["counts"]["deselected"] == 3163


def test_failed_collection_is_not_reported_as_collected(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path / "repo")
    monkeypatch.setattr(
        scientific_gate.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=2, stdout="ERROR collecting test_x.py\n"),
    )
    output = tmp_path / "out"
    assert scientific_gate.main([
        "--repo-root", str(root), "--output-dir", str(output), "--collect-only",
    ]) == 1
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "failed"
