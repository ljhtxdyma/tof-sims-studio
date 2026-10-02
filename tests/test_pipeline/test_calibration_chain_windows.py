"""Sequential floating-point calibration preserves inclusive RAW-event windows."""
from copy import deepcopy
import json
import struct

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.annotation.calibration import MassCalibrationFit
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.depth_profile import (
    summarize_calibrated_depth_windows,
    summarize_depth_windows,
)
from tof_sims_studio.pipeline.manual_calibration import fit_from_calibration, source_window
from tof_sims_studio.pipeline.report_volume import (
    build_calibrated_ion_volume,
    compose_mass_calibration,
)


FIRST = {"status": "applied", "sqrt_slope": 1.0067517343342334,
         "sqrt_intercept": 0.004387433201753336}
SECOND = {"status": "applied", "sqrt_slope": 1.006514313630585,
          "sqrt_intercept": 0.011692390442613696}
THIRD = {"status": "applied", "sqrt_slope": 0.992854808274694,
         "sqrt_intercept": -0.01899901601403394}
IDENTITY = {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": 0.0}


def _step(metadata):
    return {key: metadata[key] for key in ("sqrt_slope", "sqrt_intercept")}


def _apply_sequential(masses, transforms):
    result = masses
    for transform in transforms:
        fit = MassCalibrationFit(**_step(transform), rms_residual_ppm=0.0,
                                 n_points=0, residuals_da=())
        result = fit.apply(result)
    return result


def _legacy_compose(current, applied):
    return {
        "status": "applied", "model": "linear_sqrt_mass",
        "sqrt_slope": applied["sqrt_slope"] * current["sqrt_slope"],
        "sqrt_intercept": applied["sqrt_slope"] * current["sqrt_intercept"]
                          + applied["sqrt_intercept"],
        "provenance": {"operation": "compose_mass_calibration",
                       "order": "applied_after_current", "counts_resampled": False,
                       "input_calibration": deepcopy(current),
                       "applied_calibration": deepcopy(applied)},
    }


@pytest.fixture
def endpoint_raw(tmp_path):
    header = "\n".join([
        "AcquisitionType: Phased Profile", "NoFrames: 2", "NoSputCycles: 2",
        "FramesPerCycle: 1", "Acquire Type=Phased Profile", "Polarity=Positive",
        "Cycles=2", "Raster Resolution=4", "SystemEx=nanoTOF3+",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Ion Species=Bi",
    ]).encode("ascii")
    raw_fit = MassCalibration.from_phi(1.0, 0.0, 1.0)
    ticks = [int(raw_fit.mass_to_time_ticks(mass)) for mass in (51.0, 54.0)]
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for counts in ((2, 3), (4, 6)):
        for pixel, (tick, count) in enumerate(zip(ticks, counts)):
            records.extend(struct.pack("<II", (0x20 << 26) | tick, pixel) * count)
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path = tmp_path / "endpoints.raw"
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path, np.asarray(raw_fit.time_to_mass(np.array(ticks)))


@pytest.mark.parametrize("edge_change,expected", [
    ("none", [5, 10]), ("lower_inward", [3, 6]),
    ("upper_inward", [2, 4]), ("both_inward", [0, 0]),
])
def test_chained_endpoint_events_match_display_comparison_for_curve_and_volume(
    endpoint_raw, edge_change, expected,
):
    path, source_masses = endpoint_raw
    display = _apply_sequential(source_masses, [FIRST, SECOND])
    lo, hi = map(float, display)
    if edge_change in {"lower_inward", "both_inward"}:
        lo = float(np.nextafter(lo, np.inf))
    if edge_change in {"upper_inward", "both_inward"}:
        hi = float(np.nextafter(hi, -np.inf))
    keep = (display >= lo) & (display <= hi)
    np.testing.assert_array_equal(np.array([[2, 3], [4, 6]]) @ keep, expected)
    calibration = compose_mass_calibration(FIRST, SECOND)

    curves, curve_evidence = summarize_calibrated_depth_windows(
        path, [("selected", lo, hi)], calibration=calibration,
    )
    volume, volume_evidence = build_calibrated_ion_volume(
        path, mass=(lo + hi) / 2, lo=lo, hi=hi, calibration=calibration,
    )

    np.testing.assert_array_equal(curves.counts_by_cycle["selected"], expected)
    np.testing.assert_array_equal(volume.tic_by_cycle, expected)
    np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), expected)
    assert curve_evidence["integration"]["display_windows"]["selected"] == [lo, hi]
    assert volume_evidence["integration"]["display_window"] == [lo, hi]
    assert curve_evidence["integration"]["source_windows"]["selected"] == list(volume.mass_bounds)
    json.dumps(curve_evidence, allow_nan=False)
    json.dumps(volume_evidence, allow_nan=False)


