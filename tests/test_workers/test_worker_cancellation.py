"""Cancellation contracts for the annotation / analysis / auto-analysis workers.

Cancelling is not a failure: a cancelled worker emits no result and no error
banner. These tests mirror the established depth/ion-volume/cross-section
worker contract now that these three workers honour ``requestInterruption()``.
"""
from types import SimpleNamespace

import numpy as np

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.workers.analysis_worker import AnalysisWorker
from tof_sims_studio.workers.annotation_worker import AnnotationWorker
from tof_sims_studio.workers.auto_analysis_worker import AutoAnalysisWorker


def test_annotation_worker_threads_cancel_hook_into_pipeline(monkeypatch):
    calls = []

    def fake_annotate(raw_path, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(peaks=[])

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum",
        fake_annotate,
    )
    worker = AnnotationWorker(raw_path="fake.raw")
    results = []
    worker.result_ready.connect(results.append)

    worker.run()

    assert len(results) == 1
    assert len(calls) == 1
    assert callable(calls[0]["should_cancel"])


def test_annotation_worker_reports_cancellation_as_cancellation(monkeypatch):
    def fake_annotate(raw_path, **kwargs):
        raise AnalysisCancelled("analysis cancelled")

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.annotate_total_spectrum",
        fake_annotate,
    )
    worker = AnnotationWorker(raw_path="fake.raw")
    results, errors, progress = [], [], []
    worker.result_ready.connect(results.append)
    worker.error_occurred.connect(errors.append)
    worker.progress_update.connect(progress.append)

    worker.run()

    assert results == []
    assert errors == []
    assert any("cancel" in message.lower() for message in progress)


def test_auto_analysis_worker_single_mode_cancellation_is_not_failure(monkeypatch):
    import tof_sims_studio.pipeline as pipeline

    calls = []

    def fake_run(raw_path, *, output_root, **kwargs):
        calls.append(kwargs)
        raise AnalysisCancelled("analysis cancelled")

    monkeypatch.setattr(pipeline, "run_auto_analysis", fake_run)
    worker = AutoAnalysisWorker("single", "fake.raw", "out")
    results, errors = [], []
    worker.result_ready.connect(lambda *args: results.append(args))
    worker.error_occurred.connect(lambda *args: errors.append(args))

    worker.run()

    assert results == []
    assert errors == []
    assert callable(calls[0]["should_cancel"])


def test_auto_analysis_worker_batch_mode_threads_cancel_hook(monkeypatch):
    import tof_sims_studio.pipeline as pipeline

    calls = []

    def fake_batch(inputs, *, output_root, **kwargs):
        calls.append(kwargs)
        raise AnalysisCancelled("analysis cancelled")

    monkeypatch.setattr(pipeline, "run_batch_auto_analysis", fake_batch)
    worker = AutoAnalysisWorker("batch", "fake_dir", "out")

    worker.run()

    assert len(calls) == 1
    assert callable(calls[0]["should_cancel"])


def _tiny_dataset() -> SpectrumDataset:
    metadata = DatasetMetadata(
        source_path="tiny.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(2, 2),
        mass_range_amu=(1.0, 5.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    cube = np.arange(16, dtype=np.uint32).reshape(1, 2, 2, 4)
    return SpectrumDataset(
        metadata=metadata,
        mass_axis=np.linspace(1.0, 5.0, 4),
        spectra_cube=cube,
    )


def test_analysis_worker_interrupted_before_start_emits_nothing(monkeypatch):
    worker = AnalysisWorker(_tiny_dataset(), "PCA", {"n_components": 2})
    # Qt only latches requestInterruption() on a started thread; forcing the
    # flag here exercises the worker's entry checkpoint deterministically.
    monkeypatch.setattr(worker, "isInterruptionRequested", lambda: True)
    results, errors = [], []
    worker.result_ready.connect(lambda *args: results.append(args))
    worker.error_occurred.connect(errors.append)

    worker.run()

    assert results == []
    assert errors == []
