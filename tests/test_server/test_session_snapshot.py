"""Session reads and guarded submissions stay bound to the displayed dataset."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


def _state(*, annotated=False):
    state = ServerState()
    metadata = DatasetMetadata.from_phi_raw({})
    metadata.source_path = "sample.raw"
    state.dataset = SpectrumDataset(
        metadata=metadata, mass_axis=np.array([1., 2., 3.]),
        spectra_cube=np.array([[[[1., 2., 3.]]]]),
    )
    state.generation = 4
    if annotated:
        state.annotation = SimpleNamespace(
            mass_axis=np.array([1.1, 2.1, 3.1]), intensity=np.array([4., 5., 6.]),
            peaks=[{"mass": 2.1, "intensity": 5.}],
            calibration={"status": "applied"}, polarity="Positive",
        )
    return state


def _expected(state):
    return {
        "expected_session_id": state.session_id,
        "expected_generation": state.generation,
        "expected_source_path": state.dataset.metadata.source_path,
    }


@pytest.mark.parametrize("annotated", [False, True])
def test_snapshot_reports_current_scientific_values_without_starting_jobs(annotated):
    state = _state(annotated=annotated)
    with TestClient(create_app(state=state)) as client:
        response = client.get("/api/session")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["session_id"] == payload["dataset"]["session_id"] == state.session_id
        assert payload["generation"] == payload["dataset"]["generation"] == 4
        assert payload["dataset"]["source_path"] == "sample.raw"
        assert payload["spectrum"]["mass"] == ([1.1, 2.1, 3.1] if annotated else [1., 2., 3.])
        assert payload["spectrum"]["total_counts"] == (15. if annotated else 6.)
        if annotated:
            assert payload["annotation"]["generation"] == 4
            assert payload["annotation"]["peaks"] == [{"mass": 2.1, "intensity": 5.}]
            assert payload["annotation"]["total_counts"] == 15.
        else:
            assert payload["annotation"] is None
        assert client.app.state.bundle.jobs.list() == []
        assert state.generation == 4
        assert state._derived_sequence == 0
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("unsupported", [False, True])
def test_empty_or_unsupported_snapshot_has_explicit_nulls_without_calculation(monkeypatch, unsupported):
    state = _state(annotated=True) if unsupported else ServerState()
    if unsupported:
        state.analysis_supported = False

    def unexpected(*args, **kwargs):
        pytest.fail("An empty or unsupported dataset must not compute a spectrum or annotation")

    monkeypatch.setattr(state, "spectrum", unexpected)
    monkeypatch.setattr("tof_sims_studio.server.peak_edit_api.peak_payload", unexpected)
    with TestClient(create_app(state=state)) as client:
        payload = client.get("/api/session").json()
        assert payload["spectrum"] is None
        assert payload["annotation"] is None
        assert (payload["dataset"] is not None) is unsupported
        assert payload["session_id"] == state.session_id


@pytest.mark.parametrize("change", ["generation", "annotation", "dataset", "summary", "source"])
def test_snapshot_rejects_concurrent_changes_without_holding_lock_during_spectrum(monkeypatch, change):
    state = _state(annotated=True)
    started, release, changed = Event(), Event(), Event()
    original = state.spectrum

    def paused_spectrum():
        result = original()
        started.set()
        assert release.wait(5)
        return result

    def mutate():
        with state.lock:
            if change == "generation":
                state.invalidate_derived()
            elif change == "annotation":
                state.set_annotation(None)  # Legacy helper does not increment generation.
            elif change == "dataset":
                state.dataset = _state().dataset
            elif change == "summary":
                state.streamed_summary = object()
            else:
                state.dataset.metadata.source_path = "other.raw"
            changed.set()

    monkeypatch.setattr(state, "spectrum", paused_spectrum)
    with TestClient(create_app(state=state)) as client, ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(client.get, "/api/session")
        try:
            assert started.wait(5)
            mutation = pool.submit(mutate)
            assert changed.wait(2), "Spectrum computation blocked the state lock"
            mutation.result(timeout=5)
        finally:
            release.set()
        response = future.result(timeout=5)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "stale_session"
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("endpoint", ["/api/annotate", "/api/report"])
@pytest.mark.parametrize("mismatch", ["session", "generation", "source", "empty"])
def test_stale_submissions_do_not_reserve_or_start_work(monkeypatch, endpoint, mismatch):
    state = _state(annotated=True)
    expected = _expected(state)
    if mismatch == "session":
        replacement = _state(annotated=True)
        assert replacement.generation == state.generation
        assert replacement.session_id != state.session_id
        state = replacement
    elif mismatch == "generation":
        expected["expected_generation"] -= 1
    elif mismatch == "source":
        expected["expected_source_path"] = "other.raw"
    else:
        state.clear()
    app = create_app(state=state)

    def unexpected(*args, **kwargs):
        pytest.fail("Stale requests must be rejected before job submission")

    monkeypatch.setattr(app.state.bundle.jobs, "submit", unexpected)
    before = (state.generation, state.dataset, state.annotation, state._derived_sequence,
              dict(state._derived_tokens))
    with TestClient(app) as client:
        response = client.post(endpoint, json=expected)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "stale_session"
        assert (state.generation, state.dataset, state.annotation, state._derived_sequence,
                state._derived_tokens) == before


@pytest.mark.parametrize("endpoint", ["/api/annotate", "/api/report"])
@pytest.mark.parametrize("guarded", [False, True])
def test_matching_and_legacy_submissions_still_reserve_once(monkeypatch, endpoint, guarded):
    state = _state()
    app = create_app(state=state)
    queued = []

    def submit(kind, function, **kwargs):
        queued.append(kind)
        return "queued-job"

    monkeypatch.setattr(app.state.bundle.jobs, "submit", submit)
    with TestClient(app) as client:
        response = client.post(endpoint, json=_expected(state) if guarded else {})
        assert response.status_code == 200, response.text
        assert response.json() == {"job_id": "queued-job"}
        assert queued == [endpoint.rsplit("/", 1)[-1]]
        assert state._derived_sequence == 1


def test_report_without_body_remains_compatible(monkeypatch):
    app = create_app(state=_state())
    monkeypatch.setattr(app.state.bundle.jobs, "submit", lambda *a, **k: "queued-job")
    with TestClient(app) as client:
        assert client.post("/api/report").status_code == 200


@pytest.mark.parametrize("endpoint", ["/api/annotate", "/api/report"])
@pytest.mark.parametrize("field,value", [
    ("expected_session_id", "old-session"), ("expected_generation", 0),
    ("expected_source_path", "sample.raw"), ("expected_generation", True),
    ("expected_peak_revision", "peak-revision"),
    ("expected_peak_revision", None),
])
def test_partial_or_invalid_identity_is_rejected_before_reservation(endpoint, field, value):
    app = create_app(state=_state())
    with TestClient(app) as client:
        response = client.post(endpoint, json={field: value})
        assert response.status_code == 422, response.text
        assert response.headers["cache-control"] == "no-store"
        assert app.state.bundle.state._derived_sequence == 0
        assert app.state.bundle.jobs.list() == []


@pytest.mark.parametrize("endpoint", ["/api/annotate", "/api/report"])
def test_same_generation_peak_edits_reject_old_revision_before_reservation(monkeypatch, endpoint):
    state = _state(annotated=True)
    peaks = PeakList()
    peaks.add_manual_peak(2.1, intensity=5.)
    state.annotation.peak_list = peaks
    app = create_app(state=state)
    submitted = []
    monkeypatch.setattr(app.state.bundle.jobs, "submit", lambda *args, **kwargs: submitted.append(args))
    with TestClient(app) as client:
        original = client.get("/api/session").json()["annotation"]["edit_state"]
        expected = {**_expected(state), "expected_peak_revision": original["revision"]}
        response = client.post("/api/peaks/edit", json={
            "generation": original["generation"], "revision": original["revision"],
            "action": "update", "peak_id": 1, "ion_label": "later edit",
        })
        assert response.status_code == 200, response.text
        current = response.json()["edit_state"]
        assert current["generation"] == original["generation"]
        assert current["revision"] != original["revision"]
        sequence = state._derived_sequence
        response = client.post(endpoint, json=expected)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "stale_session"
        assert state._derived_sequence == sequence
        assert state._derived_tokens == {}
        assert state.peak_edit_session.revision == current["revision"]
        assert state.annotation.peak_list.peaks[0].ion_label == "later edit"
        assert submitted == []
        expected["expected_peak_revision"] = current["revision"]
        response = client.post(endpoint, json=expected)
        assert response.status_code == 200, response.text
        assert len(submitted) == 1
        assert state._derived_sequence == sequence + 1


def test_missing_peak_session_rejection_does_not_create_state():
    state = _state(annotated=True)
    state.annotation.peak_list = PeakList()
    with TestClient(create_app(state=state)) as client:
        response = client.post("/api/report", json={
            **_expected(state), "expected_peak_revision": "expired-revision",
        })
        assert response.status_code == 409
        assert state.peak_edit_session is None
        assert state._derived_sequence == 0


@pytest.mark.parametrize("endpoint", ["/api/annotate", "/api/report"])
@pytest.mark.parametrize("explicit_null", [False, True])
@pytest.mark.parametrize("edit_state", ["missing", "current", "obsolete"])
def test_explicit_null_peak_revision_checks_absence_while_omitted_is_compatible(
    monkeypatch, endpoint, explicit_null, edit_state,
):
    from tof_sims_studio.server.peak_edit_api import peak_edit_state

    state = _state(annotated=True)
    state.annotation.peak_list = PeakList()
    if edit_state != "missing":
        with state.lock:
            peak_edit_state(state)
        if edit_state == "obsolete":
            state.annotation.peak_list = PeakList()
    prior_edits = state.peak_edit_session
    expected = _expected(state)
    if explicit_null:
        expected["expected_peak_revision"] = None
    app = create_app(state=state)
    submitted = []

    def submit(*args, **kwargs):
        submitted.append(args)
        return "queued-job"

    monkeypatch.setattr(app.state.bundle.jobs, "submit", submit)
    with TestClient(app) as client:
        response = client.post(endpoint, json=expected)
        rejected = explicit_null and edit_state == "current"
        assert response.status_code == (409 if rejected else 200), response.text
        assert state._derived_sequence == (0 if rejected else 1)
        assert len(submitted) == (0 if rejected else 1)
        assert state.peak_edit_session is prior_edits
        if rejected:
            assert response.json()["detail"]["code"] == "stale_session"


def test_open_job_result_and_dataset_share_server_session(monkeypatch, tmp_path):
    state = ServerState()
    loaded = _state().dataset
    raw = tmp_path / "fixture.raw"
    raw.write_bytes(b"synthetic fixture; reader is stubbed")
    loaded.metadata.source_path = str(raw)
    monkeypatch.setattr(state, "_load", lambda *args: (loaded, "dense", ""))
    with TestClient(create_app(state=state)) as client:
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        client.app.state.bundle.jobs.wait(job_id, timeout=5)
        result = client.get(f"/api/jobs/{job_id}").json()["result"]
        info = client.get("/api/dataset").json()
        assert result["session_id"] == info["session_id"] == state.session_id
        assert result["generation"] == info["generation"] == 1


@pytest.mark.parametrize("path", ["/api", "/api/missing", "/api/spectrum", "/api/jobs/missing/events"])
def test_api_error_responses_are_not_cacheable(path):
    with TestClient(create_app()) as client:
        response = client.get(path)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"


def test_origin_guard_and_uncaught_errors_are_not_cacheable(monkeypatch):
    app = create_app()

    def error():
        raise RuntimeError("deliberately injected failure")

    monkeypatch.setattr(app.state.bundle.state, "dataset_info", error)
    with TestClient(app, raise_server_exceptions=False) as client:
        denied = client.post("/api/open", json={"path": "sample.raw"},
                             headers={"origin": "https://untrusted.invalid"})
        assert denied.status_code == 403
        assert denied.headers["cache-control"] == "no-store"
        failed = client.get("/api/dataset")
        assert failed.status_code == 500
        assert failed.text == "Internal Server Error"
        assert failed.headers["cache-control"] == "no-store"


def test_sse_preserves_streaming_headers_and_disables_cache():
    app = create_app()
    with TestClient(app) as client:
        job_id = app.state.bundle.jobs.submit("probe", lambda progress, cancel: {"ok": True})
        app.state.bundle.jobs.wait(job_id, timeout=5)
        response = client.get(f"/api/jobs/{job_id}/events")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-accel-buffering"] == "no"
        assert '"event": "succeeded"' in response.text
