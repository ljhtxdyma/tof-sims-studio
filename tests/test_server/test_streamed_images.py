"""Full-cycle image jobs have bounded, versioned results and independent lifetimes."""
import gc
import hashlib
from pathlib import Path
import struct
from threading import Event
from types import SimpleNamespace
from weakref import ref

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import DatasetMetadata, MassCalibration, SpectrumDataset
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState


@pytest.fixture(params=["depth", "surface", "dense"])
def workspace(tmp_path, request):
    path = tmp_path / "images.raw"
    acquisition = "Phased Profile" if request.param == "depth" else "Spectrum"
    cycles = 2 if request.param == "depth" else 1
    header = "\n".join([
        f"Acquire Type={acquisition}", "Polarity=Positive", f"Cycles={cycles}", "Raster Resolution=4",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
    ]).encode()
    calibration = MassCalibration.from_phi(1., 0., 1.)
    events = b"".join(struct.pack("<II", (0x20 << 26) | int(calibration.mass_to_time_ticks(m)), x)
                      for m, x in [(27., 0), (69., 1), (27., 0), (69., 1)])
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + events)
    metadata = DatasetMetadata.from_phi_raw(PhiRawReader().read_header(path))
    metadata.source_path = str(path)
    state, jobs = ServerState(), JobManager(max_workers=2)
    state.dataset = (PhiRawReader().read(path) if request.param == "dense"
                     else SpectrumDataset(metadata, np.array([27., 69.]), None))
    state.streamed_summary = SimpleNamespace()
    with TestClient(create_app(state, jobs)) as client:
        yield client, state, jobs


def submit(client, **changes):
    response = client.post("/api/images", json={"generation": 0,
                           "windows": [{"label": "Al", "lo": 26.5, "hi": 27.5}], **changes})
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


def finished(client, jobs, **changes):
    job_id = submit(client, **changes)
    jobs.wait(job_id, timeout=10)
    job = jobs.get(job_id)
    assert job["status"] == "succeeded", job
    return job["result"]["result_id"]


def test_single_rgb_and_tic_in_one_full_cycle_result(workspace):
    client, state, jobs = workspace
    result_id = finished(client, jobs, windows=[
        {"label": "R", "lo": 26.5, "hi": 27.5},
        {"label": "G", "lo": 68.5, "hi": 69.5},
        {"label": "B", "lo": 100., "hi": 101.},
    ])
    payload = client.get(f"/api/images/{result_id}").json()
    assert payload["generation"] == 0 and payload["result_id"] == result_id
    expected_cycles = [0, 1] if state.dataset.metadata.is_depth_profile else [0]
    assert payload["provenance"]["cycle_indices"] == expected_cycles
    assert payload["provenance"]["sampled"] is False
    for label, count in [("R", 2), ("G", 2), ("B", 0)]:
        image = payload["images"][label]
        assert image["width"] == image["height"] == 4
        assert sum(image["counts"]) == image["stats"]["sum"] == count
        assert all(type(value) is int for value in image["counts"])
    assert payload["tic"]["stats"]["sum"] == 4


@pytest.mark.parametrize("body,status", [
    ({"generation": 1}, 409), ({"generation": True}, 422),
    ({"include_tic": "yes"}, 422), ({"windows": [], "include_tic": False}, 400),
    ({"windows": [{"label": "A", "lo": 3., "hi": 2.}]}, 400),
    ({"windows": [{"label": "A", "lo": True, "hi": 2.}]}, 422),
    ({"windows": [{"label": "A", "lo": 1., "hi": 2.}] * 2}, 400),
    ({"windows": [{"label": str(i), "lo": 1., "hi": 2.} for i in range(9)]}, 422),
    ({"unexpected": True}, 422),
])
def test_invalid_requests_do_not_queue(workspace, body, status):
    client, _state, jobs = workspace
    response = client.post("/api/images", json={"generation": 0, **body})
    assert response.status_code == status, response.text
    assert jobs.list() == []


def test_cache_reuses_same_exact_windows_but_retains_distinct_results(workspace, monkeypatch):
    client, _state, jobs = workspace
    import tof_sims_studio.server.image_api as module
    real = module.integrate_depth_images
    calls = []

    def record(*args, **kwargs):
        calls.append(args[1])
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "integrate_depth_images", record)
    first = finished(client, jobs)
    again = finished(client, jobs)
    different = finished(client, jobs, windows=[{"label": "Al", "lo": 68.5, "hi": 69.5}])
    assert first == again and different != first and len(calls) == 2
    assert client.get(f"/api/images/{first}").json()["images"]["Al"]["counts"][0] == 2
    assert client.get(f"/api/images/{different}").json()["images"]["Al"]["counts"][1] == 2


