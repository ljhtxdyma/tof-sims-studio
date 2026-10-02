"""Late serialization and cancellation must not publish obsolete results."""
import base64
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def client():
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({
        "Acquire Type": "Phased Profile", "Cycles": "2",
    }))
    state.dataset.metadata.source_path = "sample.raw"
    with TestClient(create_app(state=state)) as client:
        yield client


def _volume():
    return SimpleNamespace(
        mass=1.0, tolerance=0.1, volume=np.ones((2, 2, 2), dtype=np.uint32),
        cycle_indices=[0, 1], tic_by_cycle=[4, 4], segmentation={},
    )


def _finish(client, endpoint, body):
    response = client.post(endpoint, json=body)
    assert response.status_code == 200, response.text
    jobs = client.app.state.bundle.jobs
    job_id = response.json()["job_id"]
    jobs.wait(job_id, timeout=5)
    return jobs.get(job_id)


def test_clear_during_volume_encoding_does_not_restore_old_volume(client, monkeypatch):
    state = client.app.state.bundle.state
    encode = base64.b64encode

    def clear_then_encode(data):
        state.clear()
        return encode(data)

    monkeypatch.setattr(base64, "b64encode", clear_then_encode)
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.depth_profile.build_depth_ion_volume",
        lambda *args, **kwargs: _volume(),
    )
    job = _finish(client, "/api/volume", {"mass": 1.0})
    assert job["status"] == "succeeded"
    assert job["result"] == {"stale": True}
    assert state.volume_payload is None


def test_clear_during_curve_conversion_does_not_restore_old_curves(client, monkeypatch):
    state = client.app.state.bundle.state

    class Count:
        def __float__(self):
            state.clear()
            return 3.0

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.depth_profile.summarize_depth_windows",
        lambda *args, **kwargs: SimpleNamespace(
            labels=["ion"], counts_by_cycle={"ion": [Count()]},
            tic_by_cycle=np.array([3]), sputter_interval_s=10.0,
        ),
    )
    job = _finish(client, "/api/depth/curves", {
        "windows": [{"label": "ion", "lo": 0.9, "hi": 1.1}],
    })
    assert job["status"] == "succeeded"
    assert job["result"] == {"stale": True}
    assert state.depth_window_curves is None


@pytest.mark.parametrize("kind", ["annotate", "depth", "depth-windows", "volume", "report"])
def test_cancellation_after_last_pipeline_checkpoint_keeps_previous_result(client, monkeypatch, kind):
    state = client.app.state.bundle.state
    jobs = client.app.state.bundle.jobs
    attribute, endpoint, body, target, result = {
        "annotate": ("annotation", "/api/annotate", {}, "peak_annotation.annotate_total_spectrum",
                     SimpleNamespace(peaks=[])),
        "depth": ("depth_summary", "/api/depth", {}, "depth_profile.summarize_depth_profile",
                  SimpleNamespace(tic_by_cycle=np.array([1]), sputter_interval_s=1.,
                                  segmentation={}, warnings=[])),
        "depth-windows": ("depth_window_curves", "/api/depth/curves",
                          {"windows": [{"label": "ion", "lo": .9, "hi": 1.1}]},
                          "depth_profile.summarize_depth_windows",
                          SimpleNamespace(labels=["ion"], counts_by_cycle={"ion": [1]},
                                          tic_by_cycle=np.array([1]), sputter_interval_s=1.)),
        "volume": ("volume_payload", "/api/volume", {"mass": 1.},
                   "depth_profile.build_depth_ion_volume", _volume()),
        "report": ("report", "/api/report", {}, "auto_analyze.run_auto_analysis",
                   SimpleNamespace(status=SimpleNamespace(value="completed"),
                                   package=SimpleNamespace(root=Path("package"),
                                                           report="report.html"), warnings=[])),
    }[kind]
    previous = {} if kind == "depth-windows" else object()
    setattr(state, attribute, previous)

    def cancel_before_return(*args, **kwargs):
        job = next(job for job in jobs.list() if job["kind"] == kind)
        jobs.cancel(job["id"])
        return result

    monkeypatch.setattr(f"tof_sims_studio.pipeline.{target}", cancel_before_return)
    job = _finish(client, endpoint, body)
    assert job["status"] == "cancelled"
    assert getattr(state, attribute) is previous
