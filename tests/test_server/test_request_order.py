"""Adversarial scheduling must preserve the latest submitted scientific intent."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState


CASES = {
    "annotate": ("annotation", "/api/annotate", {}, "peak_annotation.annotate_total_spectrum"),
    "depth": ("depth_summary", "/api/depth", {}, "depth_profile.summarize_depth_profile"),
    "depth-windows": (
        "depth_window_curves", "/api/depth/curves",
        {"windows": [{"label": "ion", "lo": .9, "hi": 1.1}]},
        "depth_profile.summarize_depth_windows",
    ),
    "volume": ("volume_payload", "/api/volume", {"mass": 1.}, "depth_profile.build_depth_ion_volume"),
    "report": ("report", "/api/report", {}, "auto_analyze.run_auto_analysis"),
}


def _result(kind, value):
    return {
        "annotate": SimpleNamespace(peaks=[value]),
        "depth": SimpleNamespace(tic_by_cycle=np.array([value]), sputter_interval_s=1.,
                                 segmentation={}, warnings=[str(value)]),
        "depth-windows": SimpleNamespace(labels=["ion"], counts_by_cycle={"ion": [value]},
                                         tic_by_cycle=np.array([value]), sputter_interval_s=1.),
        "volume": SimpleNamespace(mass=float(value), tolerance=.1,
                                  volume=np.full((1, 1, 1), value, dtype=np.uint32),
                                  cycle_indices=[0], tic_by_cycle=[value], segmentation={}),
        "report": SimpleNamespace(status=SimpleNamespace(value="completed"),
                                  package=SimpleNamespace(root=Path(f"package-{value}"),
                                                          report="report.html"), warnings=[]),
    }[kind]


def _state():
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({
        "Acquire Type": "Phased Profile", "Cycles": "2",
    }))
    state.dataset.metadata.source_path = "sample.raw"
    return state


def _submit(client, endpoint, body):
    response = client.post(endpoint, json=body)
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


@pytest.mark.parametrize("kind", CASES)
@pytest.mark.parametrize("newer_outcome", ["success", "failed", "cancelled"])
def test_older_completion_never_overwrites_newer_intent(monkeypatch, kind, newer_outcome):
    attribute, endpoint, body, pipeline = CASES[kind]
    state, jobs = _state(), JobManager(max_workers=2)
    previous = {} if kind == "depth-windows" else object()
    setattr(state, attribute, previous)
    started, release = Event(), Event()
    calls = []

    def work(*args, **kwargs):
        calls.append(len(calls) + 1)
        number = len(calls)
        if number == 1:
            started.set()
            assert release.wait(10)
        elif newer_outcome == "failed":
            raise ValueError("newer input failed")
        elif newer_outcome == "cancelled":
            raise AnalysisCancelled()
        return _result(kind, number)

    monkeypatch.setattr(f"tof_sims_studio.pipeline.{pipeline}", work)
    with TestClient(create_app(state=state, jobs=jobs)) as client:
        try:
            older = _submit(client, endpoint, body)
            assert started.wait(5)
            newer = _submit(client, endpoint, body)
            jobs.wait(newer, timeout=5)
            assert jobs.get(newer)["status"] == (
                "succeeded" if newer_outcome == "success" else newer_outcome
            )
            published = getattr(state, attribute)
            if newer_outcome == "success":
                assert published is not previous
            else:
                assert published is previous
        finally:
            release.set()
        jobs.wait(older, timeout=5)
        assert jobs.get(older)["result"] == {"stale": True}
        assert getattr(state, attribute) is published


@pytest.mark.parametrize("kind", CASES)
def test_calibration_invalidation_rejects_all_pending_operations(monkeypatch, kind):
    attribute, endpoint, body, pipeline = CASES[kind]
    state, jobs = _state(), JobManager(max_workers=1)
    started, release = Event(), Event()

    def work(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return _result(kind, 1)

    monkeypatch.setattr(f"tof_sims_studio.pipeline.{pipeline}", work)
    with TestClient(create_app(state=state, jobs=jobs)) as client:
        try:
            job_id = _submit(client, endpoint, body)
            assert started.wait(5)
            dataset, generation = state.dataset, state.generation
            state.invalidate_derived()
            assert state.dataset is dataset
            assert state.generation == generation + 1
        finally:
            release.set()
        jobs.wait(job_id, timeout=5)
        assert jobs.get(job_id)["result"] == {"stale": True}
        assert getattr(state, attribute) is None


@pytest.mark.parametrize("kind", CASES)
def test_request_identity_is_reserved_before_job_start(monkeypatch, kind):
    attribute, endpoint, body, pipeline = CASES[kind]
    state, jobs = _state(), JobManager()
    queued = []

    def submit(kind, fn, **kwargs):
        queued.append(fn)
        return str(len(queued))

    monkeypatch.setattr(jobs, "submit", submit)
    monkeypatch.setattr(f"tof_sims_studio.pipeline.{pipeline}", lambda *a, **k: _result(kind, 1))
    with TestClient(create_app(state=state, jobs=jobs)) as client:
        _submit(client, endpoint, body)
        _submit(client, endpoint, body)
        assert queued[1](lambda *a: None, lambda: False)["stale"] is False
        latest = getattr(state, attribute)
        assert queued[0](lambda *a: None, lambda: False) == {"stale": True}
        assert getattr(state, attribute) is latest


def test_cache_hit_supersedes_inflight_request_for_other_window(monkeypatch):
    state, jobs = _state(), JobManager(max_workers=1)
    cache = {
        "curves": {"ion": [8.]}, "windows": {"ion": [.9, 1.1]},
        "tic": [7.], "n_cycles": 1, "sputter_interval_s": 1.,
    }
    state.depth_window_curves = cache
    started, release = Event(), Event()

    def work(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return _result("depth-windows", 1)

    monkeypatch.setattr("tof_sims_studio.pipeline.depth_profile.summarize_depth_windows", work)
    with TestClient(create_app(state=state, jobs=jobs)) as client:
        try:
            older = _submit(client, "/api/depth/curves", {
                "windows": [{"label": "ion", "lo": 1.9, "hi": 2.1}],
            })
            assert started.wait(5)
            response = client.post("/api/depth/curves", json=CASES["depth-windows"][2])
            assert response.json()["curves"] == {"ion": [8.]}
        finally:
            release.set()
        jobs.wait(older, timeout=5)
        assert jobs.get(older)["result"] == {"stale": True}
        assert state.depth_window_curves is cache
