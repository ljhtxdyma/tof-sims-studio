"""API tests for the FastAPI application (server/app.py)."""
from __future__ import annotations

import struct

import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.config import HEADER_SIZE
from tof_sims_studio.core.data_model import MassCalibration


def _write_single_cycle_raw(path, masses):
    header = "\n".join(
        [
            "Acquire Type=Spectrum",
            "Polarity=Positive",
            "Cycles=1",
            "Raster Resolution=256",
            "SystemEx=nanoTOF3+",
            "Start Mass (amu)=0.0",
            "End Mass (amu)=4.0",
            "MassCalSlopeInUSecPerSqrtAMU=1.0",
            "MassCalInterceptInUSec=0.0",
            "Ion Species=Bi",
        ]
    ).encode("ascii")
    header = header + b"\x00" * (HEADER_SIZE - len(header))
    calibration = MassCalibration.from_phi(1.0, 0.0, 1.0)
    records = bytearray()
    for index, mass in enumerate(masses):
        tick = int(calibration.mass_to_time_ticks(mass))
        time_word = (0x20 << 26) | (tick & 0x03FF_FFFF)
        pixel_word = (index % 4) | ((index % 3) << 11)
        records.extend(struct.pack("<II", time_word, pixel_word))
    path.write_bytes(header + bytes(records))
    return path


@pytest.fixture
def client():
    from tof_sims_studio.server.app import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def _wait_job(client: TestClient, job_id: str, timeout_s: float = 30.0) -> dict:
    import time

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise TimeoutError(f"job {job_id} still running")


