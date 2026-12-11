"""Read a standard imzML pair through the real HTTP job and image workflow."""
from __future__ import annotations

import importlib.util
import time
import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from tof_sims_studio.server.app import create_app

# Loaded by path: ``tests`` is not a package, so importing it by name only
# works while the repository root happens to be on sys.path.
_HELPER = Path(__file__).resolve().parents[1] / "test_imzml_standard.py"
_SPEC = importlib.util.spec_from_file_location("standard_imzml_fixture", _HELPER)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"Cannot load standard imzML fixture helper: {_HELPER}")
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
write_standard_imzml = _MODULE.write_standard_imzml


def _wait(client, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed", "cancelled"}:
            return job
        time.sleep(.01)
    raise AssertionError("Small imzML open did not finish within five seconds")


def test_fresh_server_process_registers_imzml_after_raw_qc_import(tmp_path):
    path, _ = write_standard_imzml(tmp_path)
    # Importing the fixture above registers ImzMLReader in pytest's process.
    # A real server starts without that accidental assistance.
    script = """
import sys
from pathlib import Path
from tof_sims_studio.server.app import create_app
app = create_app()
info = app.state.bundle.state.open_dataset(Path(sys.argv[1]))
assert info.polarity == 'Negative', info
assert info.image_shape == [2, 2], info
from tof_sims_studio.core.io.registry import get_readers, register_reader
class PluginReader:
    pass
register_reader(PluginReader)
register_reader(PluginReader)
readers = get_readers()
assert len(readers) == len(set(readers))
assert PluginReader in readers
assert get_readers() == readers
"""
    result = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True,
                            text=True, timeout=30, env={**os.environ, "NUMBA_DISABLE_JIT": "1"})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def loaded_imzml(tmp_path):
    path, _ = write_standard_imzml(tmp_path)
    with TestClient(create_app()) as client:
        response = client.post("/api/open", json={"path": str(path)})
        job = _wait(client, response.json()["job_id"])
        assert job["status"] == "succeeded", job
        yield client, path


def test_standard_imzml_spectrum_tic_and_window_share_counts_and_coordinates(loaded_imzml):
    client, _ = loaded_imzml
    info = client.get("/api/dataset").json()
    assert info["polarity"] == "Negative"
    assert info["image_shape"] == [2, 2]
    spectrum = client.get("/api/spectrum").json()
    assert spectrum["mass"] == [10, 20, 30]
    assert spectrum["intensity"] == pytest.approx([3.25, 5.5, 7.75])
    assert spectrum["total_counts"] == pytest.approx(16.5)
    tic = client.get("/api/ion-image", params={"mode": "tic"}).json()
    assert tic["counts"] == pytest.approx([4.5, 0, 0, 12])
    assert tic["stats"]["sum"] == spectrum["total_counts"]
    window = client.get("/api/ion-image", params={"mass": 20, "lo": 19, "hi": 21}).json()
    assert window["counts"] == pytest.approx([1.5, 0, 0, 4])
    assert window["stats"]["sum"] == spectrum["intensity"][1]
    assert window["generation"] == info["generation"]
    zoom = client.get("/api/spectrum", params={"x0": 19, "x1": 21, "max_points": 2}).json()
    assert zoom["total_counts"] == spectrum["total_counts"]
    assert zoom["window_counts"] == window["stats"]["sum"]


def test_damaged_open_preserves_prior_dataset_then_valid_retry_recovers(loaded_imzml, tmp_path):
    client, _ = loaded_imzml
    before = client.get("/api/dataset").json()
    broken_dir = tmp_path / "broken"
    broken_dir.mkdir()
    broken, _ = write_standard_imzml(broken_dir)
    broken.with_suffix(".ibd").write_bytes(b"truncated")
    job = _wait(client, client.post("/api/open", json={"path": str(broken)}).json()["job_id"])
    assert job["status"] == "failed"
    assert "Truncated" in job["error"]
    assert client.get("/api/dataset").json() == before
    assert client.get("/api/spectrum").json()["total_counts"] == 16.5
    repaired, _ = write_standard_imzml(broken_dir, values=[[1, 2, 3]], polarity="Positive")
    job = _wait(client, client.post("/api/open", json={"path": str(repaired)}).json()["job_id"])
    assert job["status"] == "succeeded", job
    info = client.get("/api/dataset").json()
    assert info["generation"] > before["generation"]
    assert info["polarity"] == "Positive"
    assert client.get("/api/spectrum").json()["total_counts"] == 6


@pytest.mark.parametrize("route,body", [("/api/annotate", {}), ("/api/report", {}),
                                       ("/api/depth", {}), ("/api/volume", {"mass": 20})])
def test_raw_only_science_is_rejected_before_enqueuing_imzml_job(loaded_imzml, route, body):
    client, _ = loaded_imzml
    before = client.get("/api/dataset").json()
    response = client.post(route, json=body)
    assert response.status_code == 409, response.text
    assert "job_id" not in response.json()
    assert client.get("/api/dataset").json() == before


@pytest.mark.parametrize("params", [{"cycle": -1, "mode": "tic"},
                                     {"cycle": 1, "mode": "tic"},
                                     {"mode": "invalid"},
                                     {"mass": "nan"},
                                     {"mass": 20, "lo": 21, "hi": 19}])
def test_invalid_image_queries_have_no_silent_pixel_or_window_fallback(loaded_imzml, params):
    client, _ = loaded_imzml
    response = client.get("/api/ion-image", params=params)
    assert response.status_code in {400, 422}, response.text
    assert client.get("/api/ion-image", params={"mode": "tic"}).json()["stats"]["sum"] == 16.5


@pytest.mark.parametrize("params", [{"x0": "nan"}, {"x1": "inf"},
                                     {"x0": 30, "x1": 10},
                                     {"max_points": 0}, {"max_points": -2}])
def test_invalid_spectrum_queries_are_errors_not_empty_scientific_results(loaded_imzml, params):
    client, _ = loaded_imzml
    response = client.get("/api/spectrum", params=params)
    assert response.status_code in {400, 422}, response.text
    assert client.get("/api/spectrum").json()["total_counts"] == 16.5
