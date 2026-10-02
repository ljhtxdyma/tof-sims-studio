"""Interactive RAW volumes share exact calibrated windows with report volumes."""
import json
import struct

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.depth_profile import build_depth_ion_volume
from tof_sims_studio.pipeline.report_volume import (
    build_calibrated_ion_volume,
    build_report_ion_volume,
    compose_mass_calibration,
)


APPLIED_FIT = {"status": "applied", "source": "manual", "model": "linear_sqrt_mass",
               "sqrt_slope": 2.0, "sqrt_intercept": 0.0}


def _write_neighboring_ions(path, n_cycles=1):
    """Write source ions 51 and 50 inside one legacy four-Dalton bin."""
    header = "\n".join([
        "AcquisitionType: Phased Profile", f"NoFrames: {n_cycles}",
        f"NoSputCycles: {n_cycles}", "FramesPerCycle: 1",
        "Acquire Type=Phased Profile", "Polarity=Positive", f"Cycles={n_cycles}",
        "Raster Resolution=4", "SystemEx=nanoTOF3+", "Start Mass (amu)=0.0",
        "End Mass (amu)=2000.0", "MassCalSlopeInUSecPerSqrtAMU=1.0",
        "MassCalInterceptInUSec=0.0", "Ion Species=Bi",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    ticks = [int(calibration.mass_to_time_ticks(mass)) for mass in [51.0, 50.0]]
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for _ in range(n_cycles):
        for x, tick in enumerate(ticks):
            records.extend(struct.pack("<II", (0x20 << 26) | tick, x))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path, np.asarray(calibration.time_to_mass(np.array(ticks)))


@pytest.fixture
def neighboring_ions(tmp_path):
    return _write_neighboring_ions(tmp_path / "interactive.raw")


def _assert_evidence(volume, evidence):
    assert evidence["integration"]["method"] == "inclusive_raw_event_mass_bounds"
    assert evidence["integration"]["source_window"] == list(volume.mass_bounds)
    assert evidence["cycle_indices"] == volume.cycle_indices.tolist()
    assert evidence["tic_by_cycle"] == volume.tic_by_cycle.tolist()
    assert evidence["segmentation"] == volume.segmentation
    assert evidence["warnings"] == volume.warnings
    json.dumps(evidence, allow_nan=False)


def test_interactive_default_tolerance_excludes_neighbor_in_legacy_500_bin(neighboring_ions):
    path, _ = neighboring_ions
    legacy = build_depth_ion_volume(path, 51.0, 0.25, n_mass_bins=500)
    assert legacy.tic_by_cycle.tolist() == [2]

    volume, evidence = build_calibrated_ion_volume(path, mass=51.0)

    assert volume.tic_by_cycle.tolist() == [1]
    assert volume.volume[0, 0, 0] == 1
    assert volume.volume[0, 0, 1] == 0
    assert int(volume.volume.sum()) == 1
    assert evidence["integration"]["display_window"] == [50.75, 51.25]
    assert evidence["integration"]["source_window"] == [50.75, 51.25]
    assert evidence["integration"]["window_source"] == "fallback_tolerance"
    assert evidence["integration"]["calibration"]["status"] == "not_applied"
    _assert_evidence(volume, evidence)


def test_interactive_tolerance_is_applied_on_display_axis_before_inverse(neighboring_ions):
    path, _ = neighboring_ions
    naive = build_depth_ion_volume(path, 204.0, mass_bounds=(203.0, 205.0))
    assert not naive.volume.any()

    volume, evidence = build_calibrated_ion_volume(
        path, mass=204.0, tolerance=1.0, calibration=APPLIED_FIT,
    )

    assert volume.tic_by_cycle.tolist() == [1]
    assert volume.volume[0, 0, 0] == 1
    assert volume.volume[0, 0, 1] == 0
    assert evidence["integration"]["display_window"] == [203.0, 205.0]
    np.testing.assert_allclose(evidence["integration"]["source_window"], [50.75, 51.25],
                               rtol=1e-14, atol=0)
    assert evidence["integration"]["calibration"] == APPLIED_FIT
    _assert_evidence(volume, evidence)


@pytest.mark.parametrize("calibration", [None, APPLIED_FIT], ids=["header", "applied"])
def test_interactive_explicit_bounds_override_center_and_include_exact_endpoints(
    neighboring_ions, calibration,
):
    path, source_masses = neighboring_ions
    bounds = np.sort(source_masses)
    if calibration:
        bounds = (2.0 * np.sqrt(bounds)) ** 2
    lo, hi = map(float, bounds)

    volume, evidence = build_calibrated_ion_volume(
        path, mass=999.0, tolerance=1e-6, lo=lo, hi=hi, calibration=calibration,
    )

    assert volume.tic_by_cycle.tolist() == [2]
    np.testing.assert_array_equal(volume.volume[0, 0, :2], [1, 1])
    assert evidence["integration"]["display_window"] == [lo, hi]
    assert evidence["integration"]["window_source"] == "explicit_peak_window"
    if calibration is None:
        assert volume.mass_bounds == (lo, hi)
    _assert_evidence(volume, evidence)


@pytest.mark.parametrize("tolerance", [0.0, -0.25, np.nan, np.inf])
def test_interactive_invalid_fallback_tolerance_rejected_before_read(tmp_path, tolerance):
    with pytest.raises(ValueError):
        build_calibrated_ion_volume(tmp_path / "absent.raw", mass=51.0, tolerance=tolerance)


@pytest.mark.parametrize("lo,hi", [
    (None, 51.25), (50.75, None), (np.nan, 51.25), (50.75, np.inf),
    (51.25, 51.25), (51.25, 50.75),
])
def test_interactive_invalid_endpoints_rejected_before_read(tmp_path, lo, hi):
    with pytest.raises(ValueError):
        build_calibrated_ion_volume(tmp_path / "absent.raw", mass=51.0, lo=lo, hi=hi)


@pytest.mark.parametrize("calibration", [
    {"status": "applied", "sqrt_slope": 0.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": -1.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": np.nan, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": np.inf},
    {"status": "applied", "sqrt_slope": 1.0},
])
def test_interactive_invalid_applied_fit_rejected_before_read(tmp_path, calibration):
    with pytest.raises(ValueError):
        build_calibrated_ion_volume(tmp_path / "absent.raw", mass=51.0, calibration=calibration)


def test_interactive_default_sampling_keeps_120_cycles_and_report_keeps_80(tmp_path):
    path, _ = _write_neighboring_ions(tmp_path / "sampled.raw", n_cycles=121)
    interactive, interactive_evidence = build_calibrated_ion_volume(path, mass=51.0)
    report, report_evidence = build_report_ion_volume(path, {"mass": 51.0})

    for result, evidence, count in [(interactive, interactive_evidence, 120),
                                     (report, report_evidence, 80)]:
        assert result.volume.shape == (count, 4, 4)
        assert result.cycle_indices[[0, -1]].tolist() == [0, 120]
        assert np.all(np.diff(result.cycle_indices) > 0)
        np.testing.assert_array_equal(result.tic_by_cycle, np.ones(count, dtype=np.uint64))
        np.testing.assert_array_equal(result.volume.sum(axis=(1, 2)), result.tic_by_cycle)
        _assert_evidence(result, evidence)


def test_interactive_cancellation_before_read_propagates(tmp_path):
    with pytest.raises(AnalysisCancelled):
        build_calibrated_ion_volume(tmp_path / "absent.raw", mass=51.0,
                                    should_cancel=lambda: True)


def test_composed_calibration_matches_ordered_two_step_mass_transform():
    current = {"status": "applied", "sqrt_slope": 1.2, "sqrt_intercept": 0.1}
    applied = {"status": "applied", "sqrt_slope": 0.8, "sqrt_intercept": 0.3}
    combined = compose_mass_calibration(current, applied)

    assert combined["status"] == "applied"
    assert combined["sqrt_slope"] == pytest.approx(0.96)
    assert combined["sqrt_intercept"] == pytest.approx(0.38)
    roots = np.sqrt([1.0, 4.0, 51.0, 1000.0])
    first_display = (1.2 * roots + 0.1) ** 2
    second_display = (0.8 * np.sqrt(first_display) + 0.3) ** 2
    actual = (combined["sqrt_slope"] * roots + combined["sqrt_intercept"]) ** 2
    np.testing.assert_allclose(actual, second_display, rtol=1e-14, atol=0)
    assert combined["provenance"]["order"] == "applied_after_current"
    assert combined["provenance"]["counts_resampled"] is False
    json.dumps(combined, allow_nan=False)


@pytest.mark.parametrize("current", [None, {"status": "not_applied"}])
@pytest.mark.parametrize("applied", [None, {"status": "not_applied"}])
def test_composed_identity_calibrations_remain_not_applied(current, applied):
    assert compose_mass_calibration(current, applied)["status"] == "not_applied"


@pytest.mark.parametrize("identity", [None, {"status": "not_applied"}])
@pytest.mark.parametrize("identity_first", [False, True])
def test_composed_single_applied_fit_is_preserved(identity, identity_first):
    fit = {"status": "applied", "sqrt_slope": 1.1, "sqrt_intercept": 0.2}
    combined = compose_mass_calibration(identity, fit) if identity_first else (
        compose_mass_calibration(fit, identity)
    )
    assert combined["status"] == "applied"
    assert combined["sqrt_slope"] == fit["sqrt_slope"]
    assert combined["sqrt_intercept"] == fit["sqrt_intercept"]


@pytest.mark.parametrize("invalid", [
    {"status": "preview", "sqrt_slope": 1.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": -1.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": np.nan, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": np.inf},
    {"status": "applied", "sqrt_slope": 1.0},
])
@pytest.mark.parametrize("invalid_first", [False, True])
def test_composed_calibration_rejects_invalid_fit_in_either_position(invalid, invalid_first):
    with pytest.raises(ValueError):
        if invalid_first:
            compose_mass_calibration(invalid, APPLIED_FIT)
        else:
            compose_mass_calibration(APPLIED_FIT, invalid)


def test_composed_calibration_rejects_nonfinite_composition():
    huge = {"status": "applied", "sqrt_slope": 1e308, "sqrt_intercept": 0.0}
    with pytest.raises(ValueError):
        compose_mass_calibration(huge, huge)


def test_composed_calibration_provenance_owns_independent_nested_evidence():
    current = dict(APPLIED_FIT, matched_locks=[{"label": "current anchor"}])
    applied = dict(APPLIED_FIT, matched_locks=[{"label": "new anchor"}])
    combined = compose_mass_calibration(current, applied)
    provenance = combined["provenance"]
    assert provenance["input_calibration"] == current
    assert provenance["applied_calibration"] == applied

    current["matched_locks"][0]["label"] = "later edit"
    assert provenance["input_calibration"]["matched_locks"][0]["label"] == "current anchor"
    provenance["applied_calibration"]["matched_locks"][0]["label"] = "evidence edit"
    assert applied["matched_locks"][0]["label"] == "new anchor"


def test_composed_fit_keeps_volume_window_on_original_raw_axis(neighboring_ions):
    path, _ = neighboring_ions
    second = {"status": "applied", "sqrt_slope": 3.0, "sqrt_intercept": 0.0}
    combined = compose_mass_calibration(APPLIED_FIT, second)

    volume, evidence = build_calibrated_ion_volume(
        path, mass=1836.0, tolerance=9.0, calibration=combined,
    )

    assert volume.tic_by_cycle.tolist() == [1]
    assert volume.volume[0, 0, 0] == 1
    assert volume.volume[0, 0, 1] == 0
    np.testing.assert_allclose(evidence["integration"]["source_window"], [50.75, 51.25],
                               rtol=1e-14, atol=0)
    _assert_evidence(volume, evidence)
