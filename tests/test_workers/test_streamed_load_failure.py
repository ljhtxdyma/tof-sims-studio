"""A partial metadata load must report a real spectrum-stream terminal state."""
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.workers.load_worker import LoadWorker


def _prepare(monkeypatch, tmp_path, build):
    path = tmp_path / "synthetic.raw"
    path.write_bytes(b"Synthetic identity only; reader and QC are injected")

    class Reader:
        def supports(self, candidate):
            return candidate == path

        def read(self, *_args, **_kwargs):
            raise ValueError("use the streaming depth profile analysis pipeline instead")

        def read_header(self, _path):
            return {"SystemEx": "Synthetic", "Polarity": "Positive (+) Ions",
                    "Raster Resolution": "2", "Start Mass (amu)": "1", "End Mass (amu)": "3",
                    "Acquire Type": "Phased Profile", "NoSputCycles": "5",
                    "MassCalSlopeInUSecPerSqrtAMU": "2.65", "MassCalInterceptInUSec": "2.96"}

    monkeypatch.setattr("tof_sims_studio.workers.load_worker.get_readers", lambda: [Reader])
    monkeypatch.setattr("tof_sims_studio.workers.load_worker.run_phi_raw_qc", lambda *_a, **_k:
                        SimpleNamespace(data_type="depth_profile", header_ok=True, record_alignment_ok=True))
    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", build)
    worker = LoadWorker(path)
    observed = {"metadata": [], "spectrum": [], "summary": [], "errors": [], "progress": []}
    worker.metadata_ready.connect(lambda data, message: observed["metadata"].append((data, message)))
    worker.total_spectrum_ready.connect(lambda *args: observed["spectrum"].append(args))
    worker.total_spectrum_summary_ready.connect(observed["summary"].append)
    worker.error_occurred.connect(observed["errors"].append)
    worker.progress_update.connect(lambda *args: observed["progress"].append(args))
    return worker, observed


@pytest.mark.parametrize("error", [OSError("Read permission lost"), ValueError("Invalid event block")])
def test_stream_failure_reports_partial_load_and_never_emits_spectrum(monkeypatch, tmp_path, error):
    def build(*_args, **_kwargs):
        raise error

    worker, observed = _prepare(monkeypatch, tmp_path, build)
    worker.run()

    assert len(observed["metadata"]) == 1
    assert observed["errors"] == [f"Total spectrum streaming failed: {error}"]
    assert not observed["spectrum"] and not observed["summary"]
    assert not any(message == "Total spectrum ready" for _, _, message in observed["progress"])


@pytest.mark.parametrize("intensity", [None, np.array([]), np.zeros(3)])
def test_empty_stream_reports_no_signal_instead_of_silent_success(monkeypatch, tmp_path, intensity):
    worker, observed = _prepare(monkeypatch, tmp_path, lambda *_a, **_k:
                                SimpleNamespace(mass_axis=np.array([1., 2., 3.]), intensity=intensity))
    worker.run()

    assert len(observed["metadata"]) == 1
    assert observed["errors"] == [
        "Total spectrum streaming failed: The streamed total spectrum contains no positive signal."]
    assert not observed["spectrum"] and not observed["summary"]


@pytest.mark.parametrize("result", ["positive", "io_error", "cancel_exception"])
def test_cancelled_stream_never_emits_error_or_late_success(monkeypatch, tmp_path, result):
    worker = None

    def build(*_args, **_kwargs):
        worker.abort()
        if result == "io_error":
            raise OSError("Read stopped during cancellation")
        if result == "cancel_exception":
            raise AnalysisCancelled("Cancelled")
        return SimpleNamespace(mass_axis=np.array([1.]), intensity=np.array([5.]))

    worker, observed = _prepare(monkeypatch, tmp_path, build)
    worker.run()

    assert len(observed["metadata"]) == 1
    assert not observed["errors"] and not observed["spectrum"] and not observed["summary"]
