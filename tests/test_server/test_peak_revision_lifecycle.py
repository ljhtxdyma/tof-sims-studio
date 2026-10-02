"""New edit revisions must retire stale scientific and advisory work."""
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.server import llm
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


def _state():
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({}))
    state.dataset.metadata.source_path = "fixture.raw"
    peaks = PeakList()
    peaks.add_manual_peak(12., intensity=5.)
    state.annotation = InteractiveAnnotation(
        mass_axis=np.array([11., 12., 13.]), intensity=np.array([0., 5., 0.]),
        peaks=[{"mass": 12., "intensity": 5.}], calibration={"status": "not_applied"},
        polarity="Positive", peak_list=peaks,
    )
    return state


def test_old_token_cannot_revive_after_peak_edit_invalidation():
    state = _state()
    old = state.reserve_derived("report")
    state.invalidate_peak_derivations()
    new = state.reserve_derived("report")
    assert old.generation == new.generation
    assert not state.derived_is_current(old)
    assert state.derived_is_current(new)


def test_review_rejects_old_generation_before_provider_call(monkeypatch):
    state = _state()
    calls = []
    monkeypatch.setattr(llm, "resolve_model", lambda: calls.append(True) or "fixture")
    with TestClient(create_app(state=state)) as client:
        response = client.post("/api/llm/review", json={
            "generation": state.generation + 1, "peaks": [{"mass": 12.}],
        })
        assert response.status_code == 409
    assert calls == []


@pytest.mark.parametrize("action", ["edit", "inspect"])
def test_inflight_review_tracks_edits_but_allows_readonly_inspection(monkeypatch, action):
    state = _state()
    entered, release = Event(), Event()
    monkeypatch.setattr(llm, "resolve_model", lambda: "fixture")

    def review(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return {"reviews": [{"mass": 12., "preferred": "C+"}]}

    monkeypatch.setattr(llm, "review_candidates", review)
    with TestClient(create_app(state=state)) as client:
        context = client.get("/api/peaks/edit-state").json() if action == "edit" else None
        try:
            job_id = client.post("/api/llm/review", json={
                "generation": state.generation, "peaks": [{"mass": 12.}],
            }).json()["job_id"]
            assert entered.wait(2)
            response = client.get("/api/peaks/edit-state") if action == "inspect" else client.post(
                "/api/peaks/edit", json={
                    "generation": context["generation"], "revision": context["revision"],
                    "action": "update", "peak_id": 1, "ion_label": "analyst label",
                })
            assert response.status_code == 200, response.text
        finally:
            release.set()
        jobs = client.app.state.bundle.jobs
        jobs.wait(job_id, timeout=5)
        assert jobs.get(job_id)["status"] == ("cancelled" if action == "edit" else "succeeded")
        if action == "edit":
            assert jobs.get(job_id)["result"] is None


def test_edited_report_snapshots_peak_list_and_audit(monkeypatch, tmp_path):
    state = _state()
    calls = []

    def report(path, **kwargs):
        calls.append(kwargs)
        # A mutable live list must not be passed into a background exporter.
        state.annotation.peak_list.peaks[0].ion_label = "later edit"
        return SimpleNamespace(status=SimpleNamespace(value="completed"),
                               package=SimpleNamespace(root=tmp_path, report="report.html"), warnings=[])

    monkeypatch.setattr("tof_sims_studio.pipeline.calibrated_report.run_reviewed_report", report)
    with TestClient(create_app(state=state)) as client:
        context = client.get("/api/peaks/edit-state").json()
        edited = client.post("/api/peaks/edit", json={
            "generation": context["generation"], "revision": context["revision"],
            "action": "update", "peak_id": 1, "ion_label": "reviewed label",
        })
        assert edited.status_code == 200, edited.text
        job_id = client.post("/api/report").json()["job_id"]
        jobs = client.app.state.bundle.jobs
        jobs.wait(job_id, timeout=5)
        assert jobs.get(job_id)["status"] == "succeeded", jobs.get(job_id)
    assert calls[0]["annotation"].peak_list.peaks[0].ion_label == "reviewed label"
    assert calls[0]["annotation"] is not state.annotation
    assert calls[0]["operation_history"][-1]["operation_key"] == "peak_update"
