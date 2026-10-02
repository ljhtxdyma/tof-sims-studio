"""Calibration API revision, validation, restore, and concurrency regression tests."""
from dataclasses import replace
from threading import Event

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.pipeline.manual_calibration import (
    calibration_list_to_dict,
    fit_manual_calibration,
)
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation, TotalSpectrumSummary
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


def _refs():
    return [{"label": label, "observed_mass": mass, "exact_mass": mass * 1.0002}
            for label, mass in [("C", 12.0), ("Al", 27.0), ("Si", 28.0)]]


@pytest.fixture
def calibration_client(tmp_path):
    state = ServerState()
    axis = np.linspace(10.0, 32.0, 4401)
    intensity = np.zeros_like(axis)
    for mass in (12.05, 27.05, 28.05):
        intensity[np.argmin(abs(axis - mass))] = 1000
    path = tmp_path / "source.raw"
    metadata = DatasetMetadata(str(path), "synthetic", "Positive", 1.0, (1, 1),
                               (10.0, 32.0), 1, False, {})
    state.dataset = SpectrumDataset(metadata, axis, intensity.reshape(1, 1, 1, -1))
    state.generation = 7
    state.calibration_source_summary = TotalSpectrumSummary(axis, intensity, metadata, 3000)
    state.annotation = InteractiveAnnotation(axis, intensity, [], {
        "status": "applied", "sqrt_slope": 1.0, "sqrt_intercept": 0.0,
        "matched_locks": _refs(), "rms_residual_ppm": 0.0,
    }, "Positive")
    with TestClient(create_app(state=state)) as client:
        yield client, state


def _body(state, references=None, generation=None):
    return {"generation": state.generation if generation is None else generation,
            "references": _refs() if references is None else references}


def _job(client, response):
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    manager = client.app.state.bundle.jobs
    manager.wait(job_id, timeout=10)
    return manager.get(job_id)


def _apply(client, state, references=None):
    result = _job(client, client.post("/api/calibration/apply", json=_body(state, references)))
    assert result["status"] == "succeeded", result
    return result


def test_context_reports_original_anchor_scale_and_current_revision(calibration_client):
    client, state = calibration_client
    state.annotation = replace(state.annotation, mass_axis=state.annotation.mass_axis * 1.1)
    result = client.get("/api/calibration")
    assert result.status_code == 200
    payload = result.json()
    assert payload["references"] == _refs()
    assert payload["source_mass_range"] == [10.0, 32.0]
    assert payload["generation"] == 7
    assert payload["can_restore"] is False


def test_preview_is_nonmutating_and_has_portable_export(calibration_client):
    client, state = calibration_client
    baseline = state.annotation
    state.report = {"html": "existing"}
    response = client.post("/api/calibration/preview", json=_body(state))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "preview"
    assert payload["source"] == "manual"
    assert payload["rms_residual_ppm"] < 1e-6
    assert payload["calibration_list"]["schema_version"] == 1
    assert state.generation == 7
    assert state.annotation is baseline
    assert state.report == {"html": "existing"}
    assert state.calibration_history == []
    assert client.app.state.bundle.jobs.list() == []


@pytest.mark.parametrize("endpoint", ["preview", "apply"])
@pytest.mark.parametrize("references", [[], [{"observed_mass": 12, "exact_mass": 12}],
    [{"label": "a", "observed_mass": 12, "exact_mass": 12},
     {"label": "b", "observed_mass": 12, "exact_mass": 27}],
    [{"label": "a", "observed_mass": -1, "exact_mass": 12},
     {"label": "b", "observed_mass": 27, "exact_mass": 27}],
    [{"label": "a", "observed_mass": 90, "exact_mass": 90},
     {"label": "b", "observed_mass": 100, "exact_mass": 100}],
])
def test_invalid_references_rejected_before_job_submission(calibration_client, endpoint, references):
    client, state = calibration_client
    response = client.post(f"/api/calibration/{endpoint}", json=_body(state, references))
    assert response.status_code == 400, response.text
    assert state.generation == 7
    assert client.app.state.bundle.jobs.list() == []


