from types import SimpleNamespace

from tof_sims_studio.workers.annotation_worker import AnnotationWorker


def test_annotation_worker_reuses_prebuilt_summary(monkeypatch):
    summary = SimpleNamespace(name="streamed")
    expected = SimpleNamespace(peaks=[])
    calls = []

    def fake_annotate(value, **kwargs):
        calls.append((value, kwargs))
        return expected

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.annotate_spectrum_summary",
        fake_annotate,
    )
    worker = AnnotationWorker(summary=summary, polarity="Negative", top_n_peaks=12)
    results = []
    worker.result_ready.connect(results.append)

    worker.run()

    assert results == [expected]
    assert len(calls) == 1
    value, kwargs = calls[0]
    assert value is summary
    assert kwargs["polarity"] == "Negative"
    assert kwargs["top_n_peaks"] == 12
    # The cooperative cancel hook is what lets requestInterruption() stop the
    # pass; dropping it would reintroduce the uninterruptible-window-close bug.
    assert callable(kwargs["should_cancel"])
