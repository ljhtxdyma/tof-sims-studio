"""Tests for the IonVolumeWorker background thread."""
import json
import struct
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import MassCalibration
from tof_sims_studio.pipeline import depth_profile
from tof_sims_studio.pipeline.manual_calibration import fit_from_calibration
from tof_sims_studio.pipeline.report_volume import compose_mass_calibration
from tof_sims_studio.workers.ion_volume_worker import IonVolumeWorker


def test_ion_volume_worker_emits_result_with_correct_args(monkeypatch):
    expected_volume = SimpleNamespace(data="fake-volume")
    expected_evidence = {"integration": {"method": "inclusive_raw_event_mass_bounds"}}
    calibration = {"status": "applied", "sqrt_slope": 1.001, "sqrt_intercept": 0.01}
    calibration["provenance"] = {"source": "test"}
    expected_calibration = deepcopy(calibration)
    display_bounds = [68.6123456789, 69.2345678901]
    calls = []

    def fake_build(raw_path, *, mass, tolerance, **kwargs):
        calls.append((str(raw_path), mass, tolerance, kwargs))
        return expected_volume, expected_evidence

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.report_volume.build_calibrated_ion_volume",
        fake_build,
    )

    worker = IonVolumeWorker("fake.raw", mass=68.925, tolerance=0.25,
                             calibration=calibration, max_cycles=3,
                             display_bounds=display_bounds)
    calibration["sqrt_slope"] = 2.0
    calibration["provenance"]["source"] = "mutated after construction"
    display_bounds[0] = 1.0
    results = []
    published_evidence = []
    progress = []
    worker.result_ready.connect(results.append)
    worker.result_ready.connect(lambda _: published_evidence.append(worker.integration_evidence))
    worker.progress_update.connect(progress.append)

    worker.run()

    assert results == [expected_volume]
    assert len(calls) == 1
    raw_path, mass, tolerance, kwargs = calls[0]
    assert (raw_path, mass, tolerance) == ("fake.raw", 68.925, 0.25)
    assert kwargs["calibration"] == expected_calibration
    assert (kwargs["lo"], kwargs["hi"]) == (68.6123456789, 69.2345678901)
    assert kwargs["max_cycles"] == 3
    assert callable(kwargs["should_cancel"])
    assert kwargs["should_cancel"]() is False
    # Evidence must be available when the result slot publishes the operation.
    assert published_evidence == [expected_evidence]
    assert progress  # a status string was emitted
    assert "Streaming" in progress[0]


def test_ion_volume_worker_emits_error_on_failure(monkeypatch):
    def fake_build(raw_path, *, mass, tolerance, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.report_volume.build_calibrated_ion_volume",
        fake_build,
    )

    worker = IonVolumeWorker("fake.raw", mass=68.925)
    errors = []
    results = []
    worker.error_occurred.connect(errors.append)
    worker.result_ready.connect(results.append)

    worker.run()

    assert results == []  # no result on failure
    assert errors == ["boom"]


def test_ion_volume_worker_reports_cancellation_as_cancellation(monkeypatch):
    """Cancelling is not a failure: no result, and no error banner either."""
    from tof_sims_studio.core.cancellation import AnalysisCancelled

    def fake_build(raw_path, *, mass, tolerance, **kwargs):
        raise AnalysisCancelled("analysis cancelled")

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.report_volume.build_calibrated_ion_volume",
        fake_build,
    )

    worker = IonVolumeWorker("fake.raw", mass=68.925)
    errors = []
    results = []
    worker.error_occurred.connect(errors.append)
    worker.result_ready.connect(results.append)

    worker.run()

    assert results == []
    assert errors == []


