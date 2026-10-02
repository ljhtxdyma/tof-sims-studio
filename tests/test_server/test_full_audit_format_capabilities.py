"""Keep Web operations within the scientific reader capabilities they implement."""
from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


def _state(suffix=".imzML", *, depth=False):
    state = ServerState()
    state.dataset = SpectrumDataset(
        metadata=DatasetMetadata(source_path="sample" + suffix, image_shape=(2, 2),
                                 n_cycles=2, is_depth_profile=depth, instrument="audit",
                                 polarity="Positive", pixel_size_um=1.0,
                                 mass_range_amu=(10.0, 20.0), raw_metadata={}),
        mass_axis=np.array([10.0, 20.0]),
        spectra_cube=np.arange(16, dtype=np.float32).reshape(2, 2, 2, 2),
    )
    return state


def test_imzml_keeps_spectrum_and_image_but_rejects_raw_jobs_before_submission():
    state = _state(depth=True)  # Spatial stacks must not be mistaken for PHI event cycles.
    with TestClient(create_app(state)) as client:
        info = client.get("/api/dataset").json()
        assert info["analysis_supported"] is True
        assert info["raw_analysis_supported"] is False
        assert client.get("/api/spectrum").status_code == 200
        image = client.get("/api/ion-image", params={"mode": "tic", "cycle": 1})
        assert image.status_code == 200
        for route, body in [
            ("annotate", {}), ("report", {}), ("depth", {}),
            ("depth/curves", {"windows": [{"label": "ion", "lo": 9, "hi": 11}]}),
            ("volume", {"mass": 10}),
        ]:
            response = client.post("/api/" + route, json=body)
            assert response.status_code == 409, (route, response.text)
            assert "PHI RAW" in response.json()["detail"]
            assert "job_id" not in response.json()
        assert client.get("/api/calibration").status_code == 409


def test_raw_capability_respects_validation_gate():
    state = _state(".RAW")
    assert state.dataset_info().raw_analysis_supported is True
    state.analysis_supported = False
    assert state.dataset_info().raw_analysis_supported is False


def test_browser_lists_only_supported_web_readers(tmp_path):
    for suffix in [".raw", ".imzML", ".ibd", ".h5", ".npz", ".txt"]:
        (tmp_path / ("sample" + suffix)).write_bytes(b"")
    with TestClient(create_app()) as client:
        files = client.get("/api/fs", params={"path": str(tmp_path)}).json()["files"]
    assert {item["name"] for item in files if item["supported"]} == {"sample.raw", "sample.imzML"}


@pytest.mark.parametrize("params", [
    {"mode": "tic", "cycle": -1}, {"mode": "tic", "cycle": 2},
    {"mode": "typo", "mass": 10},
])
def test_invalid_image_coordinates_are_rejected_not_wrapped_or_server_errors(params):
    with TestClient(create_app(_state())) as client:
        response = client.get("/api/ion-image", params=params)
        assert response.status_code == 400
