"""Every captured report route forwards real stages to its existing job."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.pipeline.peak_annotation import InteractiveAnnotation
from tof_sims_studio.server.app import create_app
from tof_sims_studio.server.state import ServerState


@pytest.mark.parametrize("route,cancelled", [("auto", False), ("manual", False),
                                          ("reviewed", False), ("auto", True)])
def test_report_route_exposes_internal_stage_before_publication(monkeypatch, route, cancelled):
    state = ServerState()
    state.dataset = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({}))
    state.dataset.metadata.source_path = "synthetic.raw"
    peaks = PeakList()
    peaks.add_manual_peak(2., intensity=5.)
    state.annotation = InteractiveAnnotation(
        mass_axis=np.array([1., 2., 3.]), intensity=np.array([0., 5., 0.]),
        peaks=[], calibration={"status": "applied", "source": "manual"},
        polarity="Positive", peak_list=peaks,
    )
    state.manual_calibration_active = route != "auto"
    entered, release, captured = Event(), Event(), {}

    def export(_path, **kwargs):
        captured.update(kwargs)
        kwargs["progress_cb"](.28, "report.spectrum")
        entered.set()
        assert release.wait(5)
        if kwargs["should_cancel"]():
            raise AnalysisCancelled("synthetic export cancelled")
        kwargs["progress_cb"](.94, "report.pptx")
        return SimpleNamespace(status=SimpleNamespace(value="completed"), warnings=[],
                               package=SimpleNamespace(root=Path("synthetic-package"), report="report.html"))

    target = ("tof_sims_studio.pipeline.auto_analyze.run_auto_analysis" if route == "auto" else
              "tof_sims_studio.pipeline.calibrated_report." +
              ("run_reviewed_report" if route == "reviewed" else "run_calibrated_report"))
    monkeypatch.setattr(target, export)
    with TestClient(create_app(state=state)) as client:
        if route == "reviewed":
            context = client.get("/api/peaks/edit-state").json()
            response = client.post("/api/peaks/edit", json={
                **{key: context[key] for key in ("generation", "revision")},
                "action": "update", "peak_id": 1, "ion_label": "saved revision",
            })
            assert response.status_code == 200, response.text
        response = client.post("/api/report")
        assert response.status_code == 200, response.text
        job_id = response.json()["job_id"]
        try:
            assert entered.wait(5)
            job = client.get(f"/api/jobs/{job_id}").json()
            assert job["status"] == "running" and job["progress"] == .28
            assert job["message"] == "report.spectrum"
            assert callable(captured["should_cancel"])
            assert state.report is None
            if cancelled:
                assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
        finally:
            release.set()
        jobs = client.app.state.bundle.jobs
        jobs.wait(job_id, timeout=5)
        job = jobs.get(job_id)
        if cancelled:
            assert job["status"] == "cancelled" and state.report is None
        else:
            assert job["status"] == "succeeded" and job["progress"] == 1.
            assert job["message"] == "Done"
            assert state.report["status"] == "completed" and not state.report["stale"]
