"""Package entry point with source identity and startup diagnostics."""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import tof_sims_studio as _package
from tof_sims_studio import APP_AUTHOR, APP_NAME, __version__

PROJECT_ROOT_ENV = "TOF_SIMS_STUDIO_PROJECT_ROOT"
STARTUP_LOG_ENV = "TOF_SIMS_STUDIO_STARTUP_LOG"
STARTUP_LOG_NAME = "tof_sims_studio_startup.log"


def _timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _expected_project_root() -> Path | None:
    configured = os.environ.get(PROJECT_ROOT_ENV, "").strip()
    return Path(configured).expanduser().resolve() if configured else None


def _package_module_path() -> Path:
    module_file = getattr(_package, "__file__", None)
    if not module_file:
        raise RuntimeError("tof_sims_studio has no importable module file")
    return Path(module_file).resolve()


def _validate_import_identity(
    expected_root: Path | None,
    module_path: Path | None = None,
) -> None:
    """Reject a mixed or stale source tree before any Qt UI is imported."""
    actual_module = (module_path or _package_module_path()).resolve()
    if expected_root is not None:
        expected_package_dir = (expected_root / "tof_sims_studio").resolve()
        if actual_module.parent != expected_package_dir:
            raise RuntimeError(
                "TOF-SIMS Studio was imported from the wrong source tree. "
                f"Expected: {expected_package_dir}; actual: {actual_module.parent}"
            )

    entry_package_dir = Path(__file__).resolve().parent
    if actual_module.parent != entry_package_dir:
        raise RuntimeError(
            "Mixed TOF-SIMS Studio package import detected. "
            f"Entry point: {entry_package_dir}; imported package: {actual_module.parent}"
        )


def _startup_log_candidates(
    expected_root: Path | None,
    module_path: Path,
) -> list[Path]:
    candidates: list[Path] = []
    configured_log = os.environ.get(STARTUP_LOG_ENV, "").strip()
    if configured_log:
        candidates.append(Path(configured_log).expanduser())
    if expected_root is not None:
        candidates.append(expected_root / ".logs" / STARTUP_LOG_NAME)
    candidates.append(module_path.parent.parent / ".logs" / STARTUP_LOG_NAME)

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / APP_NAME / "Logs" / STARTUP_LOG_NAME)
    candidates.append(Path(tempfile.gettempdir()) / APP_NAME / STARTUP_LOG_NAME)

    unique: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if resolved not in unique:
            unique.append(resolved)
    return unique


def _select_startup_log_path(
    expected_root: Path | None,
    module_path: Path,
) -> Path | None:
    """Choose the first writable project, user, or temporary log location."""
    for path in _startup_log_candidates(expected_root, module_path):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8"):
                pass
        except OSError:
            continue
        return path
    return None


@dataclass(frozen=True)
class _StartupDiagnostics:
    expected_root: Path | None
    module_path: Path
    log_path: Path | None

    @classmethod
    def fallback(cls) -> _StartupDiagnostics:
        """Build diagnostics without trusting launcher-provided paths."""
        module_path = Path(__file__).resolve().with_name("__init__.py")
        try:
            log_path = _select_startup_log_path(None, module_path)
        except (OSError, RuntimeError, ValueError):
            log_path = None
        return cls(expected_root=None, module_path=module_path, log_path=log_path)

    @classmethod
    def capture(cls) -> _StartupDiagnostics:
        expected_root = _expected_project_root()
        module_path = _package_module_path()
        return cls(
            expected_root=expected_root,
            module_path=module_path,
            log_path=_select_startup_log_path(expected_root, module_path),
        )

    def _append(self, text: str) -> None:
        if self.log_path is None:
            return
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(text)
                if not text.endswith("\n"):
                    handle.write("\n")
        except OSError:
            # Startup diagnostics must never hide the original application error.
            pass

    def record_start(self) -> None:
        expected = str(self.expected_root) if self.expected_root is not None else "<not set>"
        self._append(
            f"[{_timestamp()}] START version={__version__}\n"
            f"interpreter={Path(sys.executable).resolve()}\n"
            f"cwd={Path.cwd().resolve()}\n"
            f"module={self.module_path}\n"
            f"expected_root={expected}\n"
        )

    def record_identity_ok(self) -> None:
        self._append(f"[{_timestamp()}] IDENTITY_OK\n")

    def record_exit(self, exit_code: int) -> None:
        self._append(f"[{_timestamp()}] EXIT code={exit_code}\n")

    def record_failure(self, formatted_traceback: str) -> None:
        self._append(f"[{_timestamp()}] ERROR\n{formatted_traceback.rstrip()}\n")


