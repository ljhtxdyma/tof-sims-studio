"""Dataset loading remains transactional across cancellation and concurrent jobs."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled, raise_if_cancelled
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.server.jobs import JobManager
from tof_sims_studio.server.state import ServerState


def _dataset(path, *, streamed=False):
    metadata = DatasetMetadata.from_phi_raw({})
    metadata.source_path = str(path)
    return SpectrumDataset(
        metadata=metadata,
        mass_axis=None if streamed else np.array([1.0, 2.0]),
        spectra_cube=None if streamed else np.array([[[[3.0, 4.0]]]]),
    )


def _summary(value=10.0):
    return SimpleNamespace(
        mass_axis=np.array([1.0, 2.0]),
        intensity=np.array([value, value]),
    )


@pytest.fixture
def loaded_state(tmp_path, monkeypatch):
    state = ServerState()
    old_path = tmp_path / "old.raw"
    old_path.touch()
    monkeypatch.setattr(state, "_load", lambda path, *_: (_dataset(path), "dense", ""))
    state.open_dataset(old_path)
    state.streamed_summary = _summary(5.0)
    state.annotation = _summary(6.0)
    state.depth_summary = object()
    state.depth_window_curves = {"old": object()}
    state.volume_payload = {"old": object()}
    state.report = {"old": object()}
    return state


def _snapshot(state):
    return {
        name: getattr(state, name)
        for name in (
            "dataset", "streamed_summary", "annotation", "depth_summary",
            "depth_window_curves", "volume_payload", "report", "generation",
        )
    }


def _assert_preserved(state, previous):
    for name, value in previous.items():
        assert getattr(state, name) is value, name


def test_cancelled_streaming_job_preserves_published_dataset(
    loaded_state, tmp_path, monkeypatch,
):
    state = loaded_state
    previous = _snapshot(state)
    path = tmp_path / "next.raw"
    path.touch()
    monkeypatch.setattr(
        state, "_load", lambda path, *_: (_dataset(path, streamed=True), "metadata_streamed", ""),
    )
    started, release = Event(), Event()

    def stream(path, *, should_cancel):
        started.set()
        assert release.wait(5)
        raise_if_cancelled(should_cancel)
        return _summary()

    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream,
    )
    jobs = JobManager(max_workers=1)
    try:
        job_id = jobs.submit("open", lambda progress, cancel: state.open_dataset(
            path, should_cancel=cancel,
        ))
        assert started.wait(5)
        _assert_preserved(state, previous)
        jobs.cancel(job_id)
        release.set()
        jobs.wait(job_id, timeout=5)
        assert jobs.get(job_id)["status"] == "cancelled"
        assert jobs.get(job_id)["result"] is None
        _assert_preserved(state, previous)
    finally:
        release.set()
        jobs.shutdown()


@pytest.mark.parametrize("phase", ["load", "stream"])
@pytest.mark.parametrize("replacement", ["open", "clear"])
def test_superseded_load_cannot_publish(
    loaded_state, tmp_path, monkeypatch, phase, replacement,
):
    state = loaded_state
    previous = _snapshot(state)
    first, second = tmp_path / "first.raw", tmp_path / "second.raw"
    first.touch()
    second.touch()
    started, release = Event(), Event()

    def block(path, current_phase):
        if path == first and current_phase == phase:
            started.set()
            assert release.wait(5)

    def load(path, *_):
        block(path, "load")
        return _dataset(path, streamed=True), "metadata_streamed", ""

    def stream(path, **kwargs):
        block(path, "stream")
        return _summary(10.0 if path == first else 20.0)

    monkeypatch.setattr(state, "_load", load)
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(state.open_dataset, first)
        try:
            assert started.wait(5)
            _assert_preserved(state, previous)
            if replacement == "clear":
                state.clear()
            else:
                info = state.open_dataset(second)
                assert info.generation == previous["generation"] + 1
        finally:
            release.set()
        with pytest.raises(AnalysisCancelled):
            pending.result(timeout=5)
    assert state.generation == previous["generation"] + 1
    assert state.annotation is None
    if replacement == "clear":
        assert state.dataset_info() is None
        assert state.spectrum() is None
        assert state.streamed_summary is None
    else:
        assert state.dataset.metadata.source_path == str(second)
        assert state.spectrum()["intensity"] == [20.0, 20.0]


@pytest.mark.parametrize("phase", ["load", "stream"])
def test_cancellation_at_end_of_uncooperative_stage_cannot_publish(
    loaded_state, tmp_path, monkeypatch, phase,
):
    state = loaded_state
    previous = _snapshot(state)
    path = tmp_path / "next.raw"
    path.touch()
    cancel = Event()

    def load(path, *_):
        if phase == "load":
            cancel.set()
        return _dataset(path, streamed=True), "metadata_streamed", ""

    def stream(path, **kwargs):
        cancel.set()
        return _summary()

    monkeypatch.setattr(state, "_load", load)
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream,
    )
    with pytest.raises(AnalysisCancelled):
        state.open_dataset(path, should_cancel=cancel.is_set)
    _assert_preserved(state, previous)


def test_failed_load_preserves_published_dataset(loaded_state, tmp_path, monkeypatch):
    state = loaded_state
    previous = _snapshot(state)
    path = tmp_path / "bad.raw"
    path.touch()

    def fail(*args):
        raise ValueError("invalid input")

    monkeypatch.setattr(state, "_load", fail)
    with pytest.raises(ValueError, match="invalid input"):
        state.open_dataset(path)
    _assert_preserved(state, previous)


def test_reserved_request_order_survives_reversed_job_start(
    loaded_state, tmp_path, monkeypatch,
):
    state = loaded_state
    previous_generation = state.generation
    first, second = tmp_path / "first.raw", tmp_path / "second.raw"
    first.touch()
    second.touch()
    tokens = [state.reserve_open(), state.reserve_open()]
    reads = []

    def load(path, *_):
        reads.append(path)
        return _dataset(path), "dense", ""

    monkeypatch.setattr(state, "_load", load)
    info = state.open_dataset(second, open_token=tokens[1])
    with pytest.raises(AnalysisCancelled):
        state.open_dataset(first, open_token=tokens[0])
    assert reads == [second]
    assert state.dataset.metadata.source_path == str(second)
    assert state.generation == info.generation == previous_generation + 1


def test_clear_invalidates_reserved_job_before_it_starts(loaded_state, tmp_path):
    state = loaded_state
    path = tmp_path / "next.raw"
    path.touch()
    token = state.reserve_open()
    state.clear()
    generation = state.generation
    with pytest.raises(AnalysisCancelled):
        state.open_dataset(path, open_token=token)
    assert state.dataset_info() is None
    assert state.generation == generation


def test_unsupported_raw_retains_metadata_without_parsing_events(tmp_path, monkeypatch):
    path = tmp_path / "legacy.raw"
    path.write_bytes(b"unsupported legacy header")
    qc = SimpleNamespace(
        data_type="unknown", header_ok=False, record_alignment_ok=False,
        metadata={
            "instrument": "legacy", "image_shape": [4, 5],
            "mass_range_amu": [1.0, 100.0], "polarity": "Unknown",
            "raw_header": {"Instrument": "legacy"},
        },
    )

    class Reader:
        def supports(self, source):
            return source.suffix == ".raw"

        def read(self, *args, **kwargs):
            pytest.fail("Unsupported RAW must not enter the event reader")

    def stream(*args, **kwargs):
        pytest.fail("Unsupported RAW must not enter the spectrum pipeline")

    monkeypatch.setattr("tof_sims_studio.server.state.get_readers", lambda: [Reader])
    monkeypatch.setattr("tof_sims_studio.qc.run_phi_raw_qc", lambda *args, **kwargs: qc)
    monkeypatch.setattr(
        "tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", stream,
    )
    state = ServerState()
    info = state.open_dataset(path)
    assert info.load_mode == "metadata_only"
    assert "automated analysis is disabled" in info.notice
    assert info.instrument == "legacy"
    assert info.image_shape == [4, 5]
    assert info.mass_range_amu == [1.0, 100.0]
    assert info.polarity == "Unknown"
    assert isinstance(state.dataset.metadata, DatasetMetadata)
    assert state.dataset.spectra_cube is None
    assert state.streamed_summary is None
    assert state.spectrum() is None
    assert state.dataset_info().load_mode == "metadata_only"
