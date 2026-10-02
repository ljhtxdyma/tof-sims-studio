"""Manual fits, evidence, deterministic re-annotation and inverse event windows."""
import json
from dataclasses import replace

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.annotation.calibration import MassCalibrationFit
from tof_sims_studio.core.annotation.calibration_list import (
    load_calibration_list,
    save_calibration_list,
)
from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata
from tof_sims_studio.core.event_parser import parse_events_numpy
from tof_sims_studio.core.io.phi_raw_forensics import find_phi_frame_trailer_windows
from tof_sims_studio.pipeline.manual_calibration import (
    apply_manual_calibration,
    calibration_list_from_dict,
    calibration_list_to_dict,
    calibration_preview,
    fit_from_calibration,
    fit_manual_calibration,
    inverse_calibrated_mass,
    source_mass_window,
    source_window,
)
from tof_sims_studio.pipeline.peak_annotation import (
    TotalSpectrumSummary,
    annotate_spectrum_summary,
    build_total_spectrum_summary,
)


def _fit(slope=1.001, intercept=0.01):
    return MassCalibrationFit(slope, intercept, 0.0, 0, ())


def _refs(slope=1.001, intercept=0.01):
    return [{"label": label, "observed_mass": float(((np.sqrt(exact) - intercept) / slope) ** 2),
             "exact_mass": exact}
            for label, exact in [("C", 12.0), ("Al", formula_mass("Al")), ("Si", formula_mass("Si"))]]


def _summary():
    axis = np.linspace(10.0, 32.0, 22001)
    center = float(inverse_calibrated_mass(formula_mass("Al"), _fit()))
    counts = np.rint(1500.0 * np.exp(-0.5 * ((axis - center) / 0.006) ** 2))
    metadata = DatasetMetadata("original.raw", "test", "Positive", 1.0, (1, 1),
                               (10.0, 32.0), 1, False, {})
    return TotalSpectrumSummary(axis, counts, metadata, int(counts.sum()))


def test_preview_preserves_explicit_exact_masses_and_auditable_residuals():
    refs = _refs()
    preview = calibration_preview(refs, mass_axis=np.array([10.0, 32.0]), source="sample.raw")
    assert preview["sqrt_slope"] == pytest.approx(1.001)
    assert preview["sqrt_intercept"] == pytest.approx(0.01)
    assert preview["rms_residual_ppm"] < 1e-7
    assert preview["rms_before_ppm"] > 1000
    assert preview["correlation"] == pytest.approx(1.0)
    assert "spectrum_extends_beyond_reference_range" in preview["warnings"]
    for row in preview["matched_locks"]:
        assert row["before_residual_ppm"] == pytest.approx(
            (row["exact_mass"] - row["observed_mass"]) / row["exact_mass"] * 1e6)
        assert row["fit_residual_da"] == pytest.approx(row["exact_mass"] - row["calibrated_mass"])
    assert preview["provenance"]["input_mass_scale"] == "raw_header"
    json.dumps(preview, allow_nan=False)


@pytest.mark.parametrize("bad", [None, [], [{}], [None, {}]])
def test_rejects_missing_or_malformed_references(bad):
    with pytest.raises(ValueError):
        fit_manual_calibration(bad)


@pytest.mark.parametrize("field", ["observed_mass", "exact_mass"])
@pytest.mark.parametrize("bad", [0.0, -1.0, np.nan, np.inf, -np.inf, "garbage", None])
def test_rejects_nonphysical_reference_masses(field, bad):
    refs = _refs()
    refs[0][field] = bad
    with pytest.raises(ValueError, match="masses"):
        fit_manual_calibration(refs)


@pytest.mark.parametrize("field", ["observed_mass", "exact_mass"])
@pytest.mark.parametrize("relative_delta", [0, 1e-12])
def test_rejects_duplicate_or_indistinguishable_anchors(field, relative_delta):
    refs = _refs()
    refs[1][field] = refs[0][field] * (1 + relative_delta)
    with pytest.raises(ValueError, match="distinct"):
        fit_manual_calibration(refs)


def test_rejects_negative_slope_and_axis_clipping():
    with pytest.raises(ValueError, match="slope"):
        fit_manual_calibration([
            {"observed_mass": 10, "exact_mass": 20},
            {"observed_mass": 20, "exact_mass": 10},
        ])
    with pytest.raises(ValueError, match="invertible"):
        fit_manual_calibration(_refs(intercept=-0.01), mass_axis=np.array([0.0, 40.0]))