def _show_startup_error(formatted_traceback: str, log_path: Path | None) -> None:
    """Show a useful error under pythonw while retaining a stderr fallback."""
    try:
        from qtpy.QtWidgets import QApplication, QMessageBox

        application = QApplication.instance() or QApplication(sys.argv)
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Critical)
        msg.setWindowTitle("TOF-SIMS Studio - Startup Error")
        msg.setText("TOF-SIMS Studio could not start.")
        if log_path is not None:
            msg.setInformativeText(f"Diagnostic log: {log_path}")
        msg.setDetailedText(formatted_traceback)
        application.processEvents()
        msg.exec()
    except Exception:
        dialog_traceback = traceback.format_exc()
        message = (
            "TOF-SIMS Studio startup error dialog failed:\n"
            f"{dialog_traceback}\n"
            f"Original startup error:\n{formatted_traceback}\n"
        )
        if log_path is not None:
            message += f"Diagnostic log: {log_path}\n"
        # pythonw has no stderr, and a broken/missing Qt installation cannot
        # show QMessageBox. Keep the failure visible through the Windows API.
        if os.name == "nt":
            try:
                import ctypes

                ctypes.windll.user32.MessageBoxW(
                    None, message, "TOF-SIMS Studio - Startup Error", 0x10,
                )
                return
            except (OSError, AttributeError):
                pass
        if sys.stderr is not None:
            try:
                sys.stderr.write(message)
            except (OSError, ValueError):
                pass


def main() -> int:
    diagnostics = _StartupDiagnostics.fallback()
    start_recorded = False
    try:
        diagnostics = _StartupDiagnostics.capture()
        diagnostics.record_start()
        start_recorded = True
        _validate_import_identity(diagnostics.expected_root, diagnostics.module_path)
        diagnostics.record_identity_ok()

        if len(sys.argv) > 1:
            from tof_sims_studio.cli import main as cli_main

            exit_code = int(cli_main(sys.argv[1:]))
            diagnostics.record_exit(exit_code)
            return exit_code

        os.environ["QT_API"] = "pyside6"

        from qtpy.QtCore import QLocale, QSettings, Qt
        from qtpy.QtWidgets import QApplication

        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        app = QApplication(sys.argv)
        app.setApplicationName(APP_NAME)
        app.setApplicationVersion(__version__)
        app.setOrganizationName(APP_AUTHOR)
        from tof_sims_studio.ui.app_identity import application_icon

        icon = application_icon()
        if not icon.isNull():
            app.setWindowIcon(icon)

        from tof_sims_studio.ui.theme import configure_application_font

        configure_application_font()

        from tof_sims_studio.ui.main_window import MainWindow

        settings = QSettings(APP_NAME, APP_NAME)
        saved_language = settings.value("language", "")
        system_language = "zh_CN" if QLocale.system().name().lower().startswith("zh") else "en"
        language = str(saved_language or system_language)
        window = MainWindow(language=language, persist_language=True)
        window.showMaximized()
        exit_code = int(app.exec())
        diagnostics.record_exit(exit_code)
        return exit_code
    except Exception:
        formatted_traceback = traceback.format_exc()
        if not start_recorded:
            diagnostics.record_start()
        diagnostics.record_failure(formatted_traceback)
        _show_startup_error(formatted_traceback, diagnostics.log_path)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
