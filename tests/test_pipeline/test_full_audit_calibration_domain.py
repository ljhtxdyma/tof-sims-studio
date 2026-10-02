"""An invertible calibration may omit empty source bins, never observed counts."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.pipeline.manual_calibration import (
    apply_manual_calibration, calibration_preview, fit_from_calibration,
    inverse_calibrated_mass, source_mass_window,
)
from tof_sims_studio.pipeline.peak_annotation import (
    TotalSpectrumSummary, annotate_spectrum_summary, build_total_spectrum_summary,
)


def _summary_and_refs():
    axis = np.array([0., 1e-8, 1., 12., 27., 30.])
    metadata = DatasetMetadata("domain.raw", "test", "Negative", 1., (1, 1), (0., 30.), 1, False, {})
    summary = TotalSpectrumSummary(axis, np.array([0., 0., 1., 7., 11., 0.]), metadata, 19)
    refs = [{"observed_mass": m, "exact_mass": (np.sqrt(m) - .001)**2} for m in [12., 27.]]
    return summary, refs


def test_empty_invalid_bins_are_explicit_and_counts_are_preserved():
    summary, refs = _summary_and_refs()
    preview = calibration_preview(refs, mass_axis=summary.mass_axis, intensity=summary.intensity)
    assert preview["excluded_empty_bin_count"] == 2
    assert preview["excluded_counts"] == 0
    assert preview["source_mass_range"] == [0., 30.]
    assert preview["valid_source_mass_range"] == [1., 30.]
    assert "empty_bins_outside_calibration_domain" in preview["warnings"]
    applied = apply_manual_calibration(summary, refs, annotate_top_n=0)
    np.testing.assert_array_equal(applied.intensity, summary.intensity[2:])
    assert applied.intensity.sum() == summary.intensity.sum() == 19
    assert np.all(np.diff(applied.mass_axis) > 0)
    assert summary.mass_axis.size == 6
    with pytest.raises(ValueError, match="unique inverse"):
        inverse_calibrated_mass(0., fit_from_calibration(applied.calibration))


@pytest.mark.parametrize("counts", [1., .00001])
def test_invalid_domain_with_any_signal_is_rejected(counts):
    summary, refs = _summary_and_refs()
    intensity = summary.intensity.copy()
    intensity[0] = counts
    with pytest.raises(ValueError, match="signal"):
        calibration_preview(refs, mass_axis=summary.mass_axis, intensity=intensity)
    with pytest.raises(ValueError, match="signal"):
        apply_manual_calibration(replace(summary, intensity=intensity), refs)


@pytest.mark.parametrize("filename,excluded,total", [
    ("001_Neg_1_#1.raw", 5, 1457737),
    ("009_TOF_Pos_Sample_led-Sapphire.raw", 0, 1439463),
])
def test_real_auto_lock_replay_uses_valid_branch_without_losing_counts(filename, excluded, total):
    path = Path(__file__).resolve().parents[2] / "Examples" / filename
    if not path.exists():
        pytest.skip(f"real RAW unavailable: {path}")
    source = build_total_spectrum_summary(path, use_sqrt_grid=True)
    automatic = annotate_spectrum_summary(source, annotate_top_n=0)
    refs = automatic.calibration["matched_locks"]
    preview = calibration_preview(refs, mass_axis=source.mass_axis, intensity=source.intensity)
    applied = apply_manual_calibration(source, refs, annotate_top_n=0)
    assert preview["excluded_empty_bin_count"] == excluded
    assert applied.intensity.sum() == source.intensity.sum() == total
    np.testing.assert_array_equal(applied.mass_axis, automatic.mass_axis[excluded:])
    np.testing.assert_array_equal(applied.intensity, source.intensity[excluded:])
    assert np.all(np.diff(applied.mass_axis) > 0)
    fit = fit_from_calibration(applied.calibration)
    raw_lo, raw_hi = source_mass_window(11.99, 12.01, fit)
    direct = (fit.apply(source.mass_axis) >= 11.99) & (fit.apply(source.mass_axis) <= 12.01)
    inverse = (source.mass_axis >= raw_lo) & (source.mass_axis <= raw_hi)
    np.testing.assert_array_equal(direct, inverse)