class TestStaticAndSystem:
    def test_index_served_at_root(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert "html" in response.headers["content-type"]

    def test_unknown_api_route_404(self, client):
        assert client.get("/api/nope").status_code == 404


class TestOpenDatasetFlow:
    def test_open_returns_job_then_dataset_info(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "api.raw", [1.0, 2.0, 2.0, 3.0])
        response = client.post("/api/open", json={"path": str(raw)})
        assert response.status_code == 200
        job_id = response.json()["job_id"]

        job = _wait_job(client, job_id)
        assert job["status"] == "succeeded", job["error"]
        info = job["result"]
        assert info["name"] == "api.raw"
        assert info["load_mode"] == "dense"
        assert info["polarity"] == "Positive"

        dataset = client.get("/api/dataset").json()
        assert dataset["name"] == "api.raw"

    def test_open_missing_file_fails_job(self, client, tmp_path):
        job_id = client.post(
            "/api/open", json={"path": str(tmp_path / "missing.raw")}
        ).json()["job_id"]
        job = _wait_job(client, job_id)
        assert job["status"] == "failed"
        assert "missing.raw" in job["error"]

    def test_spectrum_available_after_open(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "s.raw", [1.0, 2.0, 2.0, 3.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        assert _wait_job(client, job_id)["status"] == "succeeded"

        payload = client.get("/api/spectrum").json()
        assert payload is not None
        assert len(payload["mass"]) == len(payload["intensity"])
        assert max(payload["intensity"]) > 0

    def test_spectrum_window_params(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "w.raw", [1.0, 2.0, 2.0, 3.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)

        payload = client.get("/api/spectrum", params={"x0": 0.0, "x1": 1.5, "max_points": 64}).json()
        assert payload["mass"][-1] <= 1.5 + 1e-9
        assert len(payload["mass"]) <= 128

    def test_spectrum_404_when_no_dataset(self, client):
        assert client.get("/api/spectrum").status_code == 404


class TestAnnotateFlow:
    def test_annotate_populates_peaks_and_calibration(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "a.raw", [1.0, 2.0, 2.0, 3.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)

        response = client.post("/api/annotate", json={})
        assert response.status_code == 200
        job = _wait_job(client, response.json()["job_id"], timeout_s=120)
        assert job["status"] == "succeeded", job["error"]

        peaks_payload = client.get("/api/peaks").json()
        assert "peaks" in peaks_payload
        assert "calibration" in peaks_payload
        assert peaks_payload["polarity"] == "Positive"
        assert isinstance(peaks_payload["peaks"], list)

    def test_annotate_without_dataset_rejected(self, client):
        # Rejected immediately with 409 rather than as a failed job.
        assert client.post("/api/annotate", json={}).status_code == 409


class TestJobEndpoints:
    def test_unknown_job_404(self, client):
        assert client.get("/api/jobs/deadbeef").status_code == 404

    def test_cancel_unknown_job_404(self, client):
        assert client.post("/api/jobs/deadbeef/cancel").status_code == 404

    def test_events_stream_for_completed_job(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "e.raw", [1.0, 2.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)

        with client.stream("GET", f"/api/jobs/{job_id}/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            body = "".join(response.iter_text())
        assert "succeeded" in body
        assert "data: " in body


class TestFsBrowse:
    def test_list_directory_contents(self, client, tmp_path):
        (tmp_path / "sub").mkdir()
        (tmp_path / "a.raw").write_bytes(b"x")
        (tmp_path / "b.txt").write_text("y")

        payload = client.get("/api/fs", params={"path": str(tmp_path)}).json()
        assert payload["path"] == str(tmp_path)
        assert payload["parent"] is not None
        assert [d["name"] for d in payload["dirs"]] == ["sub"]
        names = {f["name"]: f for f in payload["files"]}
        assert set(names) == {"a.raw", "b.txt"}
        assert names["a.raw"]["supported"] is True
        assert names["b.txt"]["supported"] is False

    def test_missing_directory_404(self, client, tmp_path):
        assert client.get("/api/fs", params={"path": str(tmp_path / "nope")}).status_code == 404

    def test_file_request_400(self, client, tmp_path):
        target = tmp_path / "f.raw"
        target.write_bytes(b"x")
        assert client.get("/api/fs", params={"path": str(target)}).status_code == 400


class TestIonImage:
    def _open(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "i.raw", [1.0, 2.0, 2.0, 3.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)
        return raw

    def test_tic_image(self, client, tmp_path):
        self._open(client, tmp_path)
        payload = client.get("/api/ion-image", params={"mode": "tic"}).json()
        assert payload["width"] == 256 and payload["height"] == 256
        assert len(payload["counts"]) == 256 * 256
        assert payload["stats"]["sum"] > 0
        assert payload["pixel_size_um"] > 0

    def test_window_image(self, client, tmp_path):
        self._open(client, tmp_path)
        payload = client.get(
            "/api/ion-image", params={"mass": 2.0, "lo": 1.8, "hi": 2.2}
        ).json()
        assert payload["stats"]["sum"] > 0

    def test_no_dataset_404(self, client):
        assert client.get("/api/ion-image", params={"mode": "tic"}).status_code == 404


class TestDepthEndpoints:
    def test_depth_without_dataset_404(self, client):
        assert client.post("/api/depth", json={}).status_code == 404

    def test_depth_rejects_non_depth_dataset(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "plain.raw", [1.0, 2.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)
        assert client.post("/api/depth", json={}).status_code == 409

    def test_depth_curve_requires_summary_404(self, client):
        assert client.get("/api/depth/curve", params={"mass": 69.0}).status_code == 404


class TestVolumeEndpoint:
    def test_volume_without_dataset_404(self, client):
        response = client.post("/api/volume", json={"mass": 69.0})
        assert response.status_code == 404

    def test_volume_rejects_non_depth(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "plain.raw", [1.0, 2.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)
        assert client.post("/api/volume", json={"mass": 2.0}).status_code == 409


class TestSystemEndpoints:
    def test_capabilities_matrix(self, client):
        payload = client.get("/api/capabilities").json()
        ids = [c["capability_id"] for c in payload["capabilities"]]
        assert "ingest.phi_raw" in ids
        assert "profile.depth" in ids

    def test_plugins_health(self, client):
        payload = client.get("/api/plugins").json()
        assert isinstance(payload["plugins"], list)


class TestReportEndpoint:
    def test_report_without_dataset_404(self, client):
        assert client.post("/api/report", json={}).status_code == 404

    def test_latest_report_initially_404(self, client):
        assert client.get("/api/report/latest").status_code == 404


class TestShutdownEndpoint:
    def test_shutdown_acknowledges_then_process_flag_set(self, client, monkeypatch):
        """The endpoint must answer before the process exit timer fires."""
        import tof_sims_studio.server.app as app_module

        exited: list[float] = []
        monkeypatch.setattr(app_module, "_request_process_exit", exited.append)
        response = client.post("/api/shutdown")
        assert response.status_code == 200
        assert response.json()["status"] == "stopping"
        assert exited and exited[0] > 0  # delayed exit, not immediate


class TestDepthWindowCurves:
    def test_rejects_non_depth_dataset(self, client, tmp_path):
        raw = _write_single_cycle_raw(tmp_path / "plain.raw", [1.0, 2.0])
        job_id = client.post("/api/open", json={"path": str(raw)}).json()["job_id"]
        _wait_job(client, job_id)
        response = client.post(
            "/api/depth/curves",
            json={"windows": [{"label": "a", "lo": 0.9, "hi": 1.1}]},
        )
        assert response.status_code == 409

    def test_validation_errors(self, client):
        assert client.post("/api/depth/curves", json={"windows": []}).status_code == 404

class TestLlmEndpoints:
    def test_status_reports_reachability(self, client):
        payload = client.get("/api/llm/status").json()
        assert "server_running" in payload
        assert isinstance(payload["models"], list)

    def test_suggest_without_description_400(self, client):
        assert client.post("/api/llm/suggest", json={"description": ""}).status_code == 400
