"""End-to-end: the interactive annotation now yields a rich, calibrated peak list."""
import pathlib

import pytest

from tof_sims_studio.pipeline.peak_annotation import annotate_total_spectrum

RAW = pathlib.Path(__file__).resolve().parents[2] / "Examples/009_TOF_Pos_Sample_led-Sapphire.raw"


@pytest.mark.skipif(not RAW.exists(), reason="example raw missing")
def test_009_full_peak_list_is_rich_and_has_known_ions():
    ann = annotate_total_spectrum(str(RAW))
    assert ann.peak_list is not None
    masses = [p.mass for p in ann.peak_list.peaks]
    assert len(masses) >= 30                                   # was 8
    assert any(abs(m - 68.9256) < 0.03 for m in masses)        # Ga+
    assert any(abs(m - 26.9815) < 0.03 for m in masses)        # Al+
    # the strong Ga+ peak collapses to a single entry (no over-segmentation)
    ga = [m for m in masses if abs(m - 68.9256) < 0.05]
    assert len(ga) <= 2


@pytest.mark.skipif(not RAW.exists(), reason="example raw missing")
def test_009_calibration_applied_with_rich_anchors():
    ann = annotate_total_spectrum(str(RAW))
    cal = ann.calibration
    assert cal.get("status") == "applied"
    assert cal.get("rms_residual_ppm") < 30.0
    assert cal.get("matched_lock_count", 0) >= 4


@pytest.mark.skipif(not RAW.exists(), reason="example raw missing")
def test_top_n_cap_still_supported():
    ann = annotate_total_spectrum(str(RAW), top_n_peaks=8)
    assert len(ann.peak_list.peaks) <= 8
