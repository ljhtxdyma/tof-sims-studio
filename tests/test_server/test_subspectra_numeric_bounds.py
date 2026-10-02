"""Near-float32 boundaries reject invalid crops before reserving background work."""
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState


@pytest.mark.parametrize("source_kind", ["dataset_display", "dense", "annotation", "streamed"])
@pytest.mark.parametrize("bounds", [(1.00000001, 1.99999999), (1.00000001, 2.00000001)])
def test_float32_crop_with_fewer_than_two_points_is_400_without_a_job(source_kind, bounds):
    axis = np.array([1, 2, 3], dtype=np.float32)
    cube = np.array([[[[10, 20, 30]]]], dtype=np.int32)
    metadata = DatasetMetadata("numeric.imzML", "test", "Positive", 1., (1, 1),
                               (1., 3.), 1, False, {})
    state, jobs = ServerState(), JobManager(max_workers=1)
    state.dataset = SpectrumDataset(metadata, axis, cube)
    if source_kind == "annotation":
        state.annotation = SimpleNamespace(mass_axis=axis, intensity=cube[0, 0, 0])
    elif source_kind == "streamed":
        state.dataset.spectra_cube = None
        state.streamed_summary = SimpleNamespace(mass_axis=axis, intensity=cube[0, 0, 0])
    with TestClient(create_app(state=state, jobs=jobs)) as client:
        response = client.post("/api/subspectra/derive", json={
            "generation": state.generation,
            "source": "dense" if source_kind == "dense" else "display",
            "mass_range": list(bounds),
        })
        assert response.status_code == 400, response.text
        assert "at least two spectrum points" in response.json()["detail"]
        assert jobs.list() == [] and state._derived_tokens == {}
        assert state.generation == 0
        np.testing.assert_array_equal(axis, np.array([1, 2, 3], dtype=np.float32))
        np.testing.assert_array_equal(cube, np.array([[[[10, 20, 30]]]], dtype=np.int32))