def _write_neighboring_depth(path, cycle_count=1):
    """Two distinct pixels carry m/z 51 and 50 inside the same coarse bin."""
    header = "\n".join([
        "AcquisitionType: Phased Profile", f"NoFrames: {cycle_count}",
        f"NoSputCycles: {cycle_count}", "FramesPerCycle: 1",
        "Acquire Type=Phased Profile", "Polarity=Positive", f"Cycles={cycle_count}",
        "Raster Resolution=4", "SystemEx=nanoTOF3+", "Start Mass (amu)=0.0",
        "End Mass (amu)=2000.0", "MassCalSlopeInUSecPerSqrtAMU=1.0",
        "MassCalInterceptInUSec=0.0", "Ion Species=Bi",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for _ in range(cycle_count):
        for mass, x in ((51.0, 0), (50.0, 1)):
            # Keep the 50 ion just above its exact bin edge after tick quantization.
            tick = int(np.ceil(calibration.mass_to_time_ticks(mass)))
            records.extend(struct.pack("<II", (0x20 << 26) | tick, x))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


def _run_and_collect(worker):
    results, errors = [], []
    worker.result_ready.connect(results.append)
    worker.error_occurred.connect(errors.append)
    worker.run()
    return results, errors


def _assert_integral_evidence(volume, evidence):
    assert evidence["integration"]["method"] == "inclusive_raw_event_mass_bounds"
    assert evidence["integration"]["source_window"] == list(volume.mass_bounds)
    assert evidence["cycle_indices"] == volume.cycle_indices.tolist()
    assert evidence["tic_by_cycle"] == volume.tic_by_cycle.tolist()
    np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), volume.tic_by_cycle)
    assert evidence["segmentation"] == volume.segmentation
    assert evidence["warnings"] == volume.warnings
    json.dumps(evidence, allow_nan=False)


@pytest.mark.parametrize("calibration", [
    None,
    {"status": "not_applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0,
     "reason": "rejected fit is diagnostic only"},
])
def test_worker_exact_window_excludes_neighbor_and_keeps_header_axis(tmp_path, calibration):
    raw_path = _write_neighboring_depth(tmp_path / "neighboring.raw")
    legacy = depth_profile.build_depth_ion_volume(raw_path, 51.0, 0.25)
    assert int(legacy.volume.sum()) == 2

    worker = IonVolumeWorker(raw_path, 51.0, calibration=calibration, max_cycles=3)
    results, errors = _run_and_collect(worker)

    assert errors == []
    assert len(results) == 1
    expected = np.zeros((1, 4, 4), dtype=np.uint32)
    expected[0, 0, 0] = 1
    np.testing.assert_array_equal(results[0].volume, expected)
    integration = worker.integration_evidence["integration"]
    assert integration["display_window"] == [50.75, 51.25]
    assert integration["source_window"] == [50.75, 51.25]
    _assert_integral_evidence(results[0], worker.integration_evidence)


