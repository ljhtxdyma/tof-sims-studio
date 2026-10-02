"""Actual dense algorithms and adversarial job publication through the Web API."""
from threading import Event

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def workspace():
    state, jobs = ServerState(), JobManager(max_workers=2)
    cube = np.array([[[[8, 1, 1], [7, 2, 1]], [[1, 8, 1], [2, 7, 1]]],
                     [[[2, 1, 8], [1, 2, 7]], [[8, 1, 2], [7, 2, 1]]]], dtype=float)
    state.dataset = SpectrumDataset(
        metadata=DatasetMetadata(source_path="synthetic.imzML", instrument="synthetic", polarity="Positive",
                                 pixel_size_um=1.0, image_shape=(2, 2), mass_range_amu=(1., 3.),
                                 n_cycles=2, is_depth_profile=False, raw_metadata={}),
        spectra_cube=cube, mass_axis=np.array([1., 2., 3.]),
    )
    app = create_app(state=state, jobs=jobs)
    # Tests also run while the parent is integrating the app factory.
    if not any(route.path == "/api/multivariate" for route in app.routes):
        from tof_sims_studio.server.multivariate_api import install_multivariate_routes
        install_multivariate_routes(app, app.state.bundle)
    with TestClient(app) as client:
        yield client, state, jobs


def submit(client, **changes):
    body = {"generation": 0, "algorithm": "pca", "count": 2, "cycle": 0, **changes}
    response = client.post("/api/multivariate", json=body)
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


@pytest.mark.parametrize("algorithm", ["pca", "kmeans", "mcr"])
def test_actual_algorithms_publish_images_audit_and_preserve_source(workspace, algorithm):
    client, state, jobs = workspace
    original = state.dataset.spectra_cube.copy()
    context = client.get("/api/multivariate/context").json()
    assert context["supported"] and context["n_cycles"] == 2
    job_id = submit(client, algorithm=algorithm, cycle=1)
    jobs.wait(job_id, timeout=20)
    job = jobs.get(job_id)
    assert job["status"] == "succeeded", job["error"]
    payload = client.get("/api/multivariate/latest").json()
    assert payload["result_id"] == job["result"]["result_id"]
    assert payload["generation"] == state.generation == 0
    assert payload["parameters"]["cycle"] == 1
    assert payload["parameters"]["count"] == 2
    assert payload["provenance"] and payload["created_at"]
    assert len(payload["images"]) == 2
    assert all(len(image["counts"]) == 4 for image in payload["images"])
    assert all(np.isfinite(image["counts"]).all() for image in payload["images"])
    if algorithm == "kmeans":
        assert np.array(payload["images"][0]["counts"]).sum() > 0
        np.testing.assert_equal(np.sum([item["counts"] for item in payload["images"]], axis=0), 1)
    if algorithm == "pca":
        assert min(payload["images"][0]["counts"]) < 0 < max(payload["images"][0]["counts"])
    np.testing.assert_array_equal(state.dataset.spectra_cube, original)


@pytest.mark.parametrize("body,status", [
    ({"generation": 1}, 409), ({"algorithm": "unknown"}, 422),
    ({"count": 0}, 422), ({"count": 11}, 422), ({"count": True}, 422),
    ({"count": 2.5}, 422), ({"count": 4}, 400), ({"cycle": 2}, 400),
])
def test_invalid_submission_does_not_reserve_or_queue(workspace, body, status):
    client, state, jobs = workspace
    result = client.post("/api/multivariate", json={"generation": 0, "count": 2, **body})
    assert result.status_code == status, result.text
    assert jobs.list() == [] and state._derived_tokens == {}


def test_streamed_dataset_is_explicitly_unsupported_and_unchanged(workspace):
    client, state, jobs = workspace
    state.dataset.spectra_cube = None
    state.dataset.metadata.is_depth_profile = True
    assert client.get("/api/multivariate/context").json()["reason"] == "dense_required"
    response = client.post("/api/multivariate", json={"generation": 0})
    assert response.status_code == 409 and "streamed" in response.text
    assert state.dataset.spectra_cube is None and state.generation == 0 and jobs.list() == []


@pytest.mark.parametrize("replacement", ["cancel", "newer", "clear", "calibrate"])
def test_inflight_results_cannot_publish_after_cancellation_or_replacement(workspace, monkeypatch, replacement):
    client, state, jobs = workspace
    import tof_sims_studio.server.multivariate_api as module
    real = module.run_multivariate
    started, release = Event(), Event()
    calls = 0

    def blocked(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "run_multivariate", blocked)
    old = submit(client)
    try:
        assert started.wait(5)
        if replacement == "cancel":
            assert client.post(f"/api/jobs/{old}/cancel").status_code == 200
        elif replacement == "newer":
            newer = submit(client, algorithm="kmeans")
            jobs.wait(newer, timeout=10)
            assert jobs.get(newer)["status"] == "succeeded"
        elif replacement == "clear":
            state.clear()
        else:
            state.invalidate_derived()
    finally:
        release.set()
    jobs.wait(old, timeout=10)
    assert jobs.get(old)["status"] == "cancelled"
    response = client.get("/api/multivariate/latest")
    if replacement == "newer":
        assert response.json()["algorithm"] == "kmeans"
    else:
        assert response.status_code == 404


def test_failed_new_attempt_preserves_latest_success_then_calibration_hides_it(workspace):
    client, state, jobs = workspace
    first = submit(client)
    jobs.wait(first, timeout=10)
    previous = client.get("/api/multivariate/latest").json()
    state.dataset.spectra_cube[0, 0, 0, 0] = np.nan
    second = submit(client)
    jobs.wait(second, timeout=10)
    assert jobs.get(second)["status"] == "failed"
    assert client.get("/api/multivariate/latest").json() == previous
    state.invalidate_derived()
    assert client.get("/api/multivariate/latest").status_code == 404
