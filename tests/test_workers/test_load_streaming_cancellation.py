"""The metadata fallback must cancel its expensive total-spectrum pass."""
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import raise_if_cancelled
from tof_sims_studio.workers.load_worker import LoadWorker


def test_streaming_abort_unwinds_before_result(monkeypatch):
    worker = LoadWorker("sample.raw")
    completed = []
    emitted = []
    errors = []

    def stream(_path, *, should_cancel=None):
        for index in range(8):
            if index == 2:
                worker.abort()
            raise_if_cancelled(should_cancel)
            completed.append(index)
        return SimpleNamespace(mass_axis=np.arange(3), intensity=np.ones(3))

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream
    )
    worker.total_spectrum_ready.connect(lambda *_args: emitted.append(True))
    worker.total_spectrum_summary_ready.connect(lambda *_args: emitted.append(True))
    worker.error_occurred.connect(errors.append)

    worker._emit_streaming_total_spectrum()

    assert completed == [0, 1]
    assert emitted == []
    assert errors == []


@pytest.mark.parametrize("sample_fixture", ["sample_raw_small", "sample_raw_large"])
def test_actual_raw_stream_observes_abort(sample_fixture, request, monkeypatch):
    """Read one real 009/008 event chunk, then stop at the next checkpoint."""
    from tof_sims_studio.pipeline import peak_annotation

    worker = LoadWorker(request.getfixturevalue(sample_fixture))
    original_check = peak_annotation.raise_if_cancelled
    original_parse = peak_annotation.parse_events_numpy
    checkpoint_values = []
    parsed_chunks = []
    emitted = []

    def abort_at_checkpoint(should_cancel):
        if checkpoint_values:
            worker.abort()
        checkpoint_values.append(should_cancel() if should_cancel else None)
        original_check(should_cancel)

    def parse_chunk(data, **kwargs):
        parsed_chunks.append(len(data))
        return original_parse(data, **kwargs)

    monkeypatch.setattr(peak_annotation, "raise_if_cancelled", abort_at_checkpoint)
    monkeypatch.setattr(peak_annotation, "parse_events_numpy", parse_chunk)
    worker.total_spectrum_ready.connect(lambda *_args: emitted.append(True))
    worker.total_spectrum_summary_ready.connect(lambda *_args: emitted.append(True))

    worker._emit_streaming_total_spectrum()

    assert checkpoint_values == [False, True]
    assert len(parsed_chunks) == 1
    assert parsed_chunks[0] > 0
    assert emitted == []


@pytest.mark.parametrize("interrupt_phase", ["before_stream", "after_stream"])
def test_thread_interruption_suppresses_spectrum_publication(monkeypatch, interrupt_phase):
    worker = LoadWorker("sample.raw")
    interrupted = interrupt_phase == "before_stream"
    streamed = []
    emitted = []

    def stream(_path, *, should_cancel):
        nonlocal interrupted
        assert not should_cancel()
        streamed.append(True)
        interrupted = True
        return SimpleNamespace(mass_axis=np.arange(3), intensity=np.ones(3))

    monkeypatch.setattr(worker, "isInterruptionRequested", lambda: interrupted)
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream
    )
    worker.total_spectrum_ready.connect(lambda *_args: emitted.append(True))
    worker.total_spectrum_summary_ready.connect(lambda *_args: emitted.append(True))

    worker._emit_streaming_total_spectrum()

    assert streamed == ([] if interrupt_phase == "before_stream" else [True])
    assert emitted == []