def test_sibling_jobs_do_not_cancel_each_other(workspace, monkeypatch):
    client, _state, jobs = workspace
    import tof_sims_studio.server.image_api as module
    real = module.integrate_depth_images
    started, release = Event(), Event()
    calls = 0

    def blocked(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "integrate_depth_images", blocked)
    first = submit(client)
    try:
        assert started.wait(5)
        second_id = finished(client, jobs, windows=[])
    finally:
        release.set()
    jobs.wait(first, timeout=10)
    assert jobs.get(first)["status"] == "succeeded"
    first_id = jobs.get(first)["result"]["result_id"]
    assert client.get(f"/api/images/{first_id}").status_code == 200
    assert client.get(f"/api/images/{second_id}").status_code == 200


@pytest.mark.parametrize("change", [
    "cancel", "clear", "generation", "annotation", "revision", "calibration", "source", "processed",
])
def test_cancel_or_changed_scientific_context_prevents_late_publication(workspace, monkeypatch, change):
    client, state, jobs = workspace
    state.annotation = SimpleNamespace(calibration={"status": "not_applied"})
    state.peak_edit_session = SimpleNamespace(revision="first")
    import tof_sims_studio.server.image_api as module
    real = module.integrate_depth_images
    started, release = Event(), Event()

    def blocked(*args, **kwargs):
        # Complete the calculation but pause before its final publication gate.
        result = real(*args, **kwargs)
        started.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(module, "integrate_depth_images", blocked)
    job_id = submit(client)
    try:
        assert started.wait(5)
        if change == "cancel":
            client.post(f"/api/jobs/{job_id}/cancel")
        elif change == "clear":
            state.clear()
        elif change == "generation":
            state.invalidate_derived()
        elif change == "annotation":
            state.annotation = SimpleNamespace(calibration={"status": "not_applied"})
        elif change == "revision":
            state.peak_edit_session.revision = "second"
        elif change == "source":
            state.dataset.metadata.source_path = "other.raw"
        elif change == "processed":
            state.dataset.raw_event_compatible = False
        else:
            state.annotation.calibration.update(status="applied", sqrt_slope=2., sqrt_intercept=0.)
    finally:
        release.set()
    jobs.wait(job_id, timeout=10)
    assert jobs.get(job_id)["status"] == "cancelled"
    assert jobs.get(job_id)["result"] is None


@pytest.mark.parametrize("change", ["clear", "revision", "calibration"])
def test_stale_cached_results_cannot_be_read(workspace, change):
    client, state, jobs = workspace
    state.annotation = SimpleNamespace(calibration={"status": "not_applied"})
    state.peak_edit_session = SimpleNamespace(revision="first")
    result_id = finished(client, jobs)
    if change == "clear":
        state.clear()
    elif change == "revision":
        state.peak_edit_session.revision = "second"
    else:
        state.annotation.calibration.update(status="applied", sqrt_slope=2., sqrt_intercept=0.)
    assert client.get(f"/api/images/{result_id}").status_code == 404


@pytest.mark.parametrize("bound", ["count", "bytes"])
def test_bounded_cache_evicts_old_results(workspace, monkeypatch, bound):
    client, _state, jobs = workspace
    import tof_sims_studio.server.image_api as module
    monkeypatch.setattr(module, "MAX_CACHED_RESULTS", 2 if bound == "count" else 100)
    # Each result has one 4x4 uint64 window and one TIC image, i.e. 256 bytes.
    monkeypatch.setattr(module, "MAX_CACHED_BYTES", 512 if bound == "bytes" else 1_000_000)
    ids = [finished(client, jobs, windows=[{"label": f"Al{i}", "lo": 26.5, "hi": 27.5}])
           for i in range(3)]
    assert client.get(f"/api/images/{ids[0]}").status_code == 404
    assert all(client.get(f"/api/images/{result_id}").status_code == 200 for result_id in ids[1:])


def test_completed_results_do_not_retain_dataset(workspace):
    client, state, jobs = workspace
    dataset = ref(state.dataset)
    result_id = finished(client, jobs)
    state.clear()
    gc.collect()
    assert dataset() is None
    assert client.get(f"/api/images/{result_id}").status_code == 404


