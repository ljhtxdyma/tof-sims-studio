"""API tests for the targeted one-click ion report (server/ion_report_api.py)."""
from __future__ import annotations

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
def depth_client(tmp_path, monkeypatch):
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
    response = client.post("/api/ion-report", json=payload)
    assert response.status_code == 200, response.text
    jobs = client.app.state.bundle.jobs
    job_id = response.json()["job_id"]
    jobs.wait(job_id, timeout=60)
    return jobs.get(job_id)


class TestIonReportValidation:
    def test_empty_ion_list_rejected(self, depth_client):
        assert depth_client.post("/api/ion-report", json={"ions": []}).status_code == 422

    def test_too_many_ions_rejected(self, depth_client):
        ions = [{"label": f"i{n}", "lo": 1.0, "hi": 2.0} for n in range(33)]
        response = depth_client.post("/api/ion-report", json={"ions": ions})
        assert response.status_code == 400

    def test_invalid_formula_rejected(self, depth_client):
        response = depth_client.post("/api/ion-report", json={"ions": [{"formula": "!!"}]})
        assert response.status_code == 400

    def test_invalid_half_width_rejected(self, depth_client):
        response = depth_client.post(
            "/api/ion-report", json={"ions": [{"mass": 51.0}], "half_width": 0.0})
        assert response.status_code == 400

    def test_window_bounds_checked(self, depth_client):
        response = depth_client.post(
            "/api/ion-report", json={"ions": [{"label": "A", "lo": 52.0, "hi": 51.0}]})
        assert response.status_code == 400


class TestIonReportJob:
    def test_windowed_report_succeeds_and_publishes_files(self, depth_client):
        job = _run_job(depth_client, {"ions": [
            {"label": "signal", "lo": 50.75, "hi": 51.25},
            {"label": "neighbor", "lo": 53.75, "hi": 54.25},
        ]})
        assert job["status"] == "succeeded", job.get("error")
        result = job["result"]
        assert result["stale"] is False
        assert result["n_cycles"] == 2
        totals = {ion["label"]: ion["total_counts"] for ion in result["ions"]}
        assert totals == {"signal": 6, "neighbor": 9}

        for url in (result["pptx_url"], result["zip_url"]):
            response = depth_client.get(url)
            assert response.status_code == 200, url
            assert len(response.content) > 1000

        latest = depth_client.get("/api/ion-report/latest")
        assert latest.status_code == 200
        assert latest.json()["zip_url"] == result["zip_url"]

    def test_formula_entry_resolves_mass_window(self, depth_client):
        job = _run_job(depth_client, {"ions": [{"formula": "Cr"}]})
        assert job["status"] == "succeeded", job.get("error")
        ion = job["result"]["ions"][0]
        assert ion["label"] == "Cr"
        # Cr exact mass 51.94: the 51.0/54.0 synthetic events fall outside ±0.25 Da.
        assert ion["total_counts"] == 0
        assert job["result"]["warnings"]