@pytest.mark.parametrize("axis", [[20.0, 40.0], [0.0], [2.0, 1.0], [1.0, 1.0], [1.0, np.nan]])
def test_rejects_invalid_axis_or_anchors_outside_source(axis):
    with pytest.raises(ValueError):
        fit_manual_calibration(_refs(), mass_axis=axis)


def test_two_points_and_large_residual_have_explicit_warnings():
    assert "two_point_fit_has_no_independent_residual_check" in calibration_preview(_refs()[:2])["warnings"]
    refs = _refs()
    refs[1]["exact_mass"] += 0.1
    assert "manual_calibration_rms_exceeds_auto_limit" in calibration_preview(refs)["warnings"]


def test_apply_recomputes_candidates_widths_and_preserves_original_counts():
    original = _summary()
    source_axis = original.mass_axis.copy()
    result = apply_manual_calibration(original, _refs(), annotate_top_n=1)
    assert result.calibration["status"] == "applied"
    assert result.peak_list is not None
    peak = max(result.peak_list.peaks, key=lambda p: p.intensity)
    assert peak.formula == "Al"
    assert abs(peak.mass - formula_mass("Al")) < 2e-5
    assert abs(peak.mass_error_ppm) < 1.0
    assert peak.fwhm_da > 0
    assert peak.integration_window()[0] < peak.mass < peak.integration_window()[1]
    assert not np.array_equal(result.mass_axis, original.mass_axis)
    np.testing.assert_array_equal(result.intensity, original.intensity)
    np.testing.assert_array_equal(original.mass_axis, source_axis)
    assert result.calibration["provenance"]["counts_resampled"] is False
    again = apply_manual_calibration(original, _refs(), annotate_top_n=0)
    np.testing.assert_array_equal(result.mass_axis, again.mass_axis)


def test_apply_honors_cancellation_without_mutating_summary():
    summary = _summary()
    axis = summary.mass_axis.copy()
    with pytest.raises(AnalysisCancelled):
        apply_manual_calibration(summary, _refs(), should_cancel=lambda: True)
    np.testing.assert_array_equal(summary.mass_axis, axis)


@pytest.mark.parametrize("bad", [np.array([1.0]), np.full(22001, np.nan), np.full(22001, -1.0)])
def test_apply_rejects_invalid_counts(bad):
    with pytest.raises(ValueError, match="intensity"):
        apply_manual_calibration(replace(_summary(), intensity=bad), _refs())


@pytest.mark.parametrize("slope,intercept", [(1.001, .01), (.997, -.02), (1.0, 0.0)])
def test_inverse_windows_preserve_event_membership_on_synthetic_mass_scale(slope, intercept):
    fit = _fit(slope, intercept)
    masses = np.linspace(2.0, 150.0, 30001)
    calibrated = fit.apply(masses)
    np.testing.assert_allclose(inverse_calibrated_mass(calibrated, fit), masses, atol=1e-12)
    for lo, hi in [(11.95, 12.05), (26.95, 27.05), (68.4, 69.6)]:
        raw_lo, raw_hi = source_mass_window(lo, hi, fit)
        np.testing.assert_array_equal((calibrated >= lo) & (calibrated <= hi),
                                      (masses >= raw_lo) & (masses <= raw_hi))
    assert source_window(27.0, tolerance=.05, fit=fit) == source_mass_window(26.95, 27.05, fit)


def test_inverse_does_not_fold_unreachable_negative_root_onto_positive_mass():
    fit = _fit(1.0, 1.0)
    with pytest.raises(ValueError, match="unique inverse"):
        inverse_calibrated_mass(.5, fit)
    with pytest.raises(ValueError, match="below"):
        source_mass_window(.1, .5, fit)
    assert source_mass_window(.5, 4.0, fit) == pytest.approx((0.0, 1.0))
    assert source_mass_window(-1.0, 1.0, _fit(1.0, -1.0)) == pytest.approx((0.0, 4.0))
    with pytest.raises(ValueError, match="unique inverse"):
        inverse_calibrated_mass(0.0, _fit(1.0, -1.0))


@pytest.mark.parametrize("raw_lo,raw_hi", [(2.0, 2.1), (12.0, 27.0), (69.0, 115.0), (1e-30, 1e-29)])
def test_inverse_window_keeps_exact_boundary_ions_and_matches_neighboring_floats(raw_lo, raw_hi):
    fit = _fit()
    lo, hi = float(fit.apply(raw_lo)), float(fit.apply(raw_hi))
    if lo == hi:
        # Probe the first few resolvable calibrated values above a wide
        # floating-point plateau near source zero.
        lo = float(fit.apply(0))
        hi = float(np.nextafter(lo, np.inf))
    source_lo, source_hi = source_mass_window(lo, hi, fit)
    probes = np.array([0.0, raw_lo, raw_hi, source_lo, source_hi,
                       np.nextafter(source_lo, -np.inf) if source_lo else 0.0,
                       np.nextafter(source_hi, np.inf)])
    predicted = fit.apply(probes)
    np.testing.assert_array_equal((probes >= source_lo) & (probes <= source_hi),
                                  (predicted >= lo) & (predicted <= hi))


