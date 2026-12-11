"""Organic-positive calibration must anchor on the hydrocarbon series.

In a pure-organic sample (no metals) every inorganic lock species grabs a nearby
organic peak, so ~half the coarse lock matches are spurious. The coarse fit must
therefore be robust to ~50% outliers (RANSAC), or the hydrocarbon anchors get
lost and the whole spectrum is left mis-calibrated.
"""
import pathlib

import pytest

from tof_sims_studio.core.analysis.peak_detection import detect_peaks
from tof_sims_studio.pipeline.peak_annotation import (
    _apply_lock_mass_calibration,
    build_total_spectrum_summary,
)

RAW = pathlib.Path(__file__).resolve().parents[2] / "Examples/organic/057_Pos_1_.raw"


@pytest.mark.skipif(not RAW.exists(), reason="organic example raw missing")
def test_057_organic_positive_calibrates_on_hydrocarbons():
    summary = build_total_spectrum_summary(str(RAW), use_sqrt_grid=True)
    detected = detect_peaks(summary.mass_axis, summary.intensity.astype(float), snr=3.0)
    peaks = [
        {"mass": d.mass, "intensity": d.intensity, "index": d.index} for d in detected
    ]
    _, cal = _apply_lock_mass_calibration(peaks, polarity="Positive")
    assert cal["status"] == "applied"
    assert cal["rms_residual_ppm"] < 30.0
    labels = [p["label"] for p in cal["matched_locks"]]
    hydrocarbons = sum(
        1 for name in ("CH3", "C2H3", "C3H5", "C4H7", "C5H9") if name in labels
    )
    assert hydrocarbons >= 3
