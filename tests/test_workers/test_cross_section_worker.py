"""Tests for the CrossSectionWorker background thread."""
from types import SimpleNamespace

from tof_sims_studio.workers.cross_section_worker import CrossSectionWorker


def test_cross_section_worker_emits_result_with_correct_args(monkeypatch):
    expected = SimpleNamespace(xz_raw="fake-cs", ion_label="m/z 126.904")
    calls = []

    def fake_build(raw_path, mass, **kwargs):
        calls.append((str(raw_path), mass, kwargs))
        return expected

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.cross_section.build_cross_section",
        fake_build,
    )

    worker = CrossSectionWorker("fake.raw", mass=126.904, tolerance=0.19)
    results = []
    progress = []
    worker.result_ready.connect(results.append)
    worker.progress_update.connect(progress.append)

    worker.run()

    assert results == [expected]
    assert len(calls) == 1
    raw_path, mass, kwargs = calls[0]
    assert (raw_path, mass) == ("fake.raw", 126.904)
    assert kwargs["tolerance"] == 0.19
    assert kwargs["ion_label"] == "m/z 126.904"
    # The streaming passes must be given a way to stop; without this hook
    # requestInterruption() cannot interrupt a job on a 500 MB RAW.
    assert kwargs["should_cancel"] == worker.isInterruptionRequested
    assert progress and "Streaming" in progress[0]


def test_cross_section_worker_emits_error_on_failure(monkeypatch):
    def fake_build(raw_path, mass, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.cross_section.build_cross_section",
        fake_build,
    )

    worker = CrossSectionWorker("fake.raw", mass=126.904)
    errors = []
    results = []
    worker.error_occurred.connect(errors.append)
    worker.result_ready.connect(results.append)

    worker.run()

    assert results == []
    assert errors == ["boom"]


def test_cross_section_worker_reports_cancellation_as_cancellation(monkeypatch):
    """A cancelled run is not a failure and must not surface as an error."""
    from tof_sims_studio.core.cancellation import AnalysisCancelled

    def fake_build(raw_path, mass, **kwargs):
        # Stands in for the streaming pass unwinding at a chunk boundary.
        raise AnalysisCancelled("analysis cancelled")

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.cross_section.build_cross_section",
        fake_build,
    )

    worker = CrossSectionWorker("fake.raw", mass=126.904)
    errors = []
    results = []
    worker.error_occurred.connect(errors.append)
    worker.result_ready.connect(results.append)
    worker.run()

    assert results == []
    assert errors == []
