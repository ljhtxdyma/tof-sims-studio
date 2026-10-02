"""Legacy event-pumping operations lock commands and retain export sources."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest
from qtpy.QtCore import QTimer
from qtpy.QtGui import QCloseEvent
from qtpy.QtWidgets import QApplication, QFileDialog, QMessageBox

from tof_sims_studio.ui.main_window import MainWindow


@pytest.mark.parametrize("central_enabled", [True, False])
def test_busy_helper_rejects_reentry_open_and_close_and_restores_prior_state(
    qapp, monkeypatch, tmp_path, central_enabled,
):
    window = MainWindow()
    window.centralWidget().setEnabled(central_enabled)
    window._ui_actions["about"].setEnabled(False)
    prior_actions = {key: action.isEnabled() for key, action in window._ui_actions.items()}
    window._status_bar.showMessage("Previous status")
    release, nested_calls, observations, loads = threading.Event(), [], {}, []
    monkeypatch.setattr(window.controller, "load_file", loads.append)

    def during_operation():
        try:
            observations["status"] = window._status_bar.currentMessage()
            observations["busy"] = window._run_busy_in_progress
            observations["central_locked"] = not window.centralWidget().isEnabled()
            window._update_action_states()
            window._update_volume_button_states()
            observations["actions_locked"] = all(not action.isEnabled()
                                                  for action in window._ui_actions.values())
            observations["volume_locked"] = all(not button.isEnabled()
                                                 for button in window._volume_buttons.values())
            observations["nested_result"] = window._run_busy(
                "Second operation", lambda: nested_calls.append("entered"),
                error_title="Second", fail_message="Second failed",
            )
            window._open_data_path(tmp_path / "replacement.raw")
            event = QCloseEvent()
            window.closeEvent(event)
            observations["close_ignored"] = not event.isAccepted()
        finally:
            release.set()

    QTimer.singleShot(0, during_operation)
    result = window._run_busy("Processing test operation...", lambda: release.wait(2),
                              error_title="Test", fail_message="Test failed")

    assert result is True
    assert observations == {
        "status": "Processing test operation...", "busy": True, "central_locked": True,
        "actions_locked": True, "volume_locked": True, "nested_result": None,
        "close_ignored": True,
    }
    assert nested_calls == loads == []
    assert window.centralWidget().isEnabled() is central_enabled
    assert not window._run_busy_in_progress
    assert QApplication.overrideCursor() is None
    assert {key: action.isEnabled() for key, action in window._ui_actions.items()} == prior_actions
    assert window._status_bar.currentMessage() == "Previous status"


@pytest.mark.parametrize("failure", ["worker", "start"])
def test_busy_failure_restores_lock_cursor_and_keeps_failure_feedback(
    qapp, monkeypatch, failure,
):
    window = MainWindow()
    window._ui_actions["about"].setEnabled(False)
    prior_actions = {key: action.isEnabled() for key, action in window._ui_actions.items()}
    warnings, entered = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))

    def fail_start(_thread):
        raise RuntimeError("Thread unavailable")

    def work():
        entered.append(True)
        raise OSError("Operation failed")

    if failure == "start":
        monkeypatch.setattr(threading.Thread, "start", fail_start)
    result = window._run_busy("Processing...", work, error_title="Test", fail_message="Failed")

    assert result is None
    assert len(warnings) == 1
    assert entered == ([True] if failure == "worker" else [])
    assert window._status_bar.currentMessage() == "Failed"
    assert window.centralWidget().isEnabled()
    assert not window._run_busy_in_progress
    assert QApplication.overrideCursor() is None
    assert {key: action.isEnabled() for key, action in window._ui_actions.items()} == prior_actions


def test_busy_release_recomputes_actions_for_existing_background_worker(qapp):
    window = MainWindow()
    window._spec_mass_axis = np.array([1.0, 2.0])
    window._spec_intensity = np.array([3.0, 4.0])
    window._update_action_states()
    assert window._ui_actions["export_spectrum"].isEnabled()
    release = threading.Event()

    def start_background():
        window._auto_analysis_worker = SimpleNamespace(isRunning=lambda: True)
        window._update_action_states()
        release.set()

    QTimer.singleShot(0, start_background)
    try:
        assert window._run_busy("Processing...", lambda: release.wait(2),
                                error_title="Test", fail_message="Failed") is True
        assert not window._ui_actions["export_spectrum"].isEnabled()
        assert not window._ui_actions["auto"].isEnabled()
        assert window.centralWidget().isEnabled()
    finally:
        window._auto_analysis_worker = None
        window._update_action_states()
    assert window._ui_actions["export_spectrum"].isEnabled()


@pytest.mark.parametrize("fails", [False, True])
def test_mesh_export_freezes_source_before_background_context_changes(
    qapp, monkeypatch, tmp_path, fails,
):
    import tof_sims_studio.core.volume as volume

    window = MainWindow()
    original = {
        "dataset": "original.npz", "dataset_source": str(tmp_path / "original.npz"),
        "dataset_id": "original-id", "input_revision_id": "original-input",
        "output_revision_id": "original-output",
    }
    window._current_volume_context = dict(original)
    window._current_volume_data = np.arange(8).reshape(2, 2, 2)
    target = tmp_path / "surface.ply"
    release, warnings, calls = threading.Event(), [], []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), "PLY"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))

    def mesh(data, threshold):
        calls.append(np.array(data))
        if not release.wait(2):
            raise RuntimeError("Test callback did not run")
        if fails:
            raise OSError("Mesh output unavailable")
        return np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]]), np.array([[0, 1, 2]])

    def replace_source():
        window._current_volume_context["dataset_source"] = "mutated-source.npz"
        window._current_volume_context = {
            key: f"replacement-{key}" for key in original
        }
        window._current_volume_data = np.full((2, 2, 2), 99)
        release.set()

    monkeypatch.setattr(volume, "iso_surface_mesh", mesh)
    QTimer.singleShot(0, replace_source)
    window._on_export_iso_mesh()

    record = window.properties_panel.current_record
    assert record.operation_key == "volume_mesh_export"
    assert record.status == ("error" if fails else "success")
    assert {key: getattr(record, key) for key in original} == original
    np.testing.assert_array_equal(calls[0], np.arange(8).reshape(2, 2, 2))
    assert target.exists() is not fails
    assert len(warnings) == int(fails)
    assert not window._run_busy_in_progress
    assert QApplication.overrideCursor() is None
