"""Report volumes integrate selected displayed windows on the RAW event axis."""
import json
import struct

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.depth_profile import (
    build_depth_ion_volume,
    summarize_depth_windows,
)
from tof_sims_studio.pipeline.report_volume import build_report_ion_volume


def _write_depth(path, cycles):
    """Keep 51 and 54 in the same five-Dalton, 400-bin legacy window."""
    header = "\n".join([
        "AcquisitionType: Phased Profile", f"NoFrames: {len(cycles)}",
        f"NoSputCycles: {len(cycles)}", "FramesPerCycle: 1",
        "Acquire Type=Phased Profile", "Polarity=Positive", f"Cycles={len(cycles)}",
        "Raster Resolution=4", "SystemEx=nanoTOF3+", "Start Mass (amu)=0.0",
        "End Mass (amu)=2000.0", "MassCalSlopeInUSecPerSqrtAMU=1.0",
        "MassCalInterceptInUSec=0.0", "Ion Species=Bi",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for events in cycles:
        for mass, x, y in events:
            tick = int(calibration.mass_to_time_ticks(mass))
            records.extend(struct.pack("<II", (0x20 << 26) | tick, (y << 11) | x))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


@pytest.fixture
def neighboring_ions(tmp_path):
    return _write_depth(tmp_path / "neighboring.raw", [[(51.0, 0, 0), (54.0, 1, 0)]])


def _assert_evidence_matches_volume(volume, evidence):
    assert evidence["integration"]["method"] == "inclusive_raw_event_mass_bounds"
    assert evidence["integration"]["source_window"] == list(volume.mass_bounds)
    assert evidence["cycle_indices"] == volume.cycle_indices.tolist()
    assert evidence["tic_by_cycle"] == volume.tic_by_cycle.tolist()
    assert evidence["segmentation"] == volume.segmentation
    assert evidence["warnings"] == volume.warnings
    assert isinstance(evidence["integration"]["calibration"], dict)
    json.dumps(evidence, allow_nan=False)


def test_report_fallback_window_excludes_neighbor_in_same_400_bin(neighboring_ions):
    legacy = build_depth_ion_volume(neighboring_ions, 51.0, 0.25, n_mass_bins=400)
    assert legacy.tic_by_cycle.tolist() == [2]

    volume, evidence = build_report_ion_volume(neighboring_ions, {"mass": 51.0})

    expected = np.zeros((1, 4, 4), dtype=np.uint32)
    expected[0, 0, 0] = 1
    np.testing.assert_array_equal(volume.volume, expected)
    assert volume.tic_by_cycle.tolist() == [1]
    assert evidence["integration"]["display_window"] == [50.75, 51.25]
    assert evidence["integration"]["window_source"] == "fallback_tolerance"
    assert volume.mass_bounds == (50.75, 51.25)
    _assert_evidence_matches_volume(volume, evidence)


def test_report_explicit_peak_window_overrides_mass_tolerance(neighboring_ions):
    peak = {"mass": 54.0, "lo_mass": 50.75, "hi_mass": 51.25}
    volume, evidence = build_report_ion_volume(neighboring_ions, peak)

    assert int(volume.volume.sum()) == 1
    assert volume.volume[0, 0, 0] == 1
    assert volume.volume[0, 0, 1] == 0
    assert evidence["integration"]["display_window"] == [50.75, 51.25]
    assert evidence["integration"]["window_source"] == "explicit_peak_window"
    _assert_evidence_matches_volume(volume, evidence)


@pytest.mark.parametrize("explicit", [False, True], ids=["fallback", "explicit"])
def test_report_calibrated_window_is_inverted_before_raw_integration(neighboring_ions, explicit):
    # This applied fit maps the event at source 51 to displayed 204. Integrating
    # 204 directly against header masses would return no events.
    calibration = {"status": "applied", "source": "manual", "model": "linear_sqrt_mass",
                   "sqrt_slope": 2.0, "sqrt_intercept": 0.0}
    peak = {"mass": 204.0}
    if explicit:
        peak.update({"lo_mass": 203.0, "hi_mass": 205.0})
    display_window = [203.0, 205.0] if explicit else [203.75, 204.25]
    naive = build_depth_ion_volume(neighboring_ions, 204.0, mass_bounds=display_window)
    assert not naive.volume.any()

    volume, evidence = build_report_ion_volume(neighboring_ions, peak, calibration=calibration)

    assert volume.volume[0, 0, 0] == 1
    assert volume.volume[0, 0, 1] == 0
    assert int(volume.volume.sum()) == 1
    integration = evidence["integration"]
    assert integration["display_window"] == display_window
    np.testing.assert_allclose(integration["source_window"], np.array(display_window) / 4,
                               rtol=1e-14, atol=0)
    assert integration["calibration"]["status"] == "applied"
    assert integration["calibration"]["sqrt_slope"] == 2.0
    assert integration["calibration"]["sqrt_intercept"] == 0.0
    _assert_evidence_matches_volume(volume, evidence)


@pytest.mark.parametrize("peak", [
    {"mass": 51.0, "lo_mass": 50.75},
    {"mass": 51.0, "hi_mass": 51.25},
    {"mass": 51.0, "lo_mass": None, "hi_mass": 51.25},
    {"mass": 51.0, "lo_mass": np.nan, "hi_mass": 51.25},
    {"mass": 51.0, "lo_mass": 50.75, "hi_mass": np.inf},
    {"mass": 51.0, "lo_mass": 51.25, "hi_mass": 51.25},
    {"mass": 51.0, "lo_mass": 51.25, "hi_mass": 50.75},
    {"mass": np.nan},
    {"mass": np.inf},
])
def test_report_invalid_window_rejected_before_raw_read(tmp_path, peak):
    with pytest.raises(ValueError):
        build_report_ion_volume(tmp_path / "does-not-exist.raw", peak)


@pytest.mark.parametrize("marker", ["calibrated_mass", "uncalibrated_mass"])
@pytest.mark.parametrize("calibration", [None, {"status": "not_applied"}])
def test_report_calibrated_peak_requires_applied_fit_before_raw_read(tmp_path, marker, calibration):
    with pytest.raises(ValueError, match="applied calibration"):
        build_report_ion_volume(tmp_path / "does-not-exist.raw", {"mass": 204.0, marker: 51.0},
                                calibration=calibration)


@pytest.mark.parametrize("calibration", [
    {"status": "applied", "sqrt_slope": 0.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": np.nan, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": np.inf},
    {"status": "applied", "sqrt_intercept": 0.0},
    {"status": "preview", "sqrt_slope": 1.0, "sqrt_intercept": 0.0},
])
def test_report_invalid_calibration_rejected_before_raw_read(tmp_path, calibration):
    with pytest.raises(ValueError):
        build_report_ion_volume(tmp_path / "does-not-exist.raw", {"mass": 51.0},
                                calibration=calibration)


def test_report_sampled_cycle_map_keeps_counts_and_evidence_aligned(tmp_path):
    path = _write_depth(tmp_path / "cycles.raw", [
        [(51.0, index, 0)] * (index + 1) + [(54.0, index, 1)]
        for index in range(4)
    ])
    volume, evidence = build_report_ion_volume(path, {"mass": 51.0}, max_cycles=2)

    np.testing.assert_array_equal(volume.cycle_indices, [0, 3])
    np.testing.assert_array_equal(volume.tic_by_cycle, [1, 4])
    np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), [1, 4])
    _assert_evidence_matches_volume(volume, evidence)


