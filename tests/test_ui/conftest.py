"""Pytest fixtures for UI tests."""
from __future__ import annotations

from contextlib import suppress
import os
import sys
import traceback
from weakref import ref

import pytest
from qtpy.QtCore import QThread
from qtpy.QtWidgets import QApplication


@pytest.fixture(scope="session", autouse=True)
def qapp():
    """Ensure a QApplication instance exists for Qt widget tests.

    autouse=True so every test in this directory has a QApplication
    available before any Qt widget (e.g. NapariCanvas) is constructed.
    """
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.fixture(autouse=True)
def uncaught_qt_errors(qapp, monkeypatch):
    """Fail on Python slot exceptions that Qt reports instead of propagating."""
    errors = []

    def capture(exc_type, value, tb):
        errors.append("".join(traceback.format_exception(exc_type, value, tb)))

    monkeypatch.setattr(sys, "excepthook", capture)
    yield errors
    assert not errors, "Unhandled Qt callback exception(s):\n" + "\n".join(errors)


@pytest.fixture(autouse=True)
def isolated_ui_settings(tmp_path, monkeypatch):
    """Give each test an empty profile without enabling session persistence.

    Native-profile requests still exercise the product's normal branch, but
    their storage is redirected at the Qt boundary. Explicit state_root and
    test-owned environment overrides continue to use their requested files.
    """
    from qtpy.QtCore import QSettings
    from tof_sims_studio.ui import main_window, session_state_handlers

    monkeypatch.delenv("TOF_SIMS_STUDIO_STATE_DIR", raising=False)

    class IsolatedSettings(QSettings):
        def __init__(self, *args, **kwargs):
            if len(args) == 2 and all(isinstance(arg, str) for arg in args):
                args = (str(tmp_path / "native-profile.ini"), QSettings.IniFormat)
            super().__init__(*args, **kwargs)

    # Settings creation moved into SessionStateMixin; patch the module that
    # actually calls QSettings(APP_NAME, APP_NAME).
    monkeypatch.setattr(session_state_handlers, "QSettings", IsolatedSettings)
    original_state_root = main_window.MainWindow._base_state_root
    monkeypatch.setattr(main_window.MainWindow, "_base_state_root", lambda self: (
        original_state_root(self)
        if self._state_root_override is not None or os.environ.get("TOF_SIMS_STUDIO_STATE_DIR")
        else tmp_path / "workspace-state"
    ))


@pytest.fixture
def qthread_tracker(qapp, monkeypatch, uncaught_qt_errors):
    """Track Qt worker threads so UI tests cannot leak them past teardown."""
    base_start = QThread.start
    started: list[tuple[ref, str]] = []

    def tracked_start(self, priority=QThread.InheritPriority):
        stack = "".join(traceback.format_stack(limit=8))
        started.append((ref(self), stack))
        base_start(self, priority)

    monkeypatch.setattr(QThread, "start", tracked_start)
    yield
    qapp.processEvents()

    dangling: list[str] = []
    for thread_ref, stack in started:
        thread = thread_ref()
        if thread is None:
            continue
        try:
            is_running = thread.isRunning()
        except RuntimeError:
            continue
        if not is_running:
            continue
        name = thread.objectName() or type(thread).__name__
        dangling.append(f"{name} started from:\n{stack}")
        with suppress(RuntimeError):
            thread.requestInterruption()
            thread.quit()
            thread.wait(2000)

    assert not dangling, "\n\n".join(dangling)


@pytest.fixture(autouse=True)
def close_top_level_widgets(qapp, qthread_tracker):
    """Close Qt widgets after each test so worker-owning windows are destroyed promptly."""
    yield
    for widget in list(QApplication.topLevelWidgets()):
        try:
            if widget.close():
                widget.deleteLater()
        except RuntimeError:
            pass
    qapp.processEvents()