def test_chain_apply_is_bitwise_equal_to_three_actual_fit_applications():
    masses = np.r_[0.0, 0.1, 2.0, 50.99999387918399, 53.999996643961,
                   np.geomspace(1e-12, 2000.0, 80)]
    calibration = compose_mass_calibration(compose_mass_calibration(FIRST, SECOND), THIRD)
    fit = fit_from_calibration(calibration)
    assert isinstance(fit, MassCalibrationFit)
    np.testing.assert_array_equal(fit.apply(masses), _apply_sequential(masses, [FIRST, SECOND, THIRD]))
    assert fit.apply(float(masses[3])) == _apply_sequential(float(masses[3]), [FIRST, SECOND, THIRD])


def test_nested_composition_flattens_in_application_order_independent_of_grouping():
    left = compose_mass_calibration(compose_mass_calibration(FIRST, SECOND), THIRD)
    right = compose_mass_calibration(FIRST, compose_mass_calibration(SECOND, THIRD))
    expected_chain = [_step(FIRST), _step(SECOND), _step(THIRD)]
    assert left["ordered_transforms"] == right["ordered_transforms"] == expected_chain
    assert left["sqrt_slope"] == right["sqrt_slope"]
    assert left["sqrt_intercept"] == right["sqrt_intercept"]
    masses = np.array([0.1, 2.0, 51.0, 54.0, 1000.0])
    np.testing.assert_array_equal(fit_from_calibration(left).apply(masses),
                                  fit_from_calibration(right).apply(masses))


@pytest.mark.parametrize("identity", [None, {"status": "not_applied"}])
def test_not_applied_adds_no_transform_but_applied_identity_keeps_rounding(identity):
    assert fit_from_calibration(compose_mass_calibration(identity, identity)) is None
    combined = compose_mass_calibration(identity, IDENTITY)
    assert combined["ordered_transforms"] == [_step(IDENTITY)]
    result = fit_from_calibration(combined).apply(2.0)
    assert result == _apply_sequential(2.0, [IDENTITY])
    assert result != 2.0  # sqrt then square is an observable float64 operation.
    with_identity_after = compose_mass_calibration(FIRST, IDENTITY)
    assert len(with_identity_after["ordered_transforms"]) == 2
    np.testing.assert_array_equal(fit_from_calibration(with_identity_after).apply([2.0, 51.0]),
                                  _apply_sequential([2.0, 51.0], [FIRST, IDENTITY]))


def test_single_fit_and_none_reconstruction_remain_compatible():
    assert fit_from_calibration(None) is None
    assert fit_from_calibration({"status": "not_applied"}) is None
    masses = np.array([0.0, 0.1, 2.0, 51.0, 2000.0])
    np.testing.assert_array_equal(fit_from_calibration(FIRST).apply(masses),
                                  _apply_sequential(masses, [FIRST]))


def test_legacy_nested_composition_provenance_reconstructs_ordered_applications():
    legacy = _legacy_compose(_legacy_compose(FIRST, SECOND), THIRD)
    assert "ordered_transforms" not in legacy
    masses = np.array([0.0, 2.0, 50.99999387918399, 53.999996643961])
    np.testing.assert_array_equal(fit_from_calibration(legacy).apply(masses),
                                  _apply_sequential(masses, [FIRST, SECOND, THIRD]))


