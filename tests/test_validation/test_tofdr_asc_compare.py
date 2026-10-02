from pathlib import Path

import pytest

from tof_sims_studio.validation import compare_raw_to_tofdr_asc


def _asc_for_raw(raw_path: Path) -> Path:
    return raw_path.with_name(f"{raw_path.stem}~pb1.asc")


@pytest.mark.slow
def test_tofdr_asc_comparison_matches_009_export_exactly(sample_raw_small):
    asc_path = _asc_for_raw(sample_raw_small)
    if not asc_path.exists():
        pytest.skip("TOF-DR ASC export not found")

    result = compare_raw_to_tofdr_asc(sample_raw_small, asc_path)

    assert result.counts_match_exactly
    assert result.studio_counts_on_asc_channels == result.asc_total_counts
    assert result.mass_error_max_abs_da < 1e-6


@pytest.mark.slow
def test_tofdr_asc_comparison_matches_003_high_mass_overflow(project_root):
    raw_path = project_root / "Examples" / "003_Pos_1_#20260609.raw"
    asc_path = _asc_for_raw(raw_path)
    if not raw_path.exists() or not asc_path.exists():
        pytest.skip("003 RAW/ASC reference pair not found")

    result = compare_raw_to_tofdr_asc(raw_path, asc_path)

    assert result.counts_match_exactly
    assert result.studio_counts_on_asc_channels == result.asc_total_counts
    assert result.mass_error_max_abs_da < 1e-6


@pytest.mark.slow
def test_tofdr_asc_comparison_matches_008_depth_profile_export(sample_raw_large):
    asc_path = _asc_for_raw(sample_raw_large)
    if not asc_path.exists():
        pytest.skip("TOF-DR ASC export not found")

    result = compare_raw_to_tofdr_asc(sample_raw_large, asc_path)

    assert result.counts_match_exactly
    assert result.studio_counts_on_asc_channels == result.asc_total_counts
    assert result.mass_error_max_abs_da < 1e-6


# --- Polarity / sample-type coverage ---
# Uses the Examples/data/20260612/ corpus: 6 matched Pos/Neg pairs of the same
# physical samples (#345, #3906, #5683, #332, #335, #344), each with a full
# .raw + .asc + .dat + .txt quartet. compare_raw_to_tofdr_asc is
# polarity-agnostic (reads polarity from the header); these tests close the
# Positive-only coverage gap.


@pytest.mark.slow
def test_tofdr_asc_comparison_matches_neg_345(project_root):
    """Negative-polarity RAW must parse counts exactly vs its vendor ASC.

    Two-tier contract: counts must match exactly (parsing-correctness proof);
    mass is bounded loosely (5 Da) because the vendor re-calibrates (lock-mass)
    before exporting the .asc while studio reads the raw header calibration.
    The distinction is documented in docs/phi_raw_format_forensics.md.
    """
    raw_path = project_root / "Examples" / "data" / "20260612" / "011_Neg_1_#345.raw"
    asc_path = raw_path.with_name(f"{raw_path.stem}~pb1.asc")
    if not raw_path.exists() or not asc_path.exists():
        pytest.skip("Neg #345 RAW/ASC pair not found")

    result = compare_raw_to_tofdr_asc(raw_path, asc_path)

    assert result.counts_match_exactly
    assert result.studio_counts_on_asc_channels == result.asc_total_counts
    # Loose mass bound: header vs vendor-relocked calibration gap.
    assert result.mass_error_max_abs_da < 5.0


@pytest.mark.slow
def test_tofdr_asc_comparison_cross_polarity_344(project_root):
    """Sample #344 in BOTH polarities must each parse counts exactly.

    A polarity-conditional parsing bug would pass one polarity and fail the
    other; this test catches that. Mass uses the loose bound (spec section 8).
    """
    base = project_root / "Examples" / "data" / "20260612"
    pairs = [
        (base / "006_Pos_6_#344.raw", base / "006_Pos_6_#344~pb1.asc"),
        (base / "007_Neg_6_#344.raw", base / "007_Neg_6_#344~pb1.asc"),
    ]
    for raw_path, asc_path in pairs:
        if not raw_path.exists() or not asc_path.exists():
            pytest.skip("#344 Pos/Neg pair not found")

        result = compare_raw_to_tofdr_asc(raw_path, asc_path)
        assert result.counts_match_exactly, f"{raw_path.name}: counts mismatch"
        assert result.mass_error_max_abs_da < 5.0, f"{raw_path.name}: mass drift"


@pytest.mark.slow
def test_tofdr_asc_comparison_cross_polarity_335(project_root):
    """Sample #335 in BOTH polarities must each parse counts exactly.

    Mass uses the loose bound (spec section 8: header vs vendor-relocked).
    """
    base = project_root / "Examples" / "data" / "20260612"
    pairs = [
        (base / "005_Pos_5_#335.raw", base / "005_Pos_5_#335~pb1.asc"),
        (base / "008_Neg_5_#335.raw", base / "008_Neg_5_#335~pb1.asc"),
    ]
    for raw_path, asc_path in pairs:
        if not raw_path.exists() or not asc_path.exists():
            pytest.skip("#335 Pos/Neg pair not found")

        result = compare_raw_to_tofdr_asc(raw_path, asc_path)
        assert result.counts_match_exactly, f"{raw_path.name}: counts mismatch"
        assert result.mass_error_max_abs_da < 5.0, f"{raw_path.name}: mass drift"


@pytest.mark.slow
def test_tofdr_asc_comparison_matches_pos_332(project_root):
    """Second sample-type cluster (20260612 set vs the 008/009 Sapphire set).

    Mass uses the loose bound (spec section 8: header vs vendor-relocked).
    """
    raw_path = project_root / "Examples" / "data" / "20260612" / "004_Pos_4_#332.raw"
    asc_path = raw_path.with_name(f"{raw_path.stem}~pb1.asc")
    if not raw_path.exists() or not asc_path.exists():
        pytest.skip("Pos #332 RAW/ASC pair not found")

    result = compare_raw_to_tofdr_asc(raw_path, asc_path)

    assert result.counts_match_exactly
    assert result.studio_counts_on_asc_channels == result.asc_total_counts
    assert result.mass_error_max_abs_da < 5.0