def test_worker_applied_fit_integrates_displayed_204_on_source_51(tmp_path):
    raw_path = _write_neighboring_depth(tmp_path / "calibrated.raw")
    calibration = {"status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0}
    worker = IonVolumeWorker(raw_path, 204.0, tolerance=1.0,
                             calibration=calibration, max_cycles=3)

    results, errors = _run_and_collect(worker)

    assert errors == []
    assert len(results) == 1
    expected = np.zeros((1, 4, 4), dtype=np.uint32)
    expected[0, 0, 0] = 1
    np.testing.assert_array_equal(results[0].volume, expected)
    integration = worker.integration_evidence["integration"]
    assert integration["display_window"] == [203.0, 205.0]
    np.testing.assert_allclose(integration["source_window"], [50.75, 51.25], rtol=1e-14)
    assert integration["calibration"] == calibration
    _assert_integral_evidence(results[0], worker.integration_evidence)


def test_worker_explicit_bounds_override_center_and_tolerance_without_rounding(tmp_path):
    raw_path = _write_neighboring_depth(tmp_path / "explicit.raw")
    bounds = (50.712345678901, 51.234567890123)
    worker = IonVolumeWorker(raw_path, 50.0, tolerance=0.01, display_bounds=bounds)

    results, errors = _run_and_collect(worker)

    assert errors == []
    assert len(results) == 1
    expected = np.zeros((1, 4, 4), dtype=np.uint32)
    expected[0, 0, 0] = 1
    np.testing.assert_array_equal(results[0].volume, expected)
    integration = worker.integration_evidence["integration"]
    assert integration["display_window"] == list(bounds)
    assert integration["source_window"] == list(bounds)
    assert integration["window_source"] == "explicit_peak_window"
    _assert_integral_evidence(results[0], worker.integration_evidence)


@pytest.mark.parametrize("calibration", [
    {"status": "applied"},
    {"status": "applied", "sqrt_slope": 0.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": -1.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": np.nan, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": np.inf},
])
def test_worker_invalid_applied_fit_emits_error_before_raw_read(tmp_path, monkeypatch, calibration):
    reads = []

    def unexpected_read(*args, **kwargs):
        reads.append(args)
        raise AssertionError("invalid calibration reached RAW reader")

    monkeypatch.setattr(depth_profile.PhiRawReader, "read_header", unexpected_read)
    worker = IonVolumeWorker(tmp_path / "not-read.raw", 51.0, calibration=calibration)

    results, errors = _run_and_collect(worker)

    assert reads == []
    assert results == []
    assert len(errors) == 1
    assert errors[0]
    assert not worker.integration_evidence


def test_worker_pre_cancel_does_not_read_or_publish(tmp_path, monkeypatch):
    reads = []

    def unexpected_read(*args, **kwargs):
        reads.append(args)
        raise AssertionError("cancelled worker reached RAW reader")

    monkeypatch.setattr(depth_profile.PhiRawReader, "read_header", unexpected_read)
    worker = IonVolumeWorker(tmp_path / "not-read.raw", 51.0)
    monkeypatch.setattr(worker, "isInterruptionRequested", lambda: True)

    results, errors = _run_and_collect(worker)

    assert reads == []
    assert results == []
    assert errors == []
    assert not worker.integration_evidence


def test_worker_cancel_during_real_cycle_read_has_no_partial_result(tmp_path, monkeypatch):
    raw_path = _write_neighboring_depth(tmp_path / "cancel.raw", cycle_count=4)
    original_read = depth_profile._read_record_window
    reads = []

    def read_then_cancel(*args, **kwargs):
        result = original_read(*args, **kwargs)
        reads.append(args)
        return result

    monkeypatch.setattr(depth_profile, "_read_record_window", read_then_cancel)
    worker = IonVolumeWorker(raw_path, 51.0)
    monkeypatch.setattr(worker, "isInterruptionRequested", lambda: bool(reads))

    results, errors = _run_and_collect(worker)

    assert 0 < len(reads) < 4
    assert results == []
    assert errors == []
    assert not worker.integration_evidence


@pytest.mark.slow
def test_real_008_worker_volume_matches_sampled_source_window_counts(sample_raw_large, record_property):
    automatic = {"status": "applied", "sqrt_slope": 0.9999196043458907,
                 "sqrt_intercept": -0.000052129707131679866}
    manual = {"status": "applied", "sqrt_slope": 1.001, "sqrt_intercept": 0.01}
    calibrations = {
        "not_applied": {"status": "not_applied"},
        "composed_applied": compose_mass_calibration(automatic, manual),
    }
    cases = {}
    for name, calibration in calibrations.items():
        fit = fit_from_calibration(calibration)
        bounds = (26.5, 27.5) if fit is None else tuple(fit.apply(np.array([26.5, 27.5])))
        mass = 27.0 if fit is None else float(fit.apply(27.0))
        worker = IonVolumeWorker(sample_raw_large, mass, tolerance=0.5, max_cycles=5,
                                 calibration=calibration, display_bounds=bounds)
        results, errors = _run_and_collect(worker)
        assert errors == []
        assert len(results) == 1
        cases[name] = (results[0], worker.integration_evidence)

    # Read the independent event-curve reference once for both exact source windows.
    curves = depth_profile.summarize_depth_windows(sample_raw_large, [
        (name, *evidence["integration"]["source_window"])
        for name, (_, evidence) in cases.items()
    ])
    assert len(curves.tic_by_cycle) == 410
    for name, (volume, evidence) in cases.items():
        expected = curves.counts_by_cycle[name][volume.cycle_indices]
        np.testing.assert_array_equal(volume.cycle_indices, [0, 102, 204, 306, 409])
        assert int(expected.sum()) > 0
        np.testing.assert_array_equal(volume.tic_by_cycle, expected)
        np.testing.assert_array_equal(volume.volume.sum(axis=(1, 2)), expected)
        _assert_integral_evidence(volume, evidence)
        integration = evidence["integration"]
        assert integration["calibration"] == calibrations[name]
        np.testing.assert_allclose(integration["source_window"], [26.5, 27.5], rtol=1e-14)
        record_property(f"{name}_integration", json.dumps(integration, allow_nan=False))
        record_property(f"{name}_sampled_cycle_indices", json.dumps(volume.cycle_indices.tolist()))
        record_property(f"{name}_total_sampled_ion_counts", int(expected.sum()))
    np.testing.assert_array_equal(cases["not_applied"][0].volume, cases["composed_applied"][0].volume)
    record_property("raw_file", sample_raw_large.name)
    record_property("reference", "pipeline.depth_profile.summarize_depth_windows")
