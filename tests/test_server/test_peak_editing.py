"""Actual core curation through versioned Web API, including worker isolation."""
from dataclasses import replace
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.pipeline import peak_editing
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def editing_client(tmp_path):
    state = ServerState()
    axis = np.linspace(1.0, 100.0, 1000)
    intensity = np.arange(1000, dtype=float)
    metadata = DatasetMetadata(str(tmp_path / "synthetic.raw"), "synthetic", "Positive",
                               1.0, (1, 1), (1.0, 100.0), 1, False, {})
    state.dataset = SpectrumDataset(metadata, axis, intensity.reshape(1, 1, 1, -1))
    peaks = PeakList([Peak(1, 12.0, 12.0, 100, 90, 0.02, 600, 10,
                           formula="C", ion_label="C+", confidence="A", status="assigned",
                           candidates=(("C+", "A", 1.2), ("other", "C", 34.0)))])
    state.annotation = InteractiveAnnotation(axis, intensity, [{"mass": 12.0}],
                                             {"status": "skipped"}, "Positive", peaks)
    state.generation = 7
    with TestClient(create_app(state=state)) as client:
        yield client, state


def _revision(client):
    context = client.get("/api/peaks/edit-state").json()
    return {key: context[key] for key in ("generation", "revision")}


def _edit(client, action="update", **fields):
    return client.post("/api/peaks/edit", json={**_revision(client), "action": action, **fields})


def test_edit_formula_label_window_keeps_measurements_candidates_and_audits(editing_client):
    client, state = editing_client
    original = state.annotation
    before = client.get("/api/peaks").json()["peaks"][0]
    response = _edit(client, peak_id=1, formula="CH", ion_label="analyst CH+", lo_mass=11.99, hi_mass=12.02)
    assert response.status_code == 200, response.text
    payload = response.json()
    peak = payload["peaks"][0]
    assert peak["formula"] == "CH" and peak["ion_label"] == "analyst CH+"
    assert peak["provenance"] == "manual" and peak["locked"] and peak["confidence"] == "manual"
    exact = formula_mass("CH")
    assert peak["mass_error_ppm"] == pytest.approx((12 - exact) / exact * 1e6)
    for key in ("mass", "apex_mass", "intensity", "area", "snr", "fwhm_da", "candidates"):
        assert peak[key] == before[key]
    assert state.annotation is original
    assert state.generation == 7
    assert payload["total_counts"] == float(original.intensity.sum())
    assert client.get("/api/peaks").json()["peaks"] == payload["peaks"]
    audit = client.get("/api/peaks/edit-state").json()["history"]
    record = audit[0]
    assert record["parameters"]["formula"] == "CH"
    assert record["results"]["before"]["formula"] == "C"
    assert record["results"]["after"]["formula"] == "CH"
    assert record["provenance"]["actor"] == "human"
    assert record["input_revision_id"] != record["output_revision_id"]
    json.dumps(record, allow_nan=False)


def test_add_delete_flag_review_undo_redo_and_branch(editing_client):
    client, state = editing_client
    before = client.get("/api/peaks").json()["peaks"]
    added = _edit(client, "add", mass=28.0, formula="Si", ion_label="Si+", lo_mass=27.98, hi_mass=28.02)
    assert added.status_code == 200, added.text
    assert added.json()["peaks"][1]["area"] == 0
    assert added.json()["peaks"][1]["locked"]
    assert _edit(client, "flag", peak_id=1).json()["peaks"][0]["status"] == "flagged"
    assert _edit(client, "review", peak_id=1).json()["peaks"][0]["status"] == "assigned"
    assert _edit(client, "delete", peak_id=2).status_code == 200
    for _ in range(4):
        assert client.post("/api/peaks/undo", json=_revision(client)).status_code == 200
    assert client.get("/api/peaks").json()["peaks"] == before
    assert client.post("/api/peaks/undo", json=_revision(client)).status_code == 400
    redo = client.post("/api/peaks/redo", json=_revision(client)).json()
    assert len(redo["peaks"]) == 2
    assert redo["operation"]["parent_record_ids"]
    assert _edit(client, peak_id=1, ion_label="new branch").status_code == 200
    assert client.post("/api/peaks/redo", json=_revision(client)).status_code == 400
    assert state.peak_edit_session.context()["redo_count"] == 0


