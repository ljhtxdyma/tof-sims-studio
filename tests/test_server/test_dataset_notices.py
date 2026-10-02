"""Reader support decisions and load notices survive HTTP refreshes."""
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app, jsonify
from tof_sims_studio.server.state import ServerState


def _load_state(tmp_path, monkeypatch, mode, notice, failure=None):
    path = tmp_path / "input.raw"
    path.touch()
    dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({
        "Acquire Type": "Phased Profile", "Cycles": "2",
    }))
    dataset.metadata.source_path = str(path)
    state = ServerState()
    monkeypatch.setattr(state, "_load", lambda *a: (dataset, mode, notice))

    def stream(*args, **kwargs):
        if failure == "error":
            raise ValueError("broken event stream")
        return SimpleNamespace(mass_axis=np.array([1., 2.]), intensity=(
            np.array([0., 0.]) if failure == "empty" else np.array([3., 4.])
        ))

    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream)
    info = state.open_dataset(path)
    return state, info


@pytest.mark.parametrize("mode,notice,supported", [
    ("dense", "", True),
    ("metadata_only", "Unsupported RAW; analysis disabled until validated.", False),
    ("metadata_streamed", "Full cube skipped; total spectrum streamed.", True),
])
def test_dataset_refresh_preserves_exact_load_outcome(tmp_path, monkeypatch, mode, notice, supported):
    state, info = _load_state(tmp_path, monkeypatch, mode, notice)
    with TestClient(create_app(state=state)) as client:
        assert client.get("/api/dataset").json() == jsonify(info)
        assert info.load_mode == mode
        assert info.notice == notice
        assert info.analysis_supported is supported
        state.invalidate_derived()
        updated = client.get("/api/dataset").json()
        assert updated == {**jsonify(info), "generation": info.generation + 1}


@pytest.mark.parametrize("failure,message", [
    ("error", "broken event stream"), ("empty", "No nonzero total spectrum"),
])
def test_stream_failure_is_visible_and_does_not_become_unsupported(
    tmp_path, monkeypatch, failure, message,
):
    state, info = _load_state(tmp_path, monkeypatch, "metadata_streamed", "Cube skipped.", failure)
    assert state.streamed_summary is None
    assert info.load_mode == "metadata_streamed"
    assert info.analysis_supported is True
    assert "Cube skipped." in info.notice
    assert "streaming failed" in info.notice
    assert message in info.notice
    with TestClient(create_app(state=state)) as client:
        assert client.get("/api/dataset").json() == jsonify(info)


@pytest.mark.parametrize("method,endpoint,body", [
    ("post", "/api/annotate", {}),
    ("post", "/api/depth", {}),
    ("post", "/api/depth/curves", {"windows": [{"label": "ion", "lo": .9, "hi": 1.1}]}),
    ("post", "/api/volume", {"mass": 1.}),
    ("post", "/api/report", {}),
    ("get", "/api/spectrum", None),
    ("get", "/api/ion-image?mode=tic", None),
    ("get", "/api/peaks", None),
    ("get", "/api/depth/curve?mass=1", None),
    ("get", "/api/depth/window-curves", None),
    ("get", "/api/volume-payload", None),
    ("get", "/api/report/latest", None),
])
def test_unsupported_metadata_cannot_enter_scientific_apis(
    tmp_path, monkeypatch, method, endpoint, body,
):
    notice = "Unsupported RAW; automated analysis is disabled."
    state, _ = _load_state(tmp_path, monkeypatch, "metadata_only", notice)
    with TestClient(create_app(state=state)) as client:
        response = client.request(method, endpoint, **({"json": body} if body is not None else {}))
        assert response.status_code == 409
        assert response.json()["detail"] == notice
        assert client.app.state.bundle.jobs.list() == []
        assert client.get("/api/dataset").status_code == 200
