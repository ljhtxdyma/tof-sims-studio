"""Sub-spectrum job lifetimes, exact export identity and untouched source data."""
import csv
import gc
import io
from threading import Event
from types import SimpleNamespace
from weakref import ref

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState
from tof_sims_studio.server.subspectra_api import install_subspectra_routes


@pytest.fixture
def workspace():
    state, jobs = ServerState(), JobManager(max_workers=2)
    axis = np.arange(1., 21.)
    cube = np.arange(1, 161).reshape(2, 2, 2, 20)
    metadata = DatasetMetadata("synthetic.imzML", "test", "Positive", 1., (2, 2),
                               (1., 20.), 2, False, {})
    state.dataset = SpectrumDataset(metadata, axis, cube)
    app = create_app(state=state, jobs=jobs)
    if not any(route.path == "/api/subspectra/derive" for route in app.routes):
        install_subspectra_routes(app, app.state.bundle)
    with TestClient(app) as client:
        yield client, state, jobs


def submit(client, **changes):
    response = client.post("/api/subspectra/derive", json={"generation": 0, **changes})
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


def finished(client, jobs, **changes):
    job_id = submit(client, **changes)
    jobs.wait(job_id, timeout=10)
    job = jobs.get(job_id)
    assert job["status"] == "succeeded", job["error"]
    return job["result"]["result_id"]


def test_full_csv_differs_from_display_decimation_and_audit_explains_source(workspace):
    client, state, jobs = workspace
    source = state.dataset.spectra_cube.copy()
    result_id = finished(client, jobs, source="dense", cycle=1, aggregation="mean")
    result = client.get("/api/subspectra/latest", params={"result_id": result_id, "max_points": 2}).json()
    assert result["decimated"] and len(result["mass"]) <= 4 and result["n_points"] == 20
    assert result["unit"] == "counts_per_pixel_cycle"
    response = client.get("/api/subspectra/export.csv", params={"result_id": result_id})
    assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert len(rows) == 21 and rows[0] == ["m_z", "counts_per_pixel_cycle"]
    expected = source[1].mean(axis=(0, 1))
    np.testing.assert_array_equal([float(row[1]) for row in rows[1:]], expected)
    audit = client.get("/api/subspectra/audit.json", params={"result_id": result_id}).json()
    assert audit["result_id"] == result_id and "mass" not in audit
    assert audit["provenance"]["axis_kind"] == "original_mass_axis"
    assert audit["parameters"]["cycle"] == 1
    assert audit["evidence"]["selected_counts"] == float(source[1].sum())
    assert state.annotation is None and state.peak_edit_session is None and state.generation == 0
    np.testing.assert_array_equal(state.dataset.spectra_cube, source)


def test_context_distinguishes_annotation_and_dense_axes(workspace):
    client, state, _jobs = workspace
    state.annotation = SimpleNamespace(mass_axis=np.arange(101., 121.), intensity=np.ones(20))
    result = client.get("/api/subspectra/context").json()
    assert result["display"]["mass_range"] == [101., 120.]
    assert result["dense"]["mass_range"] == [1., 20.]
    assert result["dense"]["n_cycles"] == 2 and result["dense"]["image_shape"] == [2, 2]


@pytest.mark.parametrize("body,status", [
    ({"generation": 1}, 409), ({"generation": True}, 422), ({"source": "x"}, 422),
    ({"cycle": True}, 422), ({"source": "dense", "cycle": 2}, 400),
    ({"source": "dense", "roi": {"x0": 5, "x1": 8, "y0": 0, "y1": 2}}, 400),
    ({"mass_range": [1, 1.1]}, 400), ({"aggregation": "mean"}, 400),
    ({"mass_range": [True, 2]}, 422), ({"mass_range": ["1", 2]}, 422),
    ({"unexpected": 1}, 422),
])
def test_invalid_submissions_do_not_queue_or_reserve(workspace, body, status):
    client, state, jobs = workspace
    response = client.post("/api/subspectra/derive", json={"generation": 0, **body})
    assert response.status_code == status, response.text
    assert not jobs.list() and not state._derived_tokens


@pytest.mark.parametrize("endpoint", ["latest", "export.csv", "audit.json"])
def test_exact_id_rejects_replaced_results_and_calibration_invalidates_all_reads(workspace, endpoint):
    client, state, jobs = workspace
    old = finished(client, jobs)
    new = finished(client, jobs, mass_range=[2, 4])
    assert old != new
    assert client.get(f"/api/subspectra/{endpoint}", params={"result_id": old}).status_code == 409
    assert client.get(f"/api/subspectra/{endpoint}", params={"result_id": new}).status_code == 200
    state.invalidate_derived()
    assert client.get(f"/api/subspectra/{endpoint}", params={"result_id": new}).status_code == 404


@pytest.mark.parametrize("endpoint", ["export.csv", "audit.json"])
def test_download_requires_exact_result_identifier(workspace, endpoint):
    client, _state, jobs = workspace
    finished(client, jobs)
    assert client.get(f"/api/subspectra/{endpoint}").status_code == 422