def test_source_change_during_json_encoding_is_rejected(workspace, monkeypatch):
    client, state, jobs = workspace
    result_id = finished(client, jobs)
    import tof_sims_studio.server.app as module
    real = module.jsonify

    def changed(value):
        result = real(value)
        if isinstance(value, str) and value == result_id:
            state.clear()
        return result

    monkeypatch.setattr(module, "jsonify", changed)
    # image_api captures jsonify at installation; recursive conversion calls
    # through app.jsonify and therefore triggers the injected context change.
    response = client.get(f"/api/images/{result_id}")
    assert response.status_code == 409


def test_uint64_counts_above_uint32_survive_json_exactly(workspace, monkeypatch):
    client, _state, jobs = workspace
    import tof_sims_studio.server.image_api as module
    real = module.integrate_depth_images
    value = 2**32 + 17

    def large(*args, **kwargs):
        result = real(*args, **kwargs)
        result["images"]["Al"]["counts"][0] = value
        result["images"]["Al"]["stats"]["sum"] = value
        return result

    monkeypatch.setattr(module, "integrate_depth_images", large)
    result_id = finished(client, jobs)
    image = client.get(f"/api/images/{result_id}").json()["images"]["Al"]
    assert type(image["counts"][0]) is int and image["counts"][0] == value
    assert image["stats"]["sum"] == value


@pytest.mark.parametrize("manual", [False, True])
def test_projection_uses_automatic_and_manual_calibration_snapshot(workspace, manual):
    from tof_sims_studio.pipeline.report_volume import compose_mass_calibration

    client, state, jobs = workspace
    calibration = {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": 0.}
    factor = 4.
    if manual:
        calibration = compose_mass_calibration(
            calibration, {"status": "applied", "sqrt_slope": .75, "sqrt_intercept": 0.},
        )
        factor = 2.25
    state.annotation = SimpleNamespace(calibration=calibration)
    result_id = finished(client, jobs, windows=[{"label": "Al", "lo": 26.5 * factor,
                                               "hi": 27.5 * factor}])
    payload = client.get(f"/api/images/{result_id}").json()
    assert payload["images"]["Al"]["stats"]["sum"] == 2
    assert payload["provenance"]["integration"]["calibration"] == calibration
    np.testing.assert_allclose(payload["images"]["Al"]["source_window"], [26.5, 27.5])


@pytest.mark.parametrize("unsupported", ["processed", "legacy", "imzml"])
def test_exact_image_capability_never_reopens_processed_or_unsupported_sources(workspace, unsupported):
    client, state, jobs = workspace
    assert client.get("/api/dataset").json()["raw_image_supported"] is True
    result_id = finished(client, jobs)
    if unsupported == "processed":
        state.dataset.raw_event_compatible = False
    elif unsupported == "legacy":
        state.analysis_supported = False
    else:
        state.dataset.metadata.source_path = "example.imzML"
    assert client.get("/api/dataset").json()["raw_image_supported"] is False
    response = client.post("/api/images", json={"generation": 0, "include_tic": True})
    assert response.status_code == 409
    assert client.get(f"/api/images/{result_id}").status_code == 404


@pytest.mark.slow
def test_real_pmma_dense_raw_window_excludes_adjacent_histogram_counts(project_root, record_property):
    path = project_root / "Examples/data/20240814/TEST_010_Neg_#PMMA.raw"
    if not path.is_file():
        pytest.skip("PMMA reference RAW is not available")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    state, jobs = ServerState(), JobManager()
    info = state.open_dataset(path)
    assert info.load_mode == "dense" and info.raw_image_supported
    state.annotation = SimpleNamespace(calibration={
        "status": "applied", "sqrt_slope": 0.9991508124660091,
        "sqrt_intercept": 0.0001292913139561831,
    })
    with TestClient(create_app(state, jobs)) as client:
        result_id = finished(client, jobs, generation=info.generation, windows=[{
            "label": "PMMA85", "lo": 84.89426182829953, "hi": 85.17183250408615,
        }])
        image = client.get(f"/api/images/{result_id}").json()["images"]["PMMA85"]
        assert image["stats"]["sum"] == sum(image["counts"]) == 75_756
        np.testing.assert_allclose(image["source_window"], [85.03624142529682, 85.31428022295786])
        coarse = state.dataset.get_ion_image(85.03304716619284,
                                             mass_bounds=tuple(image["source_window"]))
        assert int(coarse.sum()) == 84_656
        assert np.count_nonzero(image["counts"]) == 47_888
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    record_property("raw_path", str(Path(path)))
    record_property("raw_sha256", before)
    record_property("exact_image_counts", 75_756)
    record_property("coarse_image_counts", 84_656)
