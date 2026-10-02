"""Tests for the RAW streaming profiling harness."""
import json
from pathlib import Path

import pytest

from tof_sims_studio.profiling import (
    RawProfileReport,
    profile_raw_streaming,
    render_report_text,
)


def _synthetic_report() -> RawProfileReport:
    return RawProfileReport(
        raw_path="fake.raw",
        raw_size_bytes=424_000_000,
        wall_clock_seconds=3.5,
        throughput_mb_s=121.1,
        n_events=50_000_000,
        top_cumulative=[
            {"function": "build_total_spectrum_summary (peak_annotation.py)",
             "calls": 1, "cumulative_s": 3.5, "tottime_s": 0.1},
            {"function": "parse_events_numpy (event_parser.py)",
             "calls": 14, "cumulative_s": 2.1, "tottime_s": 1.8},
        ],
        top_tottime=[
            {"function": "parse_events_numpy (event_parser.py)",
             "calls": 14, "cumulative_s": 2.1, "tottime_s": 1.8},
        ],
    )


def test_render_report_text_mentions_throughput_and_top_function():
    report = _synthetic_report()
    text = render_report_text(report)
    assert "424.0 MB" in text
    assert "121.1 MB/s" in text
    assert "parse_events_numpy" in text
    assert "cumulative time" in text.lower()


def test_report_to_dict_is_json_serializable():
    report = _synthetic_report()
    # Must round-trip through json.dumps without error (CLI --json path).
    serialized = json.dumps(report.to_dict())
    restored = json.loads(serialized)
    assert restored["wall_clock_seconds"] == 3.5
    assert len(restored["top_cumulative"]) == 2


def test_cli_profile_help_exits_zero():
    """The `profile` subcommand is wired into argparse and shows help."""
    import subprocess

    result = subprocess.run(
        ["python", "-m", "tof_sims_studio.cli", "profile", "--help"],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
    )
    assert result.returncode == 0
    assert "profile" in result.stdout.lower() or "raw" in result.stdout.lower()


@pytest.mark.slow
def test_profile_real_008_raw(project_root):
    """End-to-end profiling on the real 424 MB 008 RAW."""
    raw_path = project_root / "Examples" / "008_TOF_Pos_Sample_led-Sapphire.raw"
    if not raw_path.exists():
        pytest.skip("008 RAW not found")
    report = profile_raw_streaming(raw_path, top=10)
    assert report.wall_clock_seconds > 0
    assert report.throughput_mb_s > 0
    assert report.n_events > 0
    assert len(report.top_cumulative) > 0
    # The top cumulative hotspot must be on the streaming path.
    top_funcs = " ".join(h["function"] for h in report.top_cumulative)
    assert any(
        token in top_funcs
        for token in ("peak_annotation", "event_parser", "spectrum_builder", "phi_raw")
    ), f"top hotspots not on streaming path: {top_funcs}"
