"""Background exports retain the submitted annotation and nested evidence."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.mark.parametrize("reviewed", [False, True])
def test_report_owns_annotation_and_nested_history_before_concurrent_edit(monkeypatch, reviewed):
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({}))
    state.dataset.metadata.source_path = "fixture.raw"
    peaks = PeakList()
    peaks.add_manual_peak(12., intensity=5.)
    state.annotation = InteractiveAnnotation(
        mass_axis=np.array([11., 12., 13.]), intensity=np.array([0., 5., 0.]),
        peaks=[{"mass": 12., "intensity": 5.}],
        calibration={"status": "applied", "matched_locks": [{"exact_mass": 12.}]},
        polarity="Positive", peak_list=peaks,
    )
    state.manual_calibration_active = True
    state.calibration_history = [{
        "operation": "manual_calibration_apply", "references": [{"exact_mass": 12.}],
    }]
    started, release = Event(), Event()
    captured = {}

    def export(path, **kwargs):
        captured.update(kwargs)
        started.set()
        assert release.wait(5)
        return SimpleNamespace(
            status=SimpleNamespace(value="completed"),
            package=SimpleNamespace(root=Path("snapshot-package"), report="report.html"),
            warnings=[],
        )

    target = "run_reviewed_report" if reviewed else "run_calibrated_report"
    monkeypatch.setattr(f"tof_sims_studio.pipeline.calibrated_report.{target}", export)
    with TestClient(create_app(state=state)) as client:
        context = client.get("/api/peaks/edit-state").json()
        if reviewed:
            response = client.post("/api/peaks/edit", json={
                **{key: context[key] for key in ("generation", "revision")},
                "action": "update", "peak_id": 1, "ion_label": "submitted label",
            })
            assert response.status_code == 200, response.text
            context = response.json()["edit_state"]
        submitted_label = state.annotation.peak_list.peaks[0].ion_label
        job_id = client.post("/api/report").json()["job_id"]
        try:
            assert started.wait(5)
            response = client.post("/api/peaks/edit", json={
                **{key: context[key] for key in ("generation", "revision")},
                "action": "update", "peak_id": 1, "ion_label": "later label",
            })
            assert response.status_code == 200, response.text
            # Nested calibration evidence is mutable too; the submitted report
            # must not inherit later changes to either the axis or its history.
            with state.lock:
                state.annotation.calibration["matched_locks"][0]["exact_mass"] = 13.
                state.calibration_history[0]["references"][0]["exact_mass"] = 13.
            assert captured["annotation"] is not state.annotation
            assert captured["annotation"].peak_list.peaks[0].ion_label == submitted_label
            assert captured["annotation"].calibration["matched_locks"][0]["exact_mass"] == 12.
            assert captured["operation_history"][0]["references"][0]["exact_mass"] == 12.
            if reviewed:
                assert captured["operation_history"][-1]["operation_key"] == "peak_update"
        finally:
            release.set()
        jobs = client.app.state.bundle.jobs
        jobs.wait(job_id, timeout=5)
        assert jobs.get(job_id)["result"] == {"stale": True}
        assert state.report is None
        assert state.annotation.peak_list.peaks[0].ion_label == "later label"


def test_report_snapshot_shares_read_only_spectrum_arrays(monkeypatch):
    """Only mutable curation state is copied under the state lock.

    The calibrated mass axis / intensity arrays are never mutated in place; a
    new annotation replaces the old one. Copying a large spectrum under the
    global lock used to cost up to ~120 ms per report submission.
    """
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({}))
    state.dataset.metadata.source_path = "fixture.raw"
    peaks = PeakList()
    peaks.add_manual_peak(12., intensity=5.)
    state.annotation = InteractiveAnnotation(
        mass_axis=np.array([11., 12., 13.]), intensity=np.array([0., 5., 0.]),
        peaks=[{"mass": 12., "intensity": 5.}],
        calibration={"status": "applied", "matched_locks": [{"exact_mass": 12.}]},
        polarity="Positive", peak_list=peaks,
    )
    state.manual_calibration_active = True
    state.calibration_history = []
    captured = {}

    def export(path, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            status=SimpleNamespace(value="completed"),
            package=SimpleNamespace(root=Path("snapshot-package"), report="report.html"),
            warnings=[],
        )

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.calibrated_report.run_calibrated_report", export,
    )
    with TestClient(create_app(state=state)) as client:
        job_id = client.post("/api/report").json()["job_id"]
        jobs = client.app.state.bundle.jobs
        jobs.wait(job_id, timeout=5)
        assert jobs.get(job_id)["status"] == "succeeded"
    snapshot = captured["annotation"]
    assert snapshot is not state.annotation
    assert snapshot.mass_axis is state.annotation.mass_axis
    assert snapshot.intensity is state.annotation.intensity
    assert snapshot.peak_list is not state.annotation.peak_list
    assert snapshot.peaks is not state.annotation.peaks
    assert snapshot.calibration is not state.annotation.calibration
