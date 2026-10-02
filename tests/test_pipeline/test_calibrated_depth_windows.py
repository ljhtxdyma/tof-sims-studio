"""Depth plots must count the same calibrated RAW windows as ion volumes."""
import json
import struct

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline.depth_profile import (
    summarize_calibrated_depth_windows,
    summarize_depth_windows,
)


APPLIED = {"status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0}


@pytest.fixture
def ions(tmp_path):
    header = "\n".join([
        "AcquisitionType: Phased Profile", "NoFrames: 2", "NoSputCycles: 2",
        "FramesPerCycle: 1", "Acquire Type=Phased Profile", "Polarity=Positive",
        "Cycles=2", "Raster Resolution=4", "SystemEx=nanoTOF3+",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Ion Species=Bi", "SputterInterval: 15",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    ticks = [int(calibration.mass_to_time_ticks(m)) for m in [51., 54.]]
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for a, b in [(2, 3), (4, 6)]:
        for tick in [ticks[0]] * a + [ticks[1]] * b:
            records.extend(struct.pack("<II", (0x20 << 26) | tick, 0))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path = tmp_path / "depth.raw"
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path, np.asarray(calibration.time_to_mass(np.array(ticks)))


def test_batched_raw_counts_exclude_neighbors_and_plot_offset(ions):
    path, _ = ions
    progress = []
    result, evidence = summarize_calibrated_depth_windows(
        path, [("signal", 50.75, 51.25), ("empty", 51.75, 52.25), ("neighbor", 53.75, 54.25)],
        progress_cb=progress.append,
    )
    assert result.counts_by_cycle["signal"].tolist() == [2, 4]
    assert result.counts_by_cycle["empty"].tolist() == [0, 0]
    assert result.counts_by_cycle["neighbor"].tolist() == [3, 6]
    assert result.tic_by_cycle.tolist() == [5, 10]
    assert progress == [.5, 1.]
    assert evidence["integration"]["method"] == "inclusive_raw_event_mass_bounds"
    assert evidence["integration"]["calibration"] == {"status": "not_applied"}
    assert evidence["cycle_indices"] == [0, 1]
    assert evidence["tic_by_cycle"] == [5, 10]
    assert evidence["segmentation"] == result.segmentation
    json.dumps(evidence, allow_nan=False)


def test_inverse_display_window_and_provenance_snapshot(ions):
    path, _ = ions
    calibration = {**APPLIED, "provenance": {"source": "manual"}}
    result, evidence = summarize_calibrated_depth_windows(
        path, [("signal", 203., 205.)], calibration=calibration,
    )
    assert result.counts_by_cycle["signal"].tolist() == [2, 4]
    assert evidence["integration"]["display_windows"] == {"signal": [203., 205.]}
    np.testing.assert_allclose(evidence["integration"]["source_windows"]["signal"], [50.75, 51.25])
    calibration["provenance"]["source"] = "changed"
    assert evidence["integration"]["calibration"]["provenance"]["source"] == "manual"


@pytest.mark.parametrize("calibration", [None, APPLIED])
def test_exact_float_endpoints_include_both_species(ions, calibration):
    path, masses = ions
    if calibration:
        masses = (2. * np.sqrt(masses)) ** 2
    result, _ = summarize_calibrated_depth_windows(
        path, [("both", *map(float, masses))], calibration=calibration,
    )
    assert result.counts_by_cycle["both"].tolist() == [5, 10]


@pytest.mark.parametrize("windows", [
    [], [("a", 2., 1.)], [("a", 1., 1.)], [("a", np.nan, 2.)], [("a", 1., np.inf)],
    [("a", 1., 2.), ("a", 2., 3.)], [(1, 1., 2.), ("1", 2., 3.)],
])
@pytest.mark.parametrize("summarizer", [summarize_depth_windows, summarize_calibrated_depth_windows])
def test_bad_window_contract_fails_before_io(tmp_path, windows, summarizer):
    with pytest.raises(ValueError):
        summarizer(tmp_path / "missing.raw", windows)


@pytest.mark.parametrize("calibration", [
    {}, {"status": "unknown"}, [], {"status": "applied"},
    {**APPLIED, "sqrt_slope": 0.}, {**APPLIED, "sqrt_slope": -1.},
    {**APPLIED, "sqrt_slope": np.nan}, {**APPLIED, "sqrt_intercept": np.inf},
])
def test_bad_calibration_fails_before_io(tmp_path, calibration):
    with pytest.raises(ValueError):
        summarize_calibrated_depth_windows(tmp_path / "missing.raw", [("a", 1., 2.)],
                                           calibration=calibration)


def test_cancel_before_io(tmp_path):
    with pytest.raises(AnalysisCancelled):
        summarize_calibrated_depth_windows(tmp_path / "missing.raw", [("a", 1., 2.)],
                                           should_cancel=lambda: True)


def test_cancel_between_cycles_does_not_publish_partial_counts(ions):
    path, _ = ions
    progress = []
    with pytest.raises(AnalysisCancelled):
        summarize_calibrated_depth_windows(path, [("a", 50.75, 51.25)],
                                           progress_cb=progress.append,
                                           should_cancel=lambda: bool(progress))
    assert progress == [.5]


def test_cancel_at_final_progress_does_not_publish_result(ions):
    path, _ = ions
    progress = []
    with pytest.raises(AnalysisCancelled):
        summarize_calibrated_depth_windows(path, [("a", 50.75, 51.25)],
                                           progress_cb=progress.append,
                                           should_cancel=lambda: bool(progress and progress[-1] == 1.))
    assert progress == [.5, 1.]


@pytest.mark.slow
def test_real_008_calibrated_window_matches_original_event_counts(sample_raw_large, record_property):
    source = summarize_depth_windows(sample_raw_large, [("Al", 26.5, 27.5)])
    result, evidence = summarize_calibrated_depth_windows(
        sample_raw_large, [("Al", 106., 110.)], calibration=APPLIED,
    )
    np.testing.assert_array_equal(result.counts_by_cycle["Al"], source.counts_by_cycle["Al"])
    np.testing.assert_array_equal(result.tic_by_cycle, source.tic_by_cycle)
    assert len(result.tic_by_cycle) == 410
    assert int(result.counts_by_cycle["Al"].sum()) == 1226712
    assert int(result.tic_by_cycle.sum()) == 55243988
    record_property("raw", sample_raw_large.name)
    record_property("calibrated_window_evidence", json.dumps(evidence))
