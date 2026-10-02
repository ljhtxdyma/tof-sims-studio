"""Full-resolution tool requests and adversarial asynchronous publication."""
import gc
from threading import Event
from types import SimpleNamespace
from weakref import ref

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.pipeline import spectral_tools as pipeline
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def workspace(monkeypatch):
    state, jobs = ServerState(), JobManager(max_workers=2)
    state.dataset = SpectrumDataset(
        DatasetMetadata("synthetic.imzML", "synthetic", "Positive", 1., (1, 1), (1., 3.), 2, False, {}),
        np.array([1., 2., 3.]), np.array([[[[1., 2., 3.]]], [[[10., 20., 30.]]]]),
    )
    # Lifecycle tests intentionally use a missing-library fixture; actual CAS
    # decoding and scoring are covered in test_spectral_tools_pipeline.py.
    monkeypatch.setattr(pipeline, "reference_library_summary", lambda: {"available": False, "status": "missing"})
    app = create_app(state=state, jobs=jobs)
    if not any(route.path == "/api/spectral-tools/context" for route in app.routes):
        from tof_sims_studio.server.spectral_tools_api import install_spectral_tools_routes
        install_spectral_tools_routes(app, app.state.bundle)
    with TestClient(app) as client:
        yield client, state, jobs


def submit(client, **kwargs):
    response = client.post("/api/spectral-tools/compound", json={"generation": 0, **kwargs})
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


def test_formula_works_without_dataset_and_changes_no_state(workspace):
    client, state, jobs = workspace
    state.clear()
    context = client.get("/api/spectral-tools/context").json()
    assert not context["compound_supported"] and context["compound_reason"]["code"] == "dataset_missing"
    before = state.generation
    result = client.post("/api/spectral-tools/formula", json={"formula": "Ga"})
    assert result.status_code == 200 and result.json()["markers"]
    assert state.generation == before and state.dataset is None and jobs.list() == []


@pytest.mark.parametrize("body,code", [
    ({"formula": "Ga+"}, "formula_invalid"), ({"formula": "C0C"}, "formula_atom_count"),
    ({"formula": "C513"}, "formula_atom_count"), ({"formula": "Ga", "min_relative_intensity": 2}, "isotope_threshold"),
])
def test_formula_business_errors_have_codes(workspace, body, code):
    response = workspace[0].post("/api/spectral-tools/formula", json=body)
    assert response.status_code == 400 and response.json()["detail"]["code"] == code


def test_complete_dense_total_uses_all_cycles_and_keeps_dataset(workspace):
    client, state, jobs = workspace
    before = state.dataset.spectra_cube.copy()
    job = submit(client)
    jobs.wait(job, timeout=10)
    assert jobs.get(job)["status"] == "succeeded"
    result = client.get("/api/spectral-tools/compound/latest").json()
    assert result["status"] == "library_unavailable"
    assert result["source"]["total_counts"] == 66
    assert result["source"]["n_bins"] == 3
    assert result["source"]["kind"] == "dense_all_cycles"
    assert result["result_id"] == jobs.get(job)["result"]["result_id"]
    assert state.generation == 0 and state.annotation is None
    np.testing.assert_array_equal(state.dataset.spectra_cube, before)


def test_annotation_full_resolution_axis_wins_and_skipped_calibration_is_not_applied(workspace, monkeypatch):
    client, state, jobs = workspace
    axis = np.linspace(1., 100., 10_001)
    counts = np.arange(axis.size, dtype=float)
    annotation = SimpleNamespace(mass_axis=axis, intensity=counts, calibration={"status": "skipped"})
    state.annotation = annotation
    monkeypatch.setattr(state, "spectrum", lambda *_a, **_k: pytest.fail("display decimation must not be used"))
    job = submit(client)
    jobs.wait(job, timeout=10)
    result = client.get("/api/spectral-tools/compound/latest").json()
    assert result["source"]["n_bins"] == axis.size
    assert result["source"]["total_counts"] == counts.sum()
    assert result["source"]["kind"] == "annotation" and not result["source"]["calibrated"]
    assert state.annotation is annotation
    np.testing.assert_array_equal(annotation.mass_axis, axis)


def test_streamed_total_is_supported_without_dense_cube(workspace):
    client, state, jobs = workspace
    state.dataset.spectra_cube = None
    state.streamed_summary = SimpleNamespace(mass_axis=np.array([4., 5.]), intensity=np.array([7., 9.]))
    assert client.get("/api/spectral-tools/context").json()["compound_supported"]
    job = submit(client)
    jobs.wait(job, timeout=10)
    result = client.get("/api/spectral-tools/compound/latest").json()
    assert result["source"]["kind"] == "streamed_total" and result["source"]["total_counts"] == 16


def test_empty_annotation_does_not_mislabel_dense_source_as_calibrated(workspace):
    client, state, jobs = workspace
    state.annotation = SimpleNamespace(mass_axis=None, calibration={"status": "applied"})
    job = submit(client)
    jobs.wait(job, timeout=10)
    result = client.get("/api/spectral-tools/compound/latest").json()
    assert result["source"]["kind"] == "dense_all_cycles"
    assert result["source"]["total_counts"] == 66
    assert not result["source"]["calibrated"]


