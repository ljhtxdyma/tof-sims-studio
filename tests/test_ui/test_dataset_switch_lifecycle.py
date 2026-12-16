"""Native Qt dataset switching and partial-stream outcomes keep one source."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from qtpy.QtCore import QThread, Signal
from qtpy.QtTest import QTest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.ui.main_window import MainWindow


def _dataset(path, cycles):
    path.write_bytes(b"Synthetic input identity; not actual imzML")
    return SpectrumDataset(
        metadata=DatasetMetadata(source_path=str(path), instrument="Synthetic", polarity="Positive",
                                 pixel_size_um=1., image_shape=(2, 2), mass_range_amu=(10., 30.),
                                 n_cycles=cycles, is_depth_profile=cycles > 1, raw_metadata={}),
        mass_axis=np.array([10., 20., 30.]),
        spectra_cube=np.arange(cycles * 12, dtype=float).reshape(cycles, 2, 2, 3) + 1.,
    )


class _Canvas:
    def __init__(self):
        self.viewer = SimpleNamespace(layers=[])

    def clear_layers(self):
        self.viewer.layers.clear()

    def add_image(self, image, **kwargs):
        self.viewer.layers.append(SimpleNamespace(data=image, name=kwargs["name"]))


def _window(monkeypatch, tmp_path, language="en"):
    window = MainWindow(state_root=tmp_path / "state", language=language)
    canvas = _Canvas()
    window._napari_canvas = canvas
    monkeypatch.setattr(window, "_ensure_napari_canvas", lambda: canvas)
    old = _dataset(tmp_path / "old.imzML", 5)
    window.controller._dataset = old
    window._on_dataset_loaded(old)
    window._cycle_slider.setValue(3)
    return window, canvas


def _wait_until(predicate, timeout=15.0, describe=None):
    # Shared CI runners occasionally starve the synthetic worker past the old
    # five-second bound; keep a generous bound and report the live state.
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(5)
    if not predicate():
        detail = describe() if describe is not None else ""
        raise AssertionError(
            f"Synthetic worker did not complete within {timeout:g} seconds{detail}"
        )
    QTest.qWait(5)


class _Loader(QThread):
    result_ready = Signal(object)
    metadata_ready = Signal(object, str)
    total_spectrum_ready = Signal(object, object)
    total_spectrum_summary_ready = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(int, int, str)

    def abort(self):
        pass


@pytest.mark.parametrize("cycles", [1, 2, 5, 8])
def test_new_dataset_resets_cycle_before_rendering_and_publication(
    qapp, uncaught_qt_errors, monkeypatch, tmp_path, cycles,
):
    window, canvas = _window(monkeypatch, tmp_path)
    replacement = _dataset(tmp_path / "new.imzML", cycles)
    cycle_callbacks = []
    window._cycle_slider.valueChanged.connect(cycle_callbacks.append)

    class Loader(_Loader):
        def __init__(self, *_args, parent=None, **_kwargs):
            super().__init__(parent)

        def run(self):
            self.result_ready.emit(replacement)

    monkeypatch.setattr("tof_sims_studio.app_controller.LoadWorker", Loader)
    window._open_data_path(tmp_path / "new.imzML")
    _wait_until(lambda: not window.controller.has_running_workers and not window._loading_in_progress)

    expected = replacement.spectra_cube[0].sum(axis=(0, 1))
    assert uncaught_qt_errors == [] and cycle_callbacks == []
    assert window.controller.dataset is replacement
    assert window._active_path == tmp_path / "new.imzML"
    assert window._current_cycle() == 0 and window._cycle_label.text() == "0"
    assert window._cycle_slider.maximum() == cycles - 1
    assert window._cycle_container.isHidden() == (cycles == 1)
    assert not window._cycle_slider.signalsBlocked()
    np.testing.assert_array_equal(window._spec_intensity, expected)
    np.testing.assert_array_equal(window.spectrum_panel.ax.lines[0].get_ydata(), expected)
    assert [layer.name for layer in canvas.viewer.layers] == ["TIC (cycle 0)"]
    np.testing.assert_array_equal(canvas.viewer.layers[0].data, replacement.get_tic_image(0))
    record = window.properties_panel.current_record
    assert record.operation_key == "data_import" and record.status == "success"
    assert record.dataset_source == str(tmp_path / "new.imzML")
    assert window._ui_actions["export_spectrum"].isEnabled()


def _prepare_stream(monkeypatch, tmp_path, build):
    path = tmp_path / "stream.raw"
    path.write_bytes(b"Synthetic identity only; reader/QC are injected")

    class Reader:
        def supports(self, candidate):
            return candidate == path

        def read(self, *_args, **_kwargs):
            raise ValueError("use the streaming depth profile analysis pipeline instead")

        def read_header(self, _path):
            return {"SystemEx": "Synthetic", "Polarity": "Positive (+) Ions",
                    "Raster Resolution": "2", "Start Mass (amu)": "1", "End Mass (amu)": "3",
                    "Acquire Type": "Phased Profile", "NoSputCycles": "2",
                    "MassCalSlopeInUSecPerSqrtAMU": "2.65", "MassCalInterceptInUSec": "2.96"}

    monkeypatch.setattr("tof_sims_studio.workers.load_worker.get_readers", lambda: [Reader])
    monkeypatch.setattr("tof_sims_studio.workers.load_worker.run_phi_raw_qc", lambda *_a, **_k:
                        SimpleNamespace(data_type="depth_profile", header_ok=True, record_alignment_ok=True))
    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.build_total_spectrum_summary", build)
    return path


@pytest.mark.parametrize("language", ["en", "zh_CN"])
@pytest.mark.parametrize("outcome", ["io_error", "empty"])
def test_failed_stream_finishes_waiting_and_keeps_explicit_partial_source(
    qapp, monkeypatch, tmp_path, language, outcome,
):
    window, canvas = _window(monkeypatch, tmp_path, language)
    annotations = []
    monkeypatch.setattr(window.controller, "run_annotation_summary", lambda *a, **k: annotations.append(a))

    def build(*_args, **_kwargs):
        if outcome == "io_error":
            raise OSError("Injected lost read permission")
        return SimpleNamespace(mass_axis=np.array([1., 2.]), intensity=np.zeros(2))

    source = _prepare_stream(monkeypatch, tmp_path, build)
    window._open_data_path(source)
    # Wait for the terminal error publication, not only for the worker thread
    # to stop: the metadata callback clears the loading flag before the queued
    # stream-error slot runs, so polling just the flags can race the status line.
    _wait_until(
        lambda: (
            not window.controller.has_running_workers
            and not window._loading_in_progress
            and any(
                record.operation_key == "stream_total_spectrum"
                for record in window.properties_panel.records
            )
        ),
        describe=lambda: (
            f"; loading={window._loading_in_progress}"
            f" workers={window.controller.has_running_workers}"
            f" records={[record.operation_key for record in window.properties_panel.records]}"
        ),
    )

    assert window._active_path == source
    assert window.controller.dataset.metadata.source_path == str(source)
    assert window.controller.dataset.spectra_cube is None
    assert window._spec_mass_axis is None and window._spec_intensity is None
    assert not window.spectrum_panel.ax.lines and not canvas.viewer.layers
    assert window._current_cycle() == 0
    assert window._task_progress.isHidden() and window._cancel_task_button.isHidden()
    assert window._view_stack.isEnabled()
    assert window._ui_actions["auto"].isEnabled()
    assert not window._ui_actions["export_spectrum"].isEnabled()
    assert not annotations
    records = window.properties_panel.records
    imports = [record for record in records if record.operation_key == "data_import" and record.dataset_source == str(source)]
    assert len(imports) == 1 and imports[0].status == "warning"
    assert dict(imports[0].parameters)["Load mode"] == "Metadata only"
    assert records[-1].operation_key == "stream_total_spectrum" and records[-1].status == "error"
    assert records[-1].dataset_source == str(source)
    detail = ("Injected lost read permission" if outcome == "io_error" else
              "The streamed total spectrum contains no positive signal.")
    expected = window._tr("Total spectrum streaming failed: {detail}").format(detail=window._tr(detail))
    assert expected in window._status_bar.currentMessage()


def test_successful_stream_finishes_progress_and_publishes_actual_spectrum(qapp, monkeypatch, tmp_path):
    window, canvas = _window(monkeypatch, tmp_path)
    window._set_files_panel_visible(True)
    summary = SimpleNamespace(mass_axis=np.array([1., 2.]), intensity=np.array([4., 5.]))
    release = threading.Event()
    entered = threading.Event()

    def build(*_args, **_kwargs):
        entered.set()
        release.wait(3)
        return summary

    source = _prepare_stream(monkeypatch, tmp_path, build)
    annotations = []
    monkeypatch.setattr(window.controller, "run_annotation_summary", lambda *a, **k: annotations.append(a))
    window._open_data_path(source)
    try:
        _wait_until(lambda: entered.is_set() and window.controller.dataset.metadata.source_path == str(source))
        # Metadata intake intentionally reveals the newly opened file list.
        # The later background success must preserve the user's subsequent view.
        window._sidebar_tabs.setCurrentWidget(window.project_explorer)
    finally:
        release.set()
    _wait_until(lambda: not window.controller.has_running_workers and not window._loading_in_progress)

    assert window._task_progress.isHidden() and window._cancel_task_button.isHidden()
    np.testing.assert_array_equal(window._spec_intensity, summary.intensity)
    assert not canvas.viewer.layers and len(annotations) == 1
    record = window.properties_panel.current_record
    assert record.operation_key == "stream_total_spectrum" and record.status == "success"
    assert record.dataset_source == str(source) and dict(record.results)["Total counts"] == 9.
    assert not window._sidebar_tabs.isHidden() and window._files_panel_action.isChecked()
    assert window._sidebar_tabs.currentWidget() is window.project_explorer
    assert not window.project_explorer.isHidden()
    assert window._props_dock.isHidden()


@pytest.mark.parametrize("late_result", ["positive", "io_error"])
def test_cancelled_stream_hides_waiting_without_error_or_late_success(qapp, monkeypatch, tmp_path, late_result):
    window, _canvas = _window(monkeypatch, tmp_path)
    release = threading.Event()
    entered = threading.Event()

    def build(*_args, **_kwargs):
        entered.set()
        release.wait(3)
        if late_result == "io_error":
            raise OSError("Read stopped during cancellation")
        return SimpleNamespace(mass_axis=np.array([1.]), intensity=np.array([5.]))

    source = _prepare_stream(monkeypatch, tmp_path, build)
    window._open_data_path(source)
    try:
        _wait_until(lambda: entered.is_set() and window._task_progress.value() == 10)
        window._cancel_task_button.click()
    finally:
        release.set()
    _wait_until(lambda: not window.controller.has_running_workers)

    assert window._task_progress.isHidden() and window._cancel_task_button.isHidden()
    assert window._spec_mass_axis is None
    assert not any(record.status == "error" for record in window.properties_panel.records)
    assert not any(record.operation_key == "stream_total_spectrum" for record in window.properties_panel.records)
    assert window._view_stack.isEnabled()


def test_superseded_loader_cannot_publish_old_metadata_error_progress_or_spectrum(qapp, monkeypatch, tmp_path):
    window, canvas = _window(monkeypatch, tmp_path)
    stale = _dataset(tmp_path / "stale.imzML", 4)
    current = _dataset(tmp_path / "current.imzML", 1)
    release = threading.Event()
    started = threading.Event()

    class Loader(_Loader):
        def __init__(self, path, *_args, parent=None, **_kwargs):
            super().__init__(parent)
            self.path = path

        def run(self):
            if self.path == tmp_path / "stale.imzML":
                started.set()
                release.wait(3)
                self.metadata_ready.emit(stale, "Stale metadata")
                self.progress_update.emit(10, 100, "Stale stream")
                self.total_spectrum_ready.emit(np.array([1.]), np.array([999.]))
                self.error_occurred.emit("Total spectrum streaming failed: Stale failure")
            else:
                self.result_ready.emit(current)

    monkeypatch.setattr("tof_sims_studio.app_controller.LoadWorker", Loader)
    window._open_data_path(tmp_path / "stale.imzML")
    try:
        _wait_until(started.is_set)
        window._open_data_path(tmp_path / "current.imzML")
        _wait_until(lambda: window.controller.dataset is current)
    finally:
        release.set()
    _wait_until(lambda: not window.controller.has_running_workers)

    assert window._active_path == tmp_path / "current.imzML"
    assert window._current_cycle() == 0 and not window._loading_in_progress
    assert window._task_progress.isHidden() and window._cancel_task_button.isHidden()
    assert [layer.name for layer in canvas.viewer.layers] == ["TIC (cycle 0)"]
    np.testing.assert_array_equal(window._spec_intensity, current.spectra_cube[0].sum(axis=(0, 1)))
    assert window.properties_panel.current_record.dataset_source == str(tmp_path / "current.imzML")
    assert not any("Stale" in record.summary for record in window.properties_panel.records)


@pytest.mark.parametrize("outcome", ["success", "error", "cancel_success", "cancel_error"])
def test_real_annotation_keeps_cancel_available_and_cleans_every_terminal_state(
    qapp, monkeypatch, tmp_path, outcome,
):
    window, _canvas = _window(monkeypatch, tmp_path)
    summary = SimpleNamespace(mass_axis=np.array([1., 2.]), intensity=np.array([4., 5.]))
    source = _prepare_stream(monkeypatch, tmp_path, lambda *_a, **_k: summary)
    entered = threading.Event()
    release = threading.Event()

    def annotate(*_args, **_kwargs):
        # The real AnnotationWorker owns these signals and runs this injected
        # scientific step off the UI thread. Deliberately deliver late output
        # after cancellation to exercise the controller's sender boundary.
        entered.set()
        release.wait(3)
        QThread.currentThread().progress_update.emit("Late annotation progress")
        if outcome.endswith("error"):
            raise OSError("Injected annotation failure")
        return SimpleNamespace(
            calibration={"status": "not_applied"}, polarity="Positive", peaks=[],
            mass_axis=summary.mass_axis, intensity=summary.intensity + 100.,
        )

    monkeypatch.setattr("tof_sims_studio.pipeline.peak_annotation.annotate_spectrum_summary", annotate)
    window._open_data_path(source)
    try:
        _wait_until(entered.is_set)
        worker = window.controller._annotation_worker
        assert worker is not None and type(worker).__name__ == "AnnotationWorker" and worker.isRunning()
        assert not window._task_progress.isHidden() and not window._cancel_task_button.isHidden()
        assert window._task_progress.minimum() == window._task_progress.maximum() == 0
        assert not window._ui_actions["export_spectrum"].isEnabled()
        if outcome.startswith("cancel"):
            window._cancel_task_button.click()
            assert window._task_progress.isHidden() and window._cancel_task_button.isHidden()
    finally:
        release.set()
    _wait_until(lambda: not window.controller.has_running_workers)

    assert window._task_progress.isHidden() and window._cancel_task_button.isHidden()
    assert window._ui_actions["export_spectrum"].isEnabled()
    records = window.properties_panel.records
    current = records[-1]
    assert current.dataset_source == str(source)
    if outcome.startswith("cancel"):
        assert current.lifecycle == "cancelled"
        assert not any(record.status == "error" for record in records)
        assert not any(record.operation_key == "automatic_mass_calibration" for record in records)
        assert "Late annotation progress" not in window._status_bar.currentMessage()
        np.testing.assert_array_equal(window._spec_intensity, summary.intensity)
    elif outcome == "error":
        assert current.status == "error" and "Injected annotation failure" in current.summary
        assert not any(record.operation_key == "automatic_mass_calibration" for record in records)
        np.testing.assert_array_equal(window._spec_intensity, summary.intensity)
    else:
        assert current.operation_key == "automatic_mass_calibration" and current.status == "warning"
        np.testing.assert_array_equal(window._spec_intensity, summary.intensity + 100.)