@pytest.mark.parametrize("chain", [
    [], None, {}, "invalid", [None], [1.0], [{"sqrt_slope": 1.0}],
    [{"sqrt_slope": np.nan, "sqrt_intercept": 0.0}],
    [{"sqrt_slope": -1.0, "sqrt_intercept": 0.0}],
    [{"sqrt_slope": 0.0, "sqrt_intercept": 0.0}],
    [{"sqrt_slope": 1.0, "sqrt_intercept": np.inf}],
    [_step(IDENTITY)] * 257,
])
def test_invalid_ordered_transform_chain_is_rejected(chain):
    with pytest.raises(ValueError):
        fit_from_calibration(dict(IDENTITY, ordered_transforms=chain))


@pytest.mark.parametrize("field", ["sqrt_slope", "sqrt_intercept"])
def test_chain_summary_coefficients_cannot_be_tampered_even_by_one_ulp(field):
    calibration = compose_mass_calibration(FIRST, SECOND)
    calibration[field] = float(np.nextafter(calibration[field], np.inf))
    with pytest.raises(ValueError):
        fit_from_calibration(calibration)


@pytest.mark.parametrize("order", [None, "current_after_applied", ""])
def test_legacy_composition_with_unknown_execution_order_is_rejected(order):
    calibration = _legacy_compose(FIRST, SECOND)
    if order is None:
        calibration["provenance"].pop("order")
    else:
        calibration["provenance"]["order"] = order
    with pytest.raises(ValueError):
        fit_from_calibration(calibration)


def test_invalid_chain_is_rejected_before_either_pipeline_reads_raw(tmp_path):
    calibration = dict(IDENTITY, ordered_transforms=[])
    absent = tmp_path / "absent.raw"
    with pytest.raises(ValueError):
        summarize_calibrated_depth_windows(absent, [("selected", 1.0, 2.0)],
                                            calibration=calibration)
    with pytest.raises(ValueError):
        build_calibrated_ion_volume(absent, mass=1.5, lo=1.0, hi=2.0,
                                    calibration=calibration)


