"""Controlled provider/queue boundaries: no network or real dataset mutation."""
from __future__ import annotations

from threading import Event
import time

from fastapi.testclient import TestClient
import pytest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState
from tof_sims_studio.server import llm


def _terminal(client, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.get(f"/api/jobs/{job_id}").json()
        if result["status"] != "running":
            return result
        time.sleep(.01)
    raise AssertionError("Fixture job did not terminate")


def _dataset(polarity):
    return SpectrumDataset(metadata=DatasetMetadata(
        source_path="fixture.raw", instrument="fixture", polarity=polarity,
        pixel_size_um=0, image_shape=(1, 1), mass_range_amu=(1, 30),
        n_cycles=1, is_depth_profile=False, raw_metadata={},
    ))


def _client():
    state = ServerState()
    state.dataset = _dataset("Negative")
    jobs = JobManager(max_workers=1)
    return TestClient(create_app(state=state, jobs=jobs)), state, jobs


@pytest.mark.parametrize("route,body,method", [
    ("/api/llm/suggest", {"description": "fixture"}, "suggest_species"),
    ("/api/llm/review", {"peaks": [{"mass": 12}]}, "review_candidates"),
])
def test_cancelled_queued_advisor_never_calls_provider(monkeypatch, route, body, method):
    client, _, jobs = _client()
    entered, release = Event(), Event()
    calls = []
    monkeypatch.setattr(llm, "resolve_model", lambda: "fixture-model")
    monkeypatch.setattr(llm, method, lambda *a, **kw: calls.append(a) or {})

    def blocker(progress, cancel):
        entered.set()
        assert release.wait(5)

    jobs.submit("fixture-blocker", blocker)
    assert entered.wait(2)
    with client:
        try:
            job_id = client.post(route, json=body).json()["job_id"]
            assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
        finally:
            release.set()
        result = _terminal(client, job_id)
        assert result["status"] == "cancelled", result
        assert calls == []


def test_queued_advisor_keeps_request_polarity_when_dataset_changes(monkeypatch):
    client, state, jobs = _client()
    entered, release = Event(), Event()
    calls = []
    monkeypatch.setattr(llm, "resolve_model", lambda: "fixture-model")

    def suggest(description, polarity, **kwargs):
        calls.append(polarity)
        return {"species": [], "polarity": polarity, "provenance": "llm-advised"}

    monkeypatch.setattr(llm, "suggest_species", suggest)

    def blocker(progress, cancel):
        entered.set()
        assert release.wait(5)

    jobs.submit("fixture-blocker", blocker)
    assert entered.wait(2)
    with client:
        try:
            job_id = client.post("/api/llm/suggest", json={"description": "negative sample"}).json()["job_id"]
            with state.lock:
                state.dataset = _dataset("Positive")
                state.generation += 1
        finally:
            release.set()
        result = _terminal(client, job_id)
        assert calls == [], result
        assert result["status"] == "cancelled", result
        assert result["result"] is None


@pytest.mark.parametrize("invalidate", ["cancel", "dataset"])
def test_inflight_advisor_invalidation_does_not_publish_success(monkeypatch, invalidate):
    client, state, _ = _client()
    entered, release = Event(), Event()
    monkeypatch.setattr(llm, "resolve_model", lambda: "fixture-model")

    def suggest(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return {"species": [{"ion": "C-"}]}

    monkeypatch.setattr(llm, "suggest_species", suggest)
    with client:
        try:
            job_id = client.post("/api/llm/suggest", json={"description": "fixture"}).json()["job_id"]
            assert entered.wait(2)
            if invalidate == "cancel":
                client.post(f"/api/jobs/{job_id}/cancel")
            else:
                with state.lock:
                    state.dataset = _dataset("Positive")
                    state.generation += 1
        finally:
            release.set()
        result = _terminal(client, job_id)
        assert result["status"] == "cancelled", result
        assert result["result"] is None