@pytest.mark.parametrize("endpoint", ["preview", "apply", "reset", "import"])
def test_outdated_dialog_generation_rejected(calibration_client, endpoint):
    client, state = calibration_client
    body = _body(state, generation=6)
    body["calibration_list"] = calibration_list_to_dict(_refs())
    response = client.post(f"/api/calibration/{endpoint}", json=body)
    assert response.status_code == 409
    assert state.generation == 7
    assert client.app.state.bundle.jobs.list() == []


@pytest.mark.parametrize("condition,status", [("none", 404), ("unsupported", 409), ("nonraw", 409)])
def test_context_blocks_missing_or_unvalidated_input(calibration_client, condition, status):
    client, state = calibration_client
    if condition == "none":
        state.clear()
    elif condition == "unsupported":
        state.analysis_supported = False
    else:
        state.dataset.metadata.source_path = "source.imzML"
    assert client.get("/api/calibration").status_code == status


def test_import_preserves_observations_for_review_without_applying_saved_fit(calibration_client):
    client, state = calibration_client
    baseline = state.annotation
    payload = calibration_list_to_dict(_refs())
    payload["sqrt_slope"] = 2.0
    payload["sqrt_intercept"] = 0.5
    response = client.post("/api/calibration/import", json={
        "generation": 7, "calibration_list": payload,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["requires_preview"] is True
    assert data["references"] == _refs()
    assert data["generation"] == 7
    assert state.annotation is baseline
    assert state.generation == 7
    assert not state.manual_calibration_active


def test_import_rejects_invalid_schema(calibration_client):
    client, state = calibration_client
    response = client.post("/api/calibration/import", json={
        "generation": state.generation, "calibration_list": {"schema_version": 99},
    })
    assert response.status_code == 400


def test_apply_once_invalidates_derived_and_rejects_repeated_request(calibration_client):
    client, state = calibration_client
    baseline = state.annotation
    original_axis = state.dataset.mass_axis.copy()
    state.depth_summary = object()
    state.depth_window_curves = {"curve": [1]}
    state.volume_payload = {"old": True}
    state.report = {"old": True}
    request = _body(state)
    result = _job(client, client.post("/api/calibration/apply", json=request))
    assert result["status"] == "succeeded"
    assert result["result"]["generation"] == 8
    assert state.generation == 8
    assert state.manual_calibration_active
    assert state.calibration_baseline_annotation is baseline
    assert state.annotation.calibration["source"] == "manual"
    for attr in ("depth_summary", "depth_window_curves", "volume_payload", "report"):
        assert getattr(state, attr) is None
    assert len(state.calibration_history) == 1
    assert client.post("/api/calibration/apply", json=request).status_code == 409
    assert len(client.app.state.bundle.jobs.list()) == 1
    np.testing.assert_array_equal(state.dataset.mass_axis, original_axis)


def test_second_fit_uses_original_axis_and_restore_preserves_pre_manual_annotation(calibration_client):
    client, state = calibration_client
    baseline = state.annotation
    original_summary = state.calibration_source_summary
    _apply(client, state)
    refs = _refs()
    for ref in refs:
        ref["exact_mass"] *= 1.0003
    _apply(client, state, refs)
    np.testing.assert_array_equal(state.annotation.mass_axis,
                                  fit_manual_calibration(refs).apply(original_summary.mass_axis))
    assert state.calibration_baseline_annotation is baseline
    assert state.generation == 9
    response = client.post("/api/calibration/reset", json={"generation": 9})
    assert response.status_code == 200
    assert response.json()["generation"] == 10
    assert state.annotation is baseline
    assert not state.manual_calibration_active
    assert state.calibration_baseline_annotation is None
    assert state.calibration_history[-1]["operation"] == "manual_calibration_restore"
    assert client.post("/api/calibration/reset", json={"generation": 10}).status_code == 409


@pytest.mark.parametrize("action", ["clear", "load"])
def test_dataset_change_clears_manual_state_and_cached_source(calibration_client, monkeypatch, tmp_path, action):
    client, state = calibration_client
    _apply(client, state)
    if action == "clear":
        state.clear()
    else:
        path = tmp_path / "next.raw"
        path.write_bytes(b"placeholder")
        dataset = SpectrumDataset(replace(state.dataset.metadata, source_path=str(path)))
        monkeypatch.setattr(state, "_load", lambda *_args: (dataset, "dense", ""))
        state.open_dataset(path)
    assert not state.manual_calibration_active
    assert state.annotation is None
    assert state.calibration_baseline_annotation is None
    assert state.calibration_source_summary is None
    assert state.calibration_history == []


@pytest.mark.parametrize("action", ["cancel", "clear", "newer_manual", "newer_auto"])
def test_delayed_manual_cannot_overwrite_cancel_or_newer_request(calibration_client, monkeypatch, action):
    client, state = calibration_client
    baseline = state.annotation
    entered, release = Event(), Event()
    manual_result = replace(baseline, calibration={"status": "applied", "source": "manual"})
    auto_result = replace(baseline, calibration={"status": "applied", "source": "auto"})
    calls = 0

    def delayed(_summary, _refs, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            assert release.wait(5)
        # Deliberately ignore cancel; publication itself must enforce it.
        return manual_result

    monkeypatch.setattr("tof_sims_studio.server.calibration_api.apply_manual_calibration", delayed)
    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum",
                        lambda *_args, **_kwargs: auto_result)
    first = client.post("/api/calibration/apply", json=_body(state))
    assert first.status_code == 200
    try:
        assert entered.wait(3)
        if action == "cancel":
            client.post(f"/api/jobs/{first.json()['job_id']}/cancel")
        elif action == "clear":
            state.clear()
        elif action == "newer_manual":
            _apply(client, state)
        else:
            assert _job(client, client.post("/api/annotate", json={}))["status"] == "succeeded"
    finally:
        release.set()
    result = _job(client, first)
    assert result["status"] == "cancelled"
    expected = {"cancel": baseline, "clear": None, "newer_manual": manual_result,
                "newer_auto": auto_result}[action]
    assert state.annotation is expected
    assert len(state.calibration_history) == (1 if action in {"newer_manual", "newer_auto"} else 0)


def test_delayed_auto_cannot_overwrite_newer_manual(calibration_client, monkeypatch):
    client, state = calibration_client
    entered, release = Event(), Event()
    baseline = state.annotation

    def delayed_auto(*_args, **_kwargs):
        entered.set()
        assert release.wait(5)
        return baseline

    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum", delayed_auto)
    first = client.post("/api/annotate", json={})
    try:
        assert entered.wait(3)
        _apply(client, state)
        published = state.annotation
    finally:
        release.set()
    result = _job(client, first)
    assert result["status"] == "succeeded"
    assert result["result"]["stale"] is True
    assert state.annotation is published
    assert state.manual_calibration_active


def test_auto_after_manual_publishes_new_axis_revision_and_clears_manual_status(calibration_client, monkeypatch):
    client, state = calibration_client
    automatic = state.annotation
    _apply(client, state)
    state.depth_window_curves = {"old": True}
    state.report = {"old": True}
    revision = state.generation
    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum",
                        lambda *_args, **_kwargs: automatic)
    result = _job(client, client.post("/api/annotate", json={}))
    assert result["status"] == "succeeded"
    assert state.annotation is automatic
    assert state.generation == revision + 1
    assert not state.manual_calibration_active
    assert state.calibration_baseline_annotation is None
    assert state.depth_window_curves is None
    assert state.report is None


def test_calibration_source_uses_same_sqrt_grid_as_automatic_annotation(calibration_client, monkeypatch):
    client, state = calibration_client
    summary = state.calibration_source_summary
    state.calibration_source_summary = None
    seen = []

    def build(_path, **kwargs):
        seen.append(kwargs)
        return summary

    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", build)
    assert client.get("/api/calibration").status_code == 200
    assert seen[0]["use_sqrt_grid"] is True
    assert client.get("/api/calibration").status_code == 200
    assert len(seen) == 1
