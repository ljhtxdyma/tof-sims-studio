"""Regression coverage for public CLI data contracts found during the full audit."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.cli import main
from tof_sims_studio.profiling import profile_raw_streaming


def test_top_peaks_json_remains_parseable_when_csv_is_requested(tmp_path, capsys):
    asc = tmp_path / "001_Pos_Synthetic~pb1.asc"
    offsets = np.linspace(-3, 3, 61)
    asc.write_text(
        "".join(
            f"{10000 + index},{41.0386 + offset * .0025:.7f},"
            f"{round(900 * np.exp(-.5 * offset ** 2))}\n"
            for index, offset in enumerate(offsets)
        ),
        encoding="ascii",
    )
    csv_path = tmp_path / "peaks.csv"

    assert main(["top-peaks", str(asc), "--json", "--csv", str(csv_path)]) == 0

    output = capsys.readouterr()
    payload = json.loads(output.out)
    assert payload["n_detected"] >= 1
    assert payload["peaks"][0]["mass_mz"] > 41
    assert csv_path.is_file()
    assert "CSV written to:" in output.err


def test_profile_self_time_and_cumulative_rankings_use_their_own_metric(
    tmp_path, monkeypatch
):
    raw = tmp_path / "sample.raw"
    raw.write_bytes(b"synthetic fixture")
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary",
        lambda *_args, **_kwargs: SimpleNamespace(n_events=42),
    )

    class Stats:
        stats = {
            ("outer.py", 1, "outer"): (1, 1, 0.1, 10.0, {}),
            ("inner.py", 2, "inner"): (4, 4, 8.0, 8.0, {}),
        }

        def __init__(self, _profile):
            pass

        def sort_stats(self, _metric):
            return self

    monkeypatch.setattr("tof_sims_studio.profiling.pstats.Stats", Stats)
    report = profile_raw_streaming(raw, top=1)

    assert report.n_events == 42
    assert report.top_cumulative[0]["function"] == "outer (outer.py)"
    assert report.top_tottime[0]["function"] == "inner (inner.py)"


def test_batch_missing_explicit_input_fails_before_analyzing_any_file(
    tmp_path, monkeypatch, capsys
):
    existing = tmp_path / "exists.raw"
    existing.write_bytes(b"synthetic fixture")
    missing = tmp_path / "missing.raw"
    calls = []

    def fake_batch(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(status="completed", report_path="report.html", failed_count=0)

    monkeypatch.setattr("tof_sims_studio.pipeline.run_batch_auto_analysis", fake_batch)

    assert main([
        "analyze-batch", str(existing), str(missing), "--out", str(tmp_path / "out")
    ]) == 1
    assert not calls
    assert str(missing) in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("suffix", [".raw", ".ita", ".imzML"])
def test_inspect_missing_file_reports_error_before_plugin_execution(
    tmp_path, monkeypatch, capsys, suffix
):
    missing = tmp_path / f"missing{suffix}"
    calls = []

    def detect(path):
        calls.append(path)
        return []

    monkeypatch.setattr("tof_sims_studio.plugins.detect_format_adapters", detect)

    assert main(["inspect-format", str(missing), "--json"]) == 1
    assert not calls
    output = capsys.readouterr()
    assert str(missing) in output.err
    assert output.out == ""


def test_inspect_json_keeps_third_party_diagnostics_off_stdout(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "sample.ita"
    path.write_bytes(b"synthetic fixture")

    def read_metadata(_path):
        print("third-party diagnostic")
        return SimpleNamespace(to_dict=lambda: {"count": 3})

    adapter = SimpleNamespace(
        plugin_id="format.pyspm",
        health=lambda: SimpleNamespace(
            to_dict=lambda: {"available": True, "message": "available"}
        ),
        read_metadata=read_metadata,
    )
    monkeypatch.setattr(
        "tof_sims_studio.plugins.detect_format_adapters", lambda _path: [adapter]
    )

    assert main(["inspect-format", str(path), "--json"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)[0]["metadata"] == {"count": 3}
    assert "third-party diagnostic" in output.err
