"""Calibration restoration keeps the baseline's authoritative curation session."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import numpy as np
import pytest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation, TotalSpectrumSummary
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def client_state(tmp_path):
    state = ServerState()
    axis = np.linspace(10., 32., 4401)
    intensity = np.zeros_like(axis)
    for mass in (12.05, 27.05, 28.05):
        intensity[np.argmin(abs(axis - mass))] = 1000
    metadata = DatasetMetadata(str(tmp_path / "source.raw"), "synthetic", "Positive",
                               1., (1, 1), (10., 32.), 1, False, {})
    state.dataset = SpectrumDataset(metadata, axis, intensity.reshape(1, 1, 1, -1))
    state.generation = 7
    state.calibration_source_summary = TotalSpectrumSummary(axis, intensity, metadata, 3000)
    peaks = PeakList([Peak(1, 12.05, 12.05, 100, 90, .02, 600, 10,
                           formula="C", ion_label="C+", confidence="A", status="assigned")])
    state.annotation = InteractiveAnnotation(axis, intensity, [{"mass": 12.05, "ion_label": "C+"}],
                                             {"status": "skipped"}, "Positive", peaks)
    with TestClient(create_app(state=state)) as client:
        yield client, state


def context(client):
    response = client.get("/api/peaks/edit-state")
    assert response.status_code == 200, response.text
    return response.json()


def mutation(client, action="update", **values):
    current = context(client)
    body = {key: current[key] for key in ("generation", "revision")}
    endpoint = f"/api/peaks/{action}" if action in {"undo", "redo"} else "/api/peaks/edit"
    if action not in {"undo", "redo"}:
        body.update(action=action, **values)
    response = client.post(endpoint, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def finish(client, response):
    assert response.status_code == 200, response.text
    jobs = client.app.state.bundle.jobs
    job_id = response.json()["job_id"]
    jobs.wait(job_id, 10)
    result = jobs.get(job_id)
    assert result["status"] == "succeeded", result
    return result


def apply(client, state, scale=1.):
    refs = [{"label": label, "observed_mass": observed, "exact_mass": exact * scale}
            for label, observed, exact in [("C", 12.05, 12.), ("Al", 27.05, 27.), ("Si", 28.05, 28.)]]
    return finish(client, client.post("/api/calibration/apply", json={
        "generation": state.generation, "references": refs,
    }))


def restore(client, state):
    response = client.post("/api/calibration/reset", json={"generation": state.generation})
    assert response.status_code == 200, response.text


def report_result():
    return SimpleNamespace(status=SimpleNamespace(value="succeeded"),
                           package=SimpleNamespace(root=Path("reviewed-snapshot"), report="report.html"),
                           warnings=[])


@pytest.mark.parametrize("second_fit", [False, True])
def test_restore_keeps_curated_windows_audit_undo_and_reviewed_report(client_state, monkeypatch, second_fit):
    client, state = client_state
    baseline = state.annotation
    mutation(client, peak_id=1, ion_label="Reviewed C+", lo_mass=12.03, hi_mass=12.07)
    mutation(client, "flag", peak_id=1)
    before = context(client)
    original_session = state.peak_edit_session
    apply(client, state)
    assert state.calibration_baseline_peak_edit_session is original_session
    # Edits made on the temporary manual axis must not contaminate its baseline.
    current_peak = client.get("/api/peaks").json()["peaks"][0]
    mutation(client, peak_id=current_peak["peak_id"], ion_label="Temporary manual-axis label")
    if second_fit:
        apply(client, state, scale=1.0001)
        assert state.calibration_baseline_peak_edit_session is original_session
    restore(client, state)
    after = context(client)
    assert state.annotation is baseline
    assert state.peak_edit_session is original_session
    assert state.calibration_baseline_peak_edit_session is None
    assert after["history"] == before["history"]
    assert after["audit_count"] == 2 and after["can_undo"]
    assert after["generation"] == state.generation != before["generation"]
    assert after["revision"] != before["revision"]
    peak = client.get("/api/peaks").json()["peaks"][0]
    assert peak["ion_label"] == "Reviewed C+"
    assert (peak["lo_mass"], peak["hi_mass"]) == (12.03, 12.07)
    assert peak["status"] == "flagged"
    stale = {"generation": after["generation"], "revision": before["revision"],
             "action": "delete", "peak_id": 1}
    assert client.post("/api/peaks/edit", json=stale).status_code == 409
    captured = []

    def reviewed(*_args, **kwargs):
        captured.append(kwargs)
        return report_result()

    def unexpected(*_args, **_kwargs):
        pytest.fail("A restored curated baseline must use the reviewed report")

    monkeypatch.setattr("tof_sims_studio.pipeline.calibrated_report.run_reviewed_report", reviewed)
    monkeypatch.setattr("tof_sims_studio.pipeline.calibrated_report.run_calibrated_report", unexpected)
    monkeypatch.setattr("tof_sims_studio.pipeline.auto_analyze.run_auto_analysis", unexpected)
    finish(client, client.post("/api/report"))
    assert captured[0]["annotation"] is not baseline  # report has its own snapshot
    assert captured[0]["annotation"].peak_list.peaks[0].ion_label == "Reviewed C+"
    assert all(record in captured[0]["operation_history"] for record in before["history"])
    mutation(client, "undo")
    undone = mutation(client, "undo")
    assert undone["peaks"][0]["ion_label"] == "C+"
    assert undone["peaks"][0]["lo_mass"] is None
    assert captured[0]["annotation"].peak_list.peaks[0].ion_label == "Reviewed C+"
    assert mutation(client, "redo")["peaks"][0]["ion_label"] == "Reviewed C+"


def test_redo_and_audit_survive_repeated_apply_restore_cycles(client_state):
    client, state = client_state
    mutation(client, peak_id=1, ion_label="Reviewed C+")
    mutation(client, "undo")
    before = context(client)
    assert before["can_redo"] and not before["can_undo"]
    apply(client, state)
    restore(client, state)
    assert context(client)["history"] == before["history"]
    redone = mutation(client, "redo")
    assert redone["peaks"][0]["ion_label"] == "Reviewed C+"
    after_redo = context(client)
    apply(client, state)
    apply(client, state, scale=1.0001)
    restore(client, state)
    assert context(client)["history"] == after_redo["history"]
    assert mutation(client, "undo")["peaks"][0]["ion_label"] == "C+"


@pytest.mark.parametrize("create_empty_session", [False, True])
def test_unedited_baseline_does_not_gain_audit_or_reviewed_report(client_state, monkeypatch, create_empty_session):
    client, state = client_state
    if create_empty_session:
        assert context(client)["audit_count"] == 0
    apply(client, state)
    restore(client, state)
    current = context(client)
    assert current["audit_count"] == 0 and current["history"] == []
    assert not current["can_undo"] and not current["can_redo"]
    called = []

    def automatic(*_args, **_kwargs):
        called.append("automatic")
        return report_result()

    monkeypatch.setattr("tof_sims_studio.pipeline.auto_analyze.run_auto_analysis", automatic)
    finish(client, client.post("/api/report"))
    assert called == ["automatic"]


@pytest.mark.parametrize("replacement", ["clear", "open", "automatic"])
def test_replacement_discards_inactive_baseline_session(client_state, monkeypatch, tmp_path, replacement):
    client, state = client_state
    mutation(client, peak_id=1, ion_label="Reviewed C+")
    original = deepcopy(state.annotation)
    apply(client, state)
    assert state.calibration_baseline_peak_edit_session is not None
    if replacement == "clear":
        state.clear()
    elif replacement == "open":
        source = tmp_path / "new.raw"
        source.write_bytes(b"synthetic placeholder")
        dataset = SpectrumDataset(replace(state.dataset.metadata, source_path=str(source)))
        monkeypatch.setattr(state, "_load", lambda *_args: (dataset, "dense", ""))
        state.open_dataset(source)
    else:
        monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum",
                            lambda *_args, **_kwargs: original)
        finish(client, client.post("/api/annotate", json={}))
    assert state.calibration_baseline_peak_edit_session is None
    assert state.calibration_baseline_annotation is None
    assert not state.manual_calibration_active