@pytest.mark.parametrize("calibration", [
    {"status": "applied"},
    {"status": "applied", "sqrt_slope": -1, "sqrt_intercept": 0},
    {"status": "applied", "sqrt_slope": 1, "sqrt_intercept": np.inf},
])
def test_applied_invalid_fit_cannot_silently_become_identity(calibration):
    with pytest.raises(ValueError):
        fit_from_calibration(calibration)


def test_fit_reconstruction_accepts_automatic_and_manual_evidence():
    assert fit_from_calibration({"status": "not_applied"}) is None
    assert fit_from_calibration(None) is None
    preview = calibration_preview(_refs())
    assert fit_from_calibration(preview) is None
    preview["status"] = "applied"
    fit = fit_from_calibration(preview)
    assert fit.sqrt_slope == pytest.approx(1.001)
    assert fit.sqrt_intercept == pytest.approx(.01)


def test_list_interoperates_with_existing_qt_files_without_reusing_coefficients(tmp_path):
    refs = _refs()
    # Exact masses entered by the analyst remain authoritative, even when a
    # label is descriptive text rather than a parseable chemical formula.
    refs[0]["label"] = "carbon reference"
    refs[0]["exact_mass"] = 12.000001
    payload = calibration_list_to_dict(refs, source="original.raw", fit=fit_manual_calibration(refs))
    path = tmp_path / "web.json"
    path.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
    qt = load_calibration_list(path)
    assert qt.entries[0].exact_mass == 12.000001
    assert qt.entries[0].formula == "carbon reference"
    assert calibration_list_from_dict(payload) == refs
    qt_path = tmp_path / "qt.json"
    save_calibration_list(qt_path, [(26.98, "Al"), (28.0, "Si")], sqrt_slope=2.0)
    imported = calibration_list_from_dict(json.loads(qt_path.read_text(encoding="utf-8")))
    assert fit_manual_calibration(imported).sqrt_slope != 2.0


@pytest.mark.parametrize("key,value", [("schema_version", 2), ("sqrt_slope", np.nan),
                                      ("sqrt_intercept", "bad"), ("references", [])])
def test_list_rejects_invalid_schema_or_nonfinite_evidence(key, value):
    payload = calibration_list_to_dict(_refs())
    payload[key] = value
    with pytest.raises(ValueError):
        calibration_list_from_dict(payload)


@pytest.mark.slow
def test_real_009_manual_fit_replays_auto_coefficients_and_inverse_event_counts(sample_raw_small):
    summary = build_total_spectrum_summary(sample_raw_small, use_sqrt_grid=True)
    automatic = annotate_spectrum_summary(summary, annotate_top_n=0)
    refs = automatic.calibration["matched_locks"]
    result = apply_manual_calibration(summary, refs, annotate_top_n=0)
    assert result.calibration["rms_residual_ppm"] == pytest.approx(11.566004228, abs=1e-5)
    np.testing.assert_array_equal(result.mass_axis, automatic.mass_axis)
    np.testing.assert_array_equal(result.intensity, summary.intensity)
    with sample_raw_small.open("rb") as stream:
        stream.seek(HEADER_SIZE)
        ticks, _x, _y = parse_events_numpy(
            stream.read(),
            excluded_record_windows=find_phi_frame_trailer_windows(sample_raw_small),
        )
    masses = summary.metadata.calibration.time_to_mass(ticks)
    fit = fit_from_calibration(result.calibration)
    calibrated = fit.apply(masses)
    # Independent membership comparison on decoded RAW events, without the
    # high-resolution spectrum's binning or any assertion about vendor windows.
    for lo, hi in [(26.96, 27.01), (68.90, 68.96), (114.85, 114.95), (139.80, 139.90)]:
        raw_lo, raw_hi = source_mass_window(lo, hi, fit)
        expected = (calibrated >= lo) & (calibrated <= hi)
        actual = (masses >= raw_lo) & (masses <= raw_hi)
        assert int(expected.sum()) > 0
        np.testing.assert_array_equal(actual, expected)
