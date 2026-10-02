from pathlib import Path

import pytest

from tof_sims_studio.validation import (
    compare_raw_to_tofdr_nominal_asc,
    looks_like_nominal_asc,
)


def _write_asc(path: Path, rows: list[tuple[int, float, int]]) -> Path:
    path.write_text(
        "".join(f"{channel}, {mass}, {counts}\n" for channel, mass, counts in rows),
        encoding="utf-8",
    )
    return path


def test_looks_like_nominal_asc_accepts_integer_masses(tmp_path):
    asc = _write_asc(tmp_path / "nominal.asc", [(43893, 1.0, 100), (52477, 2.0, 50)])

    assert looks_like_nominal_asc(asc)


def test_looks_like_nominal_asc_rejects_per_channel_masses(tmp_path):
    asc = _write_asc(
        tmp_path / "channels.asc",
        [(48279, 2.0001187, 1), (48280, 2.0002553, 3)],
    )

    assert not looks_like_nominal_asc(asc)


def test_looks_like_nominal_asc_rejects_empty_file(tmp_path):
    asc = _write_asc(tmp_path / "empty.asc", [])

    assert not looks_like_nominal_asc(asc)


# --- Real-corpus cross-polarity coverage (Examples/data/20240819) ---
# These TOF-DR exports are the nominal-mass ASC variant: one row per integer
# m/z integrating every event whose calibrated mass rounds to that m/z. The
# thresholds below come from the measured comparison on 2026-07-18: totals
# reproduce within 0.06%, top-20 mean relative error is 0.24-0.48%, and the
# worst top-20 row is 5.11% (overlapping adjacent cluster peaks that TOF-DR
# redistributes during peak fitting). Documented in
# docs/phi_raw_format_forensics.md.


@pytest.mark.slow
def test_per_channel_exports_are_not_classified_as_nominal(sample_raw_small):
    asc_path = sample_raw_small.with_name(f"{sample_raw_small.stem}~pb1.asc")
    if not asc_path.exists():
        pytest.skip("TOF-DR per-channel ASC export not found")

    assert not looks_like_nominal_asc(asc_path)


@pytest.mark.slow
@pytest.mark.parametrize(
    "stem",
    [
        "TEST_038_Neg_sgs",
        "TEST_040_Neg_sgs",
        "TEST_042_Pos_sgs",
    ],
)
def test_tofdr_nominal_asc_comparison_20240819(project_root, stem):
    raw_path = project_root / "Examples" / "data" / "20240819" / f"{stem}.raw"
    asc_path = raw_path.with_name(f"{stem}~pb1.asc")
    if not raw_path.exists() or not asc_path.exists():
        pytest.skip(f"{stem} RAW/ASC pair not found")
    assert looks_like_nominal_asc(asc_path)

    result = compare_raw_to_tofdr_nominal_asc(raw_path, asc_path)

    assert abs(result.total_count_ratio - 1.0) <= 0.005
    assert result.top_masses_checked == 20
    assert result.top_mass_mean_rel_error <= 0.01
    assert result.top_mass_max_rel_error <= 0.06


@pytest.mark.slow
def test_tofdr_nominal_asc_comparison_covers_both_polarities(project_root):
    base = project_root / "Examples" / "data" / "20240819"
    pairs = [
        ("TEST_038_Neg_sgs", "Negative"),
        ("TEST_042_Pos_sgs", "Positive"),
    ]
    seen = set()
    for stem, _polarity in pairs:
        raw_path = base / f"{stem}.raw"
        asc_path = raw_path.with_name(f"{stem}~pb1.asc")
        if not raw_path.exists() or not asc_path.exists():
            pytest.skip(f"{stem} RAW/ASC pair not found")
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader

        header = PhiRawReader().read_header(raw_path)
        polarity = str(header.get("Polarity", ""))
        assert _polarity in polarity
        seen.add(_polarity)
    assert seen == {"Negative", "Positive"}