@pytest.mark.parametrize("mode,code,status", [
    ("generation", "spectrum_changed", 409), ("polarity", "polarity_unknown", 409),
    ("unsupported", "analysis_unsupported", 409), ("missing", "spectrum_missing", 409),
    ("top_n", "match_top_n", 400), ("tolerance", "match_tolerance", 400),
])
def test_invalid_requests_do_not_queue_or_reserve(workspace, mode, code, status):
    client, state, jobs = workspace
    body = {"generation": 0}
    if mode == "generation":
        body["generation"] = 5
    elif mode == "polarity":
        state.dataset.metadata.polarity = "Unknown"
    elif mode == "unsupported":
        state.analysis_supported = False
    elif mode == "missing":
        state.dataset.spectra_cube = None
    elif mode == "top_n":
        body["top_n"] = 21
    else:
        body["tolerance_da"] = -1
    result = client.post("/api/spectral-tools/compound", json=body)
    assert result.status_code == status and result.json()["detail"]["code"] == code
    assert state._derived_tokens == {} and jobs.list() == []


@pytest.mark.parametrize("body", [{"generation": True}, {"generation": 0, "top_n": True},
                                  {"generation": 0, "tolerance_da": True}, {"generation": 0, "extra": "x"}])
def test_strict_request_shapes(workspace, body):
    assert workspace[0].post("/api/spectral-tools/compound", json=body).status_code == 422


@pytest.mark.parametrize("replacement", ["cancel", "newer", "clear", "calibrate", "annotation", "dataset", "summary"])
def test_stale_or_cancelled_jobs_never_publish(workspace, monkeypatch, replacement):
    client, state, jobs = workspace
    import tof_sims_studio.server.spectral_tools_api as api
    real = api.run_compound_matching
    entered, release = Event(), Event()
    calls = 0

    def blocked(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(api, "run_compound_matching", blocked)
    old = submit(client)
    try:
        assert entered.wait(5)
        if replacement == "cancel":
            client.post(f"/api/jobs/{old}/cancel")
        elif replacement == "newer":
            new = submit(client)
            jobs.wait(new, timeout=10)
            assert jobs.get(new)["status"] == "succeeded"
        elif replacement == "clear":
            state.clear()
        elif replacement == "calibrate":
            state.invalidate_derived()
        elif replacement == "annotation":
            state.annotation = SimpleNamespace(mass_axis=np.array([1., 2.]), intensity=np.array([1., 1.]))
        elif replacement == "dataset":
            state.dataset = SpectrumDataset(state.dataset.metadata, state.dataset.mass_axis, state.dataset.spectra_cube)
        else:
            state.streamed_summary = SimpleNamespace()
    finally:
        release.set()
    jobs.wait(old, timeout=10)
    assert jobs.get(old)["status"] == "cancelled"
    latest = client.get("/api/spectral-tools/compound/latest")
    if replacement == "newer":
        assert latest.json()["result_id"] == jobs.get(new)["result"]["result_id"]
    else:
        assert latest.status_code == 404


def test_successful_result_hidden_after_annotation_identity_change(workspace):
    client, state, jobs = workspace
    job = submit(client)
    jobs.wait(job, timeout=10)
    assert client.get("/api/spectral-tools/compound/latest").status_code == 200
    state.annotation = SimpleNamespace()
    assert client.get("/api/spectral-tools/compound/latest").status_code == 404


def test_completed_result_does_not_retain_cleared_dataset_cube(workspace):
    client, state, jobs = workspace
    dataset_ref, cube_ref = ref(state.dataset), ref(state.dataset.spectra_cube)
    job = submit(client)
    jobs.wait(job, timeout=10)
    assert jobs.get(job)["status"] == "succeeded"
    state.clear()
    gc.collect()
    assert dataset_ref() is None and cube_ref() is None
    assert client.get("/api/spectral-tools/compound/latest").status_code == 404


def test_collected_annotation_is_not_confused_with_originally_absent_source(workspace):
    from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation

    client, state, jobs = workspace
    state.annotation = InteractiveAnnotation(np.array([1., 2.]), np.ones(2), [], {}, "Positive")
    annotation_ref, counts_ref = ref(state.annotation), ref(state.annotation.intensity)
    job = submit(client)
    jobs.wait(job, timeout=10)
    assert jobs.get(job)["status"] == "succeeded"
    state.set_annotation(None)
    gc.collect()
    assert annotation_ref() is None and counts_ref() is None
    assert state.generation == 0
    assert client.get("/api/spectral-tools/compound/latest").status_code == 404


def test_cancel_after_kernel_returns_cannot_publish(workspace, monkeypatch):
    client, state, jobs = workspace
    import tof_sims_studio.server.spectral_tools_api as api
    real = api.run_compound_matching
    computed, release = Event(), Event()

    def block_after_calculation(*args, **kwargs):
        payload = real(*args, **kwargs)
        computed.set()
        assert release.wait(10)
        return payload

    monkeypatch.setattr(api, "run_compound_matching", block_after_calculation)
    job = submit(client)
    try:
        assert computed.wait(5)
        client.post(f"/api/jobs/{job}/cancel")
    finally:
        release.set()
    jobs.wait(job, timeout=10)
    assert jobs.get(job)["status"] == "cancelled"
    assert client.get("/api/spectral-tools/compound/latest").status_code == 404
    assert state.generation == 0


def test_failed_new_job_keeps_previous_evidence_identified(workspace, monkeypatch):
    client, state, jobs = workspace
    import tof_sims_studio.server.spectral_tools_api as api
    first = submit(client)
    jobs.wait(first, timeout=10)
    previous = client.get("/api/spectral-tools/compound/latest").json()

    def fail(*_args, **_kwargs):
        raise RuntimeError("controlled reference library failure")

    monkeypatch.setattr(api, "run_compound_matching", fail)
    failed = submit(client)
    jobs.wait(failed, timeout=10)
    assert jobs.get(failed)["status"] == "failed"
    assert client.get("/api/spectral-tools/compound/latest").json() == previous
    state.invalidate_derived()
    assert client.get("/api/spectral-tools/compound/latest").status_code == 404
