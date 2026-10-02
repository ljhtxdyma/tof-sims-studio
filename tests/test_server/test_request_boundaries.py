"""Invalid or excessive requests fail before any expensive analysis is queued."""
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import (
    MAX_ANNOTATION_PEAKS, MAX_DEPTH_WINDOWS, AnnotateRequest, DepthWindowsRequest, create_app,
)
from tof_sims_studio.server.state import ServerState


@pytest.fixture
def client(monkeypatch):
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({
        "Acquire Type": "Phased Profile", "Cycles": "2",
    }))
    state.dataset.metadata.source_path = "fixture.raw"
    queued = []
    app = create_app(state=state)
    monkeypatch.setattr(app.state.bundle.jobs, "submit", lambda *args, **kwargs: queued.append(args) or "queued")
    with TestClient(app) as client:
        yield client, queued, state


@pytest.mark.parametrize("value", [0, -1, True, False, "4", 1.5, MAX_ANNOTATION_PEAKS + 1])
def test_invalid_annotation_cap_cannot_queue_or_change_state(client, value):
    http, queued, state = client
    response = http.post("/api/annotate", json={"top_n_peaks": value})
    assert response.status_code == 422, response.text
    assert queued == []
    assert state._derived_tokens == {}
    assert state.annotation is None


@pytest.mark.parametrize("body", [{}, {"top_n_peaks": None}, {"top_n_peaks": 1},
                                  {"top_n_peaks": MAX_ANNOTATION_PEAKS}])
def test_supported_annotation_caps_preserve_full_default_and_queue(client, body):
    http, queued, _ = client
    response = http.post("/api/annotate", json=body)
    assert response.status_code == 200, response.text
    assert len(queued) == 1
    assert AnnotateRequest.model_validate(body).top_n_peaks == body.get("top_n_peaks")


@pytest.mark.parametrize("label", ["", " ", "\t\n", "a" * 129, 12, True])
def test_invalid_window_labels_cannot_queue(client, label):
    http, queued, state = client
    response = http.post("/api/depth/curves", json={
        "windows": [{"label": label, "lo": 1., "hi": 2.}],
    })
    assert response.status_code == 422, response.text
    assert queued == []
    assert state.depth_window_curves is None
    assert state._derived_tokens == {}


def test_oversized_window_batch_cannot_queue(client):
    http, queued, state = client
    response = http.post("/api/depth/curves", json={"windows": [
        {"label": f"ion-{index}", "lo": 1., "hi": 2.}
        for index in range(MAX_DEPTH_WINDOWS + 1)
    ]})
    assert response.status_code == 422, response.text
    assert queued == []
    assert state._derived_tokens == {}


def test_window_batch_limit_accepts_bilingual_labels_without_rewriting_identity(client):
    http, queued, _ = client
    windows = [{"label": f" 离子 / ion {index} ", "lo": 1., "hi": 2.}
               for index in range(MAX_DEPTH_WINDOWS)]
    response = http.post("/api/depth/curves", json={"windows": windows})
    assert response.status_code == 200, response.text
    assert len(queued) == 1
    parsed = DepthWindowsRequest.model_validate({"windows": windows})
    assert [window.label for window in parsed.windows] == [window["label"] for window in windows]


@pytest.mark.parametrize("endpoint,body", [
    ("/api/annotate", {"top_n_peak": 10}),
    ("/api/depth/curves", {"windows": [{"label": "ion", "lo": 1., "hi": 2., "typo": 3}]}),
    ("/api/depth/curves", {"windows": [{"label": "ion", "lo": 1., "hi": 2.}], "typo": 3}),
])
def test_request_typos_are_rejected_instead_of_silently_discarded(client, endpoint, body):
    http, queued, _ = client
    assert http.post(endpoint, json=body).status_code == 422
    assert queued == []
