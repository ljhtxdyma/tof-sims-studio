"""Exact calibrated depth requests retain the worker's legacy summary API."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.workers.depth_worker import DepthProfileWorker


def _run(worker):
    results, errors = [], []
    worker.result_ready.connect(results.append)
    worker.error_occurred.connect(errors.append)
    worker.run()
    return results, errors


def test_legacy_depth_summary_worker_contract(monkeypatch):
    summary = SimpleNamespace(name="legacy")
    calls = []

    def summarize(path, **kwargs):
        calls.append((str(path), kwargs))
        return summary

    monkeypatch.setattr("tof_sims_studio.pipeline.depth_profile.summarize_depth_profile", summarize)
    worker = DepthProfileWorker("depth.raw", 400, 5, [0, 2])
    assert _run(worker) == ([summary], [])
    assert calls[0][1]["n_mass_bins"] == 400
    assert calls[0][1]["top_n_peaks"] == 5
    assert calls[0][1]["representative_cycles"] == [0, 2]
    assert worker.integration_evidence is None


def test_exact_worker_snapshots_request_and_publishes_evidence_first(monkeypatch):
    windows = [["selected", 203.123456789, 205.987654321]]
    calibration = {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": 0.,
                   "provenance": {"source": "manual"}}
    expected = deepcopy(calibration)
    summary, evidence = object(), {"integration": {"method": "inclusive_raw_event_mass_bounds"}}
    calls, percentages, published = [], [], []

    def summarize(path, request, **kwargs):
        calls.append((str(path), request, kwargs))
        kwargs["progress_cb"](.5)
        assert not kwargs["should_cancel"]()
        return summary, evidence

    monkeypatch.setattr("tof_sims_studio.pipeline.depth_profile.summarize_calibrated_depth_windows", summarize)
    worker = DepthProfileWorker("depth.raw", windows=windows, calibration=calibration)
    worker.result_ready.connect(lambda _: published.append(worker.integration_evidence))
    worker.progress_percent.connect(percentages.append)
    windows[0][1] = 1.
    calibration["provenance"]["source"] = "changed"
    assert _run(worker) == ([summary], [])
    assert calls[0][1] == (("selected", 203.123456789, 205.987654321),)
    assert calls[0][2]["calibration"] == expected
    assert percentages == [50]
    assert published == [evidence]


@pytest.mark.parametrize("phase", ["before", "during", "after"])
def test_exact_worker_cancellation_emits_neither_result_nor_error(monkeypatch, phase):
    cancelled = phase == "before"
    calls = []

    def summarize(*args, **kwargs):
        nonlocal cancelled
        calls.append(True)
        if phase == "during":
            raise AnalysisCancelled("stop")
        cancelled = True
        return object(), {}

    monkeypatch.setattr("tof_sims_studio.pipeline.depth_profile.summarize_calibrated_depth_windows", summarize)
    worker = DepthProfileWorker("depth.raw", windows=[("selected", 1., 2.)])
    monkeypatch.setattr(worker, "isInterruptionRequested", lambda: cancelled)
    assert _run(worker) == ([], [])
    assert bool(calls) is (phase != "before")


def test_exact_worker_invalid_fit_is_error_not_identity(tmp_path):
    worker = DepthProfileWorker(tmp_path / "absent.raw", windows=[("selected", 1., 2.)],
                                calibration={"status": "applied", "sqrt_slope": 0.,
                                             "sqrt_intercept": 0.})
    results, errors = _run(worker)
    assert results == []
    assert len(errors) == 1 and "slope" in errors[0].lower()
