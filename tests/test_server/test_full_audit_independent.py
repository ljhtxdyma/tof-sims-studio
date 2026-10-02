"""Independent audit regressions for total-spectrum and unknown-polarity evidence."""
from __future__ import annotations

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server import llm
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


def test_dense_multicycle_http_spectrum_preserves_all_cycles_before_annotation():
    state = ServerState()
    cube = np.array([[[[1, 2]]], [[[30, 40]]]], dtype=np.uint32)
    state.dataset = SpectrumDataset(
        metadata=DatasetMetadata(
            source_path="synthetic.raw", instrument="audit", polarity="Positive",
            pixel_size_um=1.0, image_shape=(1, 1), mass_range_amu=(10.0, 20.0),
            n_cycles=2, is_depth_profile=True, raw_metadata={},
        ),
        mass_axis=np.array([10.0, 20.0]), spectra_cube=cube,
    )
    original = cube.copy()
    with TestClient(create_app(state=state)) as client:
        spectrum = client.get("/api/spectrum").json()
        assert spectrum["intensity"] == [31.0, 42.0]
        assert spectrum["total_counts"] == spectrum["window_counts"] == 73.0
        window = client.get("/api/spectrum", params={"x0": 19, "x1": 21}).json()
        assert window["intensity"] == [42.0]
        assert window["total_counts"] == 73.0
        assert window["window_counts"] == 42.0
        for cycle, expected in [(0, 3.0), (1, 70.0)]:
            image = client.get("/api/ion-image", params={"mode": "tic", "cycle": cycle}).json()
            assert image["stats"]["sum"] == expected
    np.testing.assert_array_equal(cube, original)
    assert state.annotation is None


@pytest.mark.parametrize("polarity", ["Unknown", "", " ", "unknown", "mixed", None])
@pytest.mark.parametrize("ion", ["Cl+", "Cl-", "Cl"])
def test_unknown_acquisition_polarity_never_verifies_an_ion_mass(polarity, ion):
    assert llm.exact_mass_for(ion, polarity) is None


def test_unknown_polarity_retains_model_suggestions_only_as_unverified_advisory(monkeypatch):
    raw = [
        {"ion": "Cl+", "mz": 34.9689, "reason": "model positive guess"},
        {"ion": "Cl-", "mz": 34.9694, "reason": "model negative guess"},
        {"ion": "Cl", "mz": 34.9689, "reason": "model omitted charge"},
    ]
    monkeypatch.setattr(llm, "_completion", lambda *_args: json.dumps(raw))
    result = llm.suggest_species("imzML with no acquisition polarity metadata", "Unknown")
    assert result["polarity"] == "Unknown"
    assert len(result["species"]) == 3
    for original, species in zip(raw, result["species"]):
        assert species["ion"] == original["ion"]
        assert species["llm_mz"] == original["mz"]
        assert species["reason"] == original["reason"]
        assert species["verified_mz"] is None
        assert species["correction"] == "acquisition-polarity-unknown-mass-unverified"
        assert species["provenance"] == "llm-advised"