@pytest.mark.parametrize("replacement", ["cancel", "newer", "clear", "calibrate", "annotation", "dataset"])
def test_late_work_cannot_publish_after_changed_intent_or_source(workspace, monkeypatch, replacement):
    client, state, jobs = workspace
    import tof_sims_studio.server.subspectra_api as module
    real = module.derive_subspectrum
    started, release = Event(), Event()
    calls = 0

    def blocked(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "derive_subspectrum", blocked)
    old = submit(client)
    try:
        assert started.wait(5)
        if replacement == "newer":
            new = finished(client, jobs, mass_range=[2., 4.])
        elif replacement == "cancel":
            client.post(f"/api/jobs/{old}/cancel")
        elif replacement == "clear":
            state.clear()
        elif replacement == "calibrate":
            state.invalidate_derived()
        elif replacement == "annotation":
            state.set_annotation(SimpleNamespace(mass_axis=np.arange(101., 121.), intensity=np.ones(20)))
        else:
            ds = state.dataset
            state.dataset = SpectrumDataset(ds.metadata, ds.mass_axis.copy(), ds.spectra_cube.copy())
    finally:
        release.set()
    jobs.wait(old, timeout=10)
    assert jobs.get(old)["status"] == "cancelled"
    response = client.get("/api/subspectra/latest")
    if replacement == "newer":
        assert response.json()["result_id"] == new
    else:
        assert response.status_code == 404


def test_annotation_identity_change_hides_completed_result_without_generation_change(workspace):
    client, state, jobs = workspace
    result_id = finished(client, jobs)
    state.set_annotation(SimpleNamespace(mass_axis=np.arange(101., 121.), intensity=np.ones(20)))
    assert state.generation == 0
    assert client.get("/api/subspectra/export.csv", params={"result_id": result_id}).status_code == 404


def test_completed_result_does_not_retain_cleared_dataset_cube(workspace):
    client, state, jobs = workspace
    # The fixture generator retains its original local cube until teardown.
    state.dataset.spectra_cube = state.dataset.spectra_cube.copy()
    dataset_ref, cube_ref = ref(state.dataset), ref(state.dataset.spectra_cube)
    finished(client, jobs)
    state.clear()
    gc.collect()
    assert dataset_ref() is None and cube_ref() is None
    assert client.get("/api/subspectra/latest").status_code == 404


def test_collected_annotation_is_not_confused_with_initially_absent_annotation(workspace):
    from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation

    client, state, jobs = workspace
    state.annotation = InteractiveAnnotation(np.arange(101., 121.), np.ones(20), [], {}, "Positive")
    annotation_ref = ref(state.annotation)
    result_id = finished(client, jobs)
    state.set_annotation(None)
    gc.collect()
    assert annotation_ref() is None and state.generation == 0
    assert client.get("/api/subspectra/latest", params={"result_id": result_id}).status_code == 404


def test_failed_new_job_does_not_destroy_the_previous_success(workspace, monkeypatch):
    client, _state, jobs = workspace
    result_id = finished(client, jobs)

    def fail(*args, **kwargs):
        raise ValueError("controlled failure")

    monkeypatch.setattr("tof_sims_studio.server.subspectra_api.derive_subspectrum", fail)
    job_id = submit(client)
    jobs.wait(job_id, timeout=10)
    assert jobs.get(job_id)["status"] == "failed"
    assert client.get("/api/subspectra/latest").json()["result_id"] == result_id


def test_cancelled_new_intent_does_not_revive_older_running_request(workspace, monkeypatch):
    client, _state, jobs = workspace
    import tof_sims_studio.server.subspectra_api as module
    real = module.derive_subspectrum
    first_started, second_started, release = Event(), Event(), Event()
    calls = 0

    def blocked(*args, **kwargs):
        nonlocal calls
        calls += 1
        (first_started if calls == 1 else second_started).set()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "derive_subspectrum", blocked)
    old = submit(client)
    try:
        assert first_started.wait(5)
        new = submit(client, mass_range=[2., 4.])
        assert second_started.wait(5)
        assert client.post(f"/api/jobs/{new}/cancel").status_code == 200
    finally:
        release.set()
    jobs.wait(old, timeout=10)
    jobs.wait(new, timeout=10)
    assert jobs.get(old)["status"] == jobs.get(new)["status"] == "cancelled"
    assert client.get("/api/subspectra/latest").status_code == 404


def test_streamed_display_crop_remains_available_with_explicit_dense_rejection(workspace):
    client, state, jobs = workspace
    state.dataset.spectra_cube = None
    state.streamed_summary = SimpleNamespace(mass_axis=np.arange(1., 21.), intensity=np.arange(20.))
    context = client.get("/api/subspectra/context").json()
    assert context["display"]["supported"] and not context["dense"]["supported"]
    result_id = finished(client, jobs, mass_range=[3., 6.])
    result = client.get("/api/subspectra/latest", params={"result_id": result_id}).json()
    assert result["intensity"] == [2., 3., 4., 5.]
    assert client.post("/api/subspectra/derive", json={"generation": 0, "source": "dense"}).status_code == 400