@pytest.mark.parametrize("fields,status", [
    ({"peak_id": 999, "ion_label": "x"}, 404),
    ({"peak_id": 1, "formula": "not a formula!"}, 400),
    ({"peak_id": 1, "ion_label": "x" * 257}, 400),
    ({"peak_id": 1, "ion_label": "bad\nlabel"}, 400),
    ({"peak_id": 1, "lo_mass": 13, "hi_mass": 14}, 400),
    ({"peak_id": 1, "lo_mass": 12, "hi_mass": 12}, 400),
    ({"peak_id": 1, "lo_mass": 11.9}, 400),
    ({"peak_id": 1, "lo_mass": 0.5, "hi_mass": 12.1}, 400),
    ({"peak_id": 1, "formula": None}, 400),
    ({"peak_id": 1}, 400),
    ({"peak_id": True, "ion_label": "x"}, 422),
    ({"peak_id": 1, "mass": 13}, 400),
    ({"peak_id": 1, "provenance": "llm-advised"}, 422),
])
def test_invalid_edit_is_atomic_without_history_or_cache_changes(editing_client, fields, status):
    client, state = editing_client
    before = client.get("/api/peaks").json()
    state.report = {"existing": True}
    result = _edit(client, **fields)
    assert result.status_code == status, result.text
    assert client.get("/api/peaks").json() == before
    assert state.report == {"existing": True}
    assert state.peak_edit_session.audit == []


@pytest.mark.parametrize("mass", [-1, 0, 101])
def test_invalid_added_mass_leaves_list_unchanged(editing_client, mass):
    client, state = editing_client
    assert _edit(client, "add", mass=mass).status_code == 400
    assert len(state.annotation.peak_list.peaks) == 1


def test_failed_composite_edit_rolls_back_formula_and_preserves_redo(editing_client):
    client, state = editing_client
    _edit(client, peak_id=1, ion_label="first")
    client.post("/api/peaks/undo", json=_revision(client))
    before = client.get("/api/peaks").json()
    result = _edit(client, peak_id=1, formula="CH", lo_mass=20, hi_mass=21)
    assert result.status_code == 400
    assert client.get("/api/peaks").json() == before
    assert client.post("/api/peaks/redo", json=_revision(client)).json()["peaks"][0]["ion_label"] == "first"


@pytest.mark.parametrize("change", ["generation", "annotation", "peak_list", "clear"])
def test_dataset_or_annotation_replacement_rejects_old_editor_and_history(editing_client, change):
    client, state = editing_client
    _edit(client, peak_id=1, ion_label="previous")
    previous = _revision(client)
    if change == "generation":
        state.generation += 1
    elif change == "annotation":
        state.annotation = replace(state.annotation)
    elif change == "peak_list":
        object.__setattr__(state.annotation, "peak_list", PeakList.from_dict(state.annotation.peak_list.to_dict()))
    else:
        state.clear()
    result = client.post("/api/peaks/undo", json=previous)
    assert result.status_code == (404 if change == "clear" else 409)
    if change != "clear":
        assert not client.get("/api/peaks/edit-state").json()["can_undo"]


def test_stale_revision_rejected_and_old_jobs_cannot_publish_after_edit(editing_client):
    client, state = editing_client
    revision = _revision(client)
    pending = [state.reserve_derived(kind) for kind in ("annotate", "report", "volume", "depth")]
    state.report, state.volume_payload, state.depth_window_curves = {"old": True}, {}, {}
    assert _edit(client, peak_id=1, ion_label="committed").status_code == 200
    assert all(not state.derived_is_current(item) for item in pending)
    assert state.report is state.volume_payload is state.depth_window_curves is None
    assert client.post("/api/peaks/edit", json={**revision, "action": "delete", "peak_id": 1}).status_code == 409
    assert len(state.annotation.peak_list.peaks) == 1


def test_bounded_history_preserves_audit_and_negative_polarity_mass(editing_client, monkeypatch):
    client, state = editing_client
    monkeypatch.setattr(peak_editing, "HISTORY_LIMIT", 2)
    state.annotation = replace(state.annotation, polarity="Negative")
    for formula in ("C", "CH", "CH2"):
        assert _edit(client, peak_id=1, formula=formula).status_code == 200
    context = client.get("/api/peaks/edit-state").json()
    assert context["undo_count"] == 2 and context["audit_count"] == 3
    assert len(state.peak_edit_session.history._undo) == 2
    exact = formula_mass("CH2")
    assert state.annotation.peak_list.peaks[0].mass_error_ppm == pytest.approx((12 - exact) / exact * 1e6)
    for _ in range(2):
        assert client.post("/api/peaks/undo", json=_revision(client)).status_code == 200
    assert client.post("/api/peaks/undo", json=_revision(client)).status_code == 400
    assert state.annotation.peak_list.peaks[0].formula == "C"
    monkeypatch.setattr(peak_editing, "AUDIT_LIMIT", 5)
    assert _edit(client, peak_id=1, ion_label="overflow").status_code == 400
    assert len(state.peak_edit_session.audit) == 5


def test_nonfinite_numbers_rejected_before_mutation(editing_client):
    client, state = editing_client
    body = {**_revision(client), "action": "add", "mass": float("inf")}
    response = client.post("/api/peaks/edit", content=json.dumps(body), headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert len(state.annotation.peak_list.peaks) == 1
