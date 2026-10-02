"""Displayed calibrated windows must select the corresponding original ions."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.fixture(params=["manual", "automatic"])
def calibrated_client(request):
    state = ServerState()
    state.dataset = SpectrumDataset(
        metadata=DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile", "Cycles": "2"}),
        mass_axis=np.array([1., 2., 3., 4.]),
        spectra_cube=np.array([[[[3, 5, 7, 11]]]], dtype=np.uint32),
    )
    state.dataset.metadata.source_path = "sample.raw"
    state.annotation = SimpleNamespace(calibration={
        "status": "applied", "source": request.param,
        "sqrt_slope": 2., "sqrt_intercept": 0., "rms_residual_ppm": 0.,
    })
    with TestClient(create_app(state=state)) as client:
        yield client


def finish(client, path, body=None):
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    jobs = client.app.state.bundle.jobs
    job_id = response.json()["job_id"]
    jobs.wait(job_id, timeout=10)
    job = jobs.get(job_id)
    assert job["status"] == "succeeded", job
    return job["result"]


def test_dense_image_uses_source_window(calibrated_client):
    response = calibrated_client.get("/api/ion-image", params={"mass": 8, "lo": 7.9, "hi": 8.1})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["stats"]["sum"] == 5
    assert payload["source_window"] == pytest.approx([7.9 / 4, 8.1 / 4])
    assert payload["integration_method"] == "dense_histogram_bins"


def test_depth_preserves_display_and_source_windows(calibrated_client, monkeypatch):
    calls = []

    def summarize(path, windows, **kwargs):
        calls.append(windows)
        ions = np.array([1., 2., 2., 3.])
        return SimpleNamespace(
            labels=["peak"], counts_by_cycle={"peak": [np.count_nonzero(
                (ions >= windows[0][1]) & (ions <= windows[0][2]))]},
            tic_by_cycle=np.array([4]), sputter_interval_s=1.,
        )

    monkeypatch.setattr("tof_sims_studio.pipeline.depth_profile.summarize_depth_windows", summarize)
    finish(calibrated_client, "/api/depth/curves", {"windows": [{"label": "peak", "lo": 7.9, "hi": 8.1}]})
    payload = calibrated_client.get("/api/depth/window-curves").json()
    assert calls[0][0][1:] == pytest.approx([1.975, 2.025])
    assert payload["curves"]["peak"] == [3.]  # 2 events + explicit display offset
    assert payload["display_offset"] == 1
    assert payload["windows"]["peak"] == [7.9, 8.1]
    assert payload["source_windows"]["peak"] == pytest.approx([1.975, 2.025])


def test_volume_receives_exact_bounds_and_keeps_display_label(calibrated_client, monkeypatch):
    calls = []

    def build(path, mass, tolerance, **kwargs):
        calls.append(kwargs["mass_bounds"])
        return SimpleNamespace(mass=mass, tolerance=tolerance, volume=np.ones((1, 1, 1)),
                               cycle_indices=[0], tic_by_cycle=[4], segmentation={})

    monkeypatch.setattr("tof_sims_studio.pipeline.depth_profile.build_depth_ion_volume", build)
    finish(calibrated_client, "/api/volume", {"mass": 8, "lo": 7.9, "hi": 8.1})
    payload = calibrated_client.get("/api/volume-payload").json()
    assert calls[0] == pytest.approx([1.975, 2.025])
    assert payload["mass"] == 8
    assert payload["tolerance"] == pytest.approx(.1)
    assert payload["integration_method"] == "raw_events_inclusive"


@pytest.mark.parametrize("path,body", [
    ("/api/volume", {"mass": 8, "lo": 8.1, "hi": 7.9}),
    ("/api/volume", {"mass": 8, "tolerance": -1}),
    ("/api/depth/curves", {"windows": [{"label": "peak", "lo": 8.1, "hi": 7.9}]}),
])
def test_invalid_windows_are_not_silently_replaced(calibrated_client, path, body):
    assert calibrated_client.post(path, json=body).status_code == 400


def test_manual_report_uses_current_annotation_and_history(calibrated_client, monkeypatch):
    state = calibrated_client.app.state.bundle.state
    state.manual_calibration_active = True
    state.calibration_history = [{"operation": "manual_calibration_apply"}]
    calls = []

    def manual(path, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(status=SimpleNamespace(value="completed"),
                               package=SimpleNamespace(root=Path("manual #1"), report="report.html"),
                               warnings=[])

    def forbidden(*args, **kwargs):
        pytest.fail("manual report must not automatically recalibrate")

    monkeypatch.setattr("tof_sims_studio.pipeline.calibrated_report.run_calibrated_report", manual)
    monkeypatch.setattr("tof_sims_studio.pipeline.auto_analyze.run_auto_analysis", forbidden)
    result = finish(calibrated_client, "/api/report")
    assert calls[0]["annotation"] is not state.annotation
    assert calls[0]["annotation"] == state.annotation
    assert calls[0]["operation_history"] == state.calibration_history
    assert calls[0]["operation_history"][0] is not state.calibration_history[0]
    assert "%23" in result["report_url"]
