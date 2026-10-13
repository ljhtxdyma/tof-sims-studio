"""API tests for the interactive cube-render tuner (server/cube_render_api.py)."""
from __future__ import annotations

import json
import struct

import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import DatasetMetadata, MassCalibration, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


def _write_depth_raw(path):
    header = "\n".join([
        "AcquisitionType: Phased Profile", "NoFrames: 2", "NoSputCycles: 2",
        "FramesPerCycle: 1", "Acquire Type=Phased Profile", "Polarity=Positive",
        "Cycles=2", "Raster Resolution=4", "SystemEx=nanoTOF3+",
        "Start Mass (amu)=0.0", "End Mass (amu)=2000.0",
        "MassCalSlopeInUSecPerSqrtAMU=1.0", "MassCalInterceptInUSec=0.0",
        "Ion Species=Bi", "SputterInterval: 15",
    ]).encode("ascii")
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    ticks = [int(calibration.mass_to_time_ticks(m)) for m in [51., 54.]]
    marker = b"Length_(s):15"
    marker += b" " * ((8 - len(marker) % 8) % 8)
    records = bytearray()
    for a, b in [(2, 3), (4, 6)]:
        for tick in [ticks[0]] * a + [ticks[1]] * b:
            records.extend(struct.pack("<II", (0x20 << 26) | tick, 0))
        records.extend(struct.pack("<II", 0x20 << 26, 0x40000000))
        records.extend(marker)
    path.write_bytes(header.ljust(HEADER_SIZE, b"\x00") + records)
    return path


@pytest.fixture
def tuner_client(tmp_path, monkeypatch):
    monkeypatch.setattr("tof_sims_studio.server.app._REPORTS_DIR", tmp_path / "reports")
    (tmp_path / "reports").mkdir()
    raw = _write_depth_raw(tmp_path / "depth.raw")
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({
        "Acquire Type": "Phased Profile", "Cycles": "2", "Polarity": "Positive",
    }))
    state.dataset.metadata.source_path = str(raw)
    with TestClient(create_app(state=state)) as client:
        yield client


def _run_job(client: TestClient, payload: dict) -> dict:
    response = client.post("/api/cube-render", json=payload)
    assert response.status_code == 200, response.text
    jobs = client.app.state.bundle.jobs
    job_id = response.json()["job_id"]
    jobs.wait(job_id, timeout=60)
    return jobs.get(job_id)


def _ion(**overrides):
    return {"ion": {"label": "signal", "lo": 50.75, "hi": 51.25}, **overrides}


class TestCubeRenderDefaults:
    def test_defaults_and_ranges(self, tuner_client):
        response = tuner_client.get("/api/cube-render/defaults")
        assert response.status_code == 200
        payload = response.json()
        assert payload["params"]["gamma"] == pytest.approx(0.55)
        assert payload["params"]["smooth_xy"] is None
        assert payload["ranges"]["gamma"] == [0.2, 2.0]
        assert payload["preview_supersample"] < 1.0
        assert payload["export_supersample"] > 1.0


class TestCubeRenderValidation:
    def test_out_of_range_param_rejected(self, tuner_client):
        response = tuner_client.post(
            "/api/cube-render", json=_ion(params={"gamma": 99.0}))
        assert response.status_code == 400

    def test_unknown_param_rejected(self, tuner_client):
        response = tuner_client.post(
            "/api/cube-render", json=_ion(params={"brightness": 1.0}))
        assert response.status_code == 400

    def test_bad_quality_rejected(self, tuner_client):
        response = tuner_client.post("/api/cube-render", json=_ion(quality="ultra"))
        assert response.status_code == 400

    def test_bad_color_rejected(self, tuner_client):
        response = tuner_client.post("/api/cube-render", json=_ion(color="not-a-color"))
        assert response.status_code == 400

    def test_ion_needs_window_or_target(self, tuner_client):
        response = tuner_client.post("/api/cube-render", json={"ion": {"label": "x"}})
        assert response.status_code == 400


class TestCubeRenderJob:
    def test_preview_succeeds_and_volume_caches(self, tuner_client):
        first = _run_job(tuner_client, _ion())
        assert first["status"] == "succeeded", first.get("error")
        result = first["result"]
        assert result["stale"] is False
        assert result["label"] == "signal"
        assert result["total_counts"] == 6
        assert result["mode"] == "volume"
        assert result["volume_cached"] is False
        assert result["render_ms"] >= 0
        assert result["png_url"].startswith("/reports/_cube_preview/")

        response = tuner_client.get(result["png_url"])
        assert response.status_code == 200
        assert response.content[:4] == b"\x89PNG"

        second = _run_job(tuner_client, _ion(params={"gamma": 1.2}))
        assert second["status"] == "succeeded", second.get("error")
        assert second["result"]["volume_cached"] is True
        assert second["result"]["params"]["gamma"] == pytest.approx(1.2)
        assert second["result"]["params"]["tau_target"] == pytest.approx(8.0)

        latest = tuner_client.get("/api/cube-render/latest")
        assert latest.status_code == 200
        assert latest.json()["png_url"] == second["result"]["png_url"]

    def test_export_writes_png_and_params_sidecar(self, tuner_client, tmp_path):
        job = _run_job(tuner_client, _ion(quality="export", params={"elevation": 40.0},
                                          color="#e33a35"))
        assert job["status"] == "succeeded", job.get("error")
        result = job["result"]
        assert "/reports/cube_export/" in result["png_url"]
        assert result["params"]["elevation"] == pytest.approx(40.0)
        assert result["params"]["supersample"] == pytest.approx(1.5)

        export_dir = tmp_path / "reports" / "cube_export"
        pngs = list(export_dir.glob("cube_*.png"))
        sidecars = list(export_dir.glob("cube_*.json"))
        assert len(pngs) == 1 and len(sidecars) == 1
        sidecar = json.loads(sidecars[0].read_text(encoding="utf-8"))
        assert sidecar["label"] == "signal"
        assert sidecar["window"] == [50.75, 51.25]
        assert sidecar["color"] == "#e33a35"
        assert sidecar["params"]["elevation"] == pytest.approx(40.0)
        assert sidecar["total_counts"] == 6

    def test_empty_window_renders_without_crash(self, tuner_client):
        job = _run_job(tuner_client, {"ion": {"label": "void", "lo": 60.0, "hi": 60.5}})
        assert job["status"] == "succeeded", job.get("error")
        assert job["result"]["total_counts"] == 0
        assert job["result"]["mode"] == "points"
