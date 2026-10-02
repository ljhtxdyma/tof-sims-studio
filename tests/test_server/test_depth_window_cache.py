"""Integration-window identity must survive the HTTP cache boundary."""
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def depth_client(monkeypatch):
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({
        "Acquire Type": "Phased Profile", "Cycles": "2",
    }))
    state.dataset.metadata.source_path = "sample.raw"
    calls = []

    def summarize(path, windows, *, progress_cb):
        calls.append(windows)
        # Distinct event populations for two windows with the same species name.
        masses = [np.array([1.0, 1.0, 2.0]), np.array([1.0, 2.0, 2.0])]
        return SimpleNamespace(
            labels=[label for label, _, _ in windows],
            counts_by_cycle={
                label: np.array([np.count_nonzero((m >= lo) & (m <= hi)) for m in masses])
                for label, lo, hi in windows
            },
            tic_by_cycle=np.array([3, 3]), sputter_interval_s=10.0,
        )

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.depth_profile.summarize_depth_windows", summarize,
    )
    with TestClient(create_app(state=state)) as client:
        yield client, calls


def request_curves(client, windows):
    response = client.post("/api/depth/curves", json={"windows": windows})
    assert response.status_code == 200, response.text
    payload = response.json()
    if "job_id" in payload:
        jobs = client.app.state.bundle.jobs
        jobs.wait(payload["job_id"], timeout=5)
        assert jobs.get(payload["job_id"])["status"] == "succeeded"
        payload = client.get("/api/depth/window-curves").json()
    return payload


def test_same_label_with_changed_bounds_recomputes_counts(depth_client):
    client, calls = depth_client
    first = request_curves(client, [{"label": "ion", "lo": 0.9, "hi": 1.1}])
    second = request_curves(client, [{"label": "ion", "lo": 1.9, "hi": 2.1}])
    assert first["curves"]["ion"] == [3.0, 2.0]
    assert second["curves"]["ion"] == [2.0, 3.0]
    assert len(calls) == 2
    assert second["windows"] == {"ion": [1.9, 2.1]}


def test_identical_windows_reuse_cache(depth_client):
    client, calls = depth_client
    windows = [{"label": "ion", "lo": 0.9, "hi": 1.1}]
    first = request_curves(client, windows)
    assert request_curves(client, windows) == first
    assert len(calls) == 1


def test_subset_reuses_only_matching_window_bounds(depth_client):
    client, calls = depth_client
    windows = [
        {"label": "one", "lo": 0.9, "hi": 1.1},
        {"label": "two", "lo": 1.9, "hi": 2.1},
    ]
    request_curves(client, windows)
    assert request_curves(client, windows[1:])["curves"]["two"] == [2.0, 3.0]
    assert len(calls) == 1
    changed = [{"label": "two", "lo": 0.9, "hi": 1.1}]
    assert request_curves(client, changed)["curves"]["two"] == [3.0, 2.0]
    assert len(calls) == 2


@pytest.mark.parametrize("windows", [
    [{"label": "ion", "lo": 1.1, "hi": 0.9}],
    [{"label": "ion", "lo": 1.0, "hi": 1.0}],
    [{"label": "ion", "lo": "NaN", "hi": 1.1}],
    [{"label": "ion", "lo": 0.9, "hi": "Infinity"}],
    [{"label": "ion", "lo": 0.9, "hi": 1.1},
     {"label": "ion", "lo": 1.9, "hi": 2.1}],
])
def test_invalid_or_ambiguous_windows_do_not_start_jobs(depth_client, windows):
    client, calls = depth_client
    response = client.post("/api/depth/curves", json={"windows": windows})
    assert response.status_code == 400
    assert calls == []
    assert client.app.state.bundle.jobs.list() == []
