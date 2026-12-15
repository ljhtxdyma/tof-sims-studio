"""Mass calibration should avoid dead-time-distorted dominant peaks as anchors."""
import pathlib

import pytest

from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.pipeline.peak_annotation import _apply_lock_mass_calibration

RAW = pathlib.Path(__file__).resolve().parents[2] / "Examples/009_TOF_Pos_Sample_led-Sapphire.raw"


def _peak(mass, intensity, index):
    return {"mass": float(mass), "intensity": float(intensity), "index": index}


@pytest.mark.skipif(not RAW.exists(), reason="example raw missing")
def test_009_excludes_saturated_ga_monomers_from_anchors():
    """On 009 the Ga primary-beam monomers are detector-saturated; they must be
    dropped as anchors, improving the residual."""
    from tof_sims_studio.core.analysis.peak_detection import detect_peaks
    from tof_sims_studio.pipeline.peak_annotation import build_total_spectrum_summary

    summary = build_total_spectrum_summary(str(RAW), use_sqrt_grid=True)
    detected = detect_peaks(summary.mass_axis, summary.intensity.astype(float), snr=3.0)
    peaks = [
        {"mass": d.mass, "intensity": d.intensity, "index": d.index} for d in detected
    ]
    _, cal = _apply_lock_mass_calibration(peaks, polarity="Positive")
    labels = [p["label"] for p in cal.get("matched_locks", [])]
    assert cal["status"] == "applied"
    # Both Ga monomers exceed 50% of the max intensity (Ga primary beam) -> excluded.
    assert "69Ga" not in labels
    assert "71Ga" not in labels
    assert cal["rms_residual_ppm"] < 19.0       # was ~20.5 with Ga in the fit


def test_falls_back_to_all_peaks_when_exclusion_starves_anchors():
    """If dropping the dominant peak leaves < 3 anchors, keep using it."""
    peaks = [
        _peak(formula_mass("Ga"), 1.0e5, 0),    # dominant, at the correct mass
        _peak(formula_mass("Al"), 500.0, 1),
        _peak(formula_mass("In"), 200.0, 2),
    ]
    _, cal = _apply_lock_mass_calibration(peaks, polarity="Positive")
    assert cal["status"] == "applied"
    labels = [p["label"] for p in cal.get("matched_locks", [])]
    assert "69Ga" in labels                     # fallback kept the dominant anchor
