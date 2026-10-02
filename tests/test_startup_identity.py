from __future__ import annotations

import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

from tof_sims_studio import __main__ as app_main


def test_vbs_launcher_pins_project_source_and_stays_hidden():
    launcher = Path("launch_tof_sims_studio.vbs").read_text(encoding="utf-8")

    assert 'processEnvironment("TOF_SIMS_STUDIO_PROJECT_ROOT") = projectRoot' in launcher
    assert 'processEnvironment("PYTHONPATH") = projectRoot' in launcher
    assert 'shell.Run """" & pythonExe & """ -m tof_sims_studio", 0, False' in launcher
    assert "scripts\\setup_runtime.ps1" in launcher
    assert 'fallbackPython = "pythonw.exe"' not in launcher


def test_import_identity_accepts_package_from_expected_project(project_root):
    module_path = project_root / "tof_sims_studio" / "__init__.py"

    app_main._validate_import_identity(project_root, module_path)


def test_import_identity_rejects_stale_package_tree(project_root, tmp_path):
    stale_module = tmp_path / "site-packages" / "tof_sims_studio" / "__init__.py"

    with pytest.raises(RuntimeError, match="wrong source tree"):
        app_main._validate_import_identity(project_root, stale_module)


def test_startup_log_records_identity_and_original_traceback(
    monkeypatch,
    project_root,
    tmp_path,
):
    log_path = tmp_path / "diagnostics" / "startup.log"
    monkeypatch.setenv(app_main.STARTUP_LOG_ENV, str(log_path))
    monkeypatch.setenv(app_main.PROJECT_ROOT_ENV, str(project_root))
    diagnostics = app_main._StartupDiagnostics.capture()

    diagnostics.record_start()
    app_main._validate_import_identity(diagnostics.expected_root, diagnostics.module_path)
    diagnostics.record_identity_ok()
    try:
        raise RuntimeError("startup probe failed")
    except RuntimeError:
        diagnostics.record_failure(traceback.format_exc())

    text = log_path.read_text(encoding="utf-8")
    assert f"interpreter={Path(sys.executable).resolve()}" in text
    assert f"cwd={Path.cwd().resolve()}" in text
    assert f"module={(project_root / 'tof_sims_studio' / '__init__.py').resolve()}" in text
    assert "version=0.1.0" in text
    assert "IDENTITY_OK" in text
    assert "Traceback (most recent call last)" in text
    assert "RuntimeError: startup probe failed" in text


def test_startup_log_uses_next_candidate_when_project_location_is_unwritable(
    monkeypatch,
    project_root,
    tmp_path,
):
    blocked_parent = tmp_path / "blocked"
    blocked_parent.write_text("not a directory", encoding="utf-8")
    blocked_log = blocked_parent / "startup.log"
    fallback_log = tmp_path / "fallback" / "startup.log"
    monkeypatch.setattr(
        app_main,
        "_startup_log_candidates",
        lambda expected_root, module_path: [blocked_log, fallback_log],
    )

    selected = app_main._select_startup_log_path(
        project_root,
        project_root / "tof_sims_studio" / "__init__.py",
    )

    assert selected == fallback_log
    assert fallback_log.exists()


def test_main_logs_identity_failure_before_loading_qt(monkeypatch, tmp_path):
    expected_root = tmp_path / "unexpected-project"
    log_path = tmp_path / "identity-failure.log"
    shown: dict[str, object] = {}
    monkeypatch.setenv(app_main.PROJECT_ROOT_ENV, str(expected_root))
    monkeypatch.setenv(app_main.STARTUP_LOG_ENV, str(log_path))
    monkeypatch.setattr(sys, "argv", ["tof_sims_studio"])
    monkeypatch.setattr(
        app_main,
        "_show_startup_error",
        lambda formatted_traceback, selected_log: shown.update(
            traceback=formatted_traceback,
            log_path=selected_log,
        ),
    )

    assert app_main.main() == 1

    text = log_path.read_text(encoding="utf-8")
    assert "START version=0.1.0" in text
    assert "ERROR" in text
    assert "wrong source tree" in text
    assert shown["log_path"] == log_path.resolve()
    assert "wrong source tree" in str(shown["traceback"])


def test_pythonw_missing_qt_shows_native_error_and_keeps_original_log(
    monkeypatch, tmp_path, project_root,
):
    import builtins
    import ctypes

    original_import = builtins.__import__

    def reject_qt(name, *args, **kwargs):
        if name.startswith("qtpy"):
            raise ImportError("Qt unavailable startup probe")
        return original_import(name, *args, **kwargs)

    shown = []
    monkeypatch.setattr(builtins, "__import__", reject_qt)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "argv", ["tof_sims_studio"])
    monkeypatch.setattr(app_main, "os", SimpleNamespace(name="nt", environ=app_main.os.environ))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(
        MessageBoxW=lambda *args: shown.append(args) or 1,
    )), raising=False)
    log_path = tmp_path / "pythonw.log"
    monkeypatch.setenv(app_main.PROJECT_ROOT_ENV, str(project_root))
    monkeypatch.setenv(app_main.STARTUP_LOG_ENV, str(log_path))

    assert app_main.main() == 1

    assert len(shown) == 1
    assert "Qt unavailable startup probe" in shown[0][1]
    assert str(log_path) in shown[0][1]
    text = log_path.read_text(encoding="utf-8")
    assert "ERROR" in text
    assert "ImportError: Qt unavailable startup probe" in text


@pytest.mark.parametrize("has_stderr", [False, True])
def test_failed_native_error_falls_back_without_masking_original(monkeypatch, has_stderr):
    import builtins
    import ctypes
    import io

    original_import = builtins.__import__

    def reject_qt(name, *args, **kwargs):
        if name.startswith("qtpy"):
            raise ImportError("Qt unavailable")
        return original_import(name, *args, **kwargs)

    def fail_native(*_args):
        raise OSError("native dialog unavailable")

    stream = io.StringIO() if has_stderr else None
    monkeypatch.setattr(builtins, "__import__", reject_qt)
    monkeypatch.setattr(sys, "stderr", stream)
    monkeypatch.setattr(app_main, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(
        MessageBoxW=fail_native,
    )), raising=False)

    app_main._show_startup_error("Original startup failure", None)

    if stream is not None:
        assert "Original startup failure" in stream.getvalue()
