"""Transport decimation is not a scientific count reduction."""
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.mark.parametrize("bounds,window", [({}, 5050), ({"x0": 30, "x1": 40}, 385),
                                         ({"x0": 101, "x1": 102}, 0)])
def test_spectrum_count_evidence_precedes_cropping_and_decimation(bounds, window):
    state = ServerState()
    state.annotation = SimpleNamespace(mass_axis=np.arange(1, 101), intensity=np.arange(1, 101))
    result = state.spectrum(max_points=2, **bounds)
    assert result["total_counts"] == 5050
    assert result["window_counts"] == window
    if window:
        assert sum(result["intensity"]) != window


def test_peak_count_is_spectrum_total_not_sum_of_peak_heights():
    state = ServerState()
    state.annotation = SimpleNamespace(peaks=[{"intensity": 99}], calibration={}, polarity="Positive",
                                       intensity=np.array([1, 3, 6]))
    with TestClient(create_app(state=state)) as client:
        assert client.get("/api/peaks").json()["total_counts"] == 10