def test_report_cancellation_before_raw_read_propagates(tmp_path):
    with pytest.raises(AnalysisCancelled):
        build_report_ion_volume(tmp_path / "does-not-exist.raw", {"mass": 51.0},
                                should_cancel=lambda: True)


def test_report_cancellation_during_cycle_pass_propagates(tmp_path):
    path = _write_depth(tmp_path / "cancel.raw", [[(51.0, 0, 0)]] * 4)
    checks = 0

    def should_cancel():
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(AnalysisCancelled):
        build_report_ion_volume(path, {"mass": 51.0}, should_cancel=should_cancel)
    assert checks >= 3


@pytest.mark.slow
def test_real_008_report_volume_matches_all_cycle_event_counts(sample_raw_large, record_property):
    volume, evidence = build_report_ion_volume(
        sample_raw_large, {"mass": 27.0, "lo_mass": 26.5, "hi_mass": 27.5}, max_cycles=410,
    )
    source_window = evidence["integration"]["source_window"]
    curves = summarize_depth_windows(sample_raw_large, [("Al", *source_window)])
    expected = curves.counts_by_cycle["Al"][volume.cycle_indices]

    assert len(volume.cycle_indices) == len(curves.tic_by_cycle) == 410
    np.testing.assert_array_equal(volume.cycle_indices, np.arange(410))
    assert int(expected.sum()) > 0
    np.testing.assert_array_equal(volume.tic_by_cycle, expected)
    np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), expected)
    _assert_evidence_matches_volume(volume, evidence)
    record_property("raw_file", sample_raw_large.name)
    record_property("source_window", json.dumps(source_window))
    record_property("validated_cycles", len(volume.cycle_indices))
    record_property("total_ion_counts", int(expected.sum()))
    record_property("reference", "pipeline.depth_profile.summarize_depth_windows")