def test_clipped_intermediate_transform_retains_the_entire_minimum_plateau():
    first = {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": -1.0}
    second = {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": 2.0}
    fit = fit_from_calibration(compose_mass_calibration(first, second))
    source = np.array([0.0, 0.01, 0.25, 0.5, 1.0, 1.1, 4.0])
    display = _apply_sequential(source, [first, second])
    np.testing.assert_array_equal(fit.apply(source), display)
    lo, hi = source_window(lo=-1.0, hi=4.0, fit=fit)
    assert lo == 0.0
    assert hi >= 1.0
    np.testing.assert_array_equal((source >= lo) & (source <= hi), display <= 4.0)
    assert fit.apply(hi) == 4.0
    assert fit.apply(float(np.nextafter(hi, np.inf))) > 4.0
    with pytest.raises(ValueError):
        source_window(lo=0.0, hi=3.9, fit=fit)


def test_positive_final_plateau_boundary_counts_actual_raw_events(endpoint_raw):
    path, source_masses = endpoint_raw
    first = {"status": "applied", "sqrt_slope": 1.0,
             "sqrt_intercept": -float(np.sqrt(52.0))}
    second = {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": 2.0}
    calibration = compose_mass_calibration(first, second)
    display = _apply_sequential(source_masses, [first, second])
    assert display[0] == 4.0 < display[1]
    curves, evidence = summarize_calibrated_depth_windows(
        path, [("plateau", -1.0, 4.0)], calibration=calibration,
    )
    volume, _ = build_calibrated_ion_volume(
        path, mass=1.5, lo=-1.0, hi=4.0, calibration=calibration,
    )
    np.testing.assert_array_equal(curves.counts_by_cycle["plateau"], [2, 4])
    np.testing.assert_array_equal(volume.tic_by_cycle, [2, 4])
    np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), [2, 4])
    assert evidence["integration"]["source_windows"]["plateau"] == list(volume.mass_bounds)
    assert volume.mass_bounds[0] == 0.0


def test_source_search_is_bounded_when_valid_positive_coefficients_overflow_at_high_mass(monkeypatch):
    large = {"status": "applied", "sqrt_slope": 1e154, "sqrt_intercept": 0.0}
    direct = fit_from_calibration(compose_mass_calibration(IDENTITY, large))
    clipped = fit_from_calibration(compose_mass_calibration(
        {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": -1.0},
        dict(large, sqrt_intercept=2.0),
    ))
    original_apply = type(direct).apply
    calls = 0

    def counted_apply(self, mass):
        nonlocal calls
        calls += 1
        return original_apply(self, mass)

    monkeypatch.setattr(type(direct), "apply", counted_apply)
    # The clipped case has an ambiguous point inverse, exercising the full
    # monotone float64 binary fallback, not only the short nextafter search.
    for fit, display_lo, display_hi in [(direct, 1.0, 100.0), (clipped, -1.0, 4.0)]:
        with np.errstate(over="ignore", invalid="raise"):
            assert np.isposinf(fit.apply(np.finfo(np.float64).max))
        calls = 0
        lo, hi = source_window(lo=display_lo, hi=display_hi, fit=fit)
        assert calls < 200
        assert np.isfinite([lo, hi]).all() and 0.0 <= lo < hi
        assert display_lo <= fit.apply(lo) <= display_hi
        assert fit.apply(hi) <= display_hi
        assert fit.apply(float(np.nextafter(hi, np.inf))) > display_hi
        if lo > 0.0:
            assert fit.apply(float(np.nextafter(lo, -np.inf))) < display_lo


def test_chain_source_bounds_match_forward_comparison_at_adjacent_floats():
    fit = fit_from_calibration(compose_mass_calibration(FIRST, SECOND))
    display = _apply_sequential(np.array([50.99999387918399, 53.999996643961]), [FIRST, SECOND])
    lo, hi = source_window(lo=float(display[0]), hi=float(display[1]), fit=fit)
    sources = [lo, hi, (lo + hi) / 2]
    for bound in (lo, hi):
        below = above = bound
        for _ in range(8):
            below = float(np.nextafter(below, -np.inf))
            above = float(np.nextafter(above, np.inf))
            sources.extend([below, above])
    sources = np.asarray(sources)
    direct = (fit.apply(sources) >= display[0]) & (fit.apply(sources) <= display[1])
    inverse = (sources >= lo) & (sources <= hi)
    np.testing.assert_array_equal(inverse, direct)
    assert not inverse[np.argmin(sources)]
    assert not inverse[np.argmax(sources)]


@pytest.mark.slow
def test_real_008_controlled_chain_matches_original_al_window_in_both_pipelines(
    sample_raw_large, record_property,
):
    calibration = compose_mass_calibration(FIRST, SECOND)
    lo, hi = map(float, _apply_sequential(np.array([26.5, 27.5]), [FIRST, SECOND]))
    original = summarize_depth_windows(sample_raw_large, [("Al", 26.5, 27.5)])
    curves, evidence = summarize_calibrated_depth_windows(
        sample_raw_large, [("Al", lo, hi)], calibration=calibration,
    )
    volume, volume_evidence = build_calibrated_ion_volume(
        sample_raw_large, mass=(lo + hi) / 2, lo=lo, hi=hi,
        calibration=calibration, max_cycles=7,
    )
    assert len(curves.counts_by_cycle["Al"]) == 410
    assert int(original.counts_by_cycle["Al"].sum()) == 1226712
    np.testing.assert_array_equal(curves.counts_by_cycle["Al"], original.counts_by_cycle["Al"])
    np.testing.assert_array_equal(curves.tic_by_cycle, original.tic_by_cycle)
    expected = original.counts_by_cycle["Al"][volume.cycle_indices]
    assert int(expected.sum()) > 0
    np.testing.assert_array_equal(volume.tic_by_cycle, expected)
    np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), expected)
    assert evidence["integration"]["source_windows"]["Al"] == list(volume.mass_bounds)
    assert volume_evidence["integration"]["calibration"]["ordered_transforms"] == [
        _step(FIRST), _step(SECOND),
    ]
    record_property("raw_file", sample_raw_large.name)
    record_property("validated_curve_cycles", 410)
    record_property("validated_volume_cycles", len(volume.cycle_indices))
    record_property("original_al_counts", int(original.counts_by_cycle["Al"].sum()))
    record_property("calibration_scope", "controlled sequential transforms, not physical validation")
