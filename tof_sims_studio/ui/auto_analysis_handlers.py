"""Auto-analysis and result-package handlers (moved out of MainWindow).

Dialog routing, background worker lifecycle and QC/result publication
for single-file and batch automatic analysis. Analysis itself stays in
``pipeline.auto_analyze`` and the worker.
"""
from __future__ import annotations

from pathlib import Path

from qtpy.QtWidgets import QFileDialog, QMessageBox

from tof_sims_studio.workers.auto_analysis_worker import AutoAnalysisWorker


class AutoAnalysisHandlersMixin:
    """Mixin for ``MainWindow``; relies on its widget and controller state."""

    def _auto_analyze_dialog(self) -> None:
        raw_path = self._current_raw_path()
        if raw_path is None:
            selected_path, _ = QFileDialog.getOpenFileName(
                self,
                self._tr("Select RAW File for Auto Analysis"),
                "",
                self._tr("RAW Files (*.raw);;All Files (*)"),
            )
            if not selected_path:
                return
            raw_path = Path(selected_path)

        output_root = QFileDialog.getExistingDirectory(
            self,
            self._tr("Select Analysis Output Folder"),
            str(raw_path.parent),
        )
        if not output_root:
            return

        self._run_auto_analysis(raw_path, Path(output_root))

    def _current_raw_path(self) -> Path | None:
        dataset = self._controller.dataset
        source = getattr(getattr(dataset, "metadata", None), "source_path", "")
        path = Path(source) if source else self._active_path
        if path is None or path.suffix.lower() != ".raw" or not path.exists():
            return None
        return path

    def _auto_analyze_folder_dialog(self) -> None:
        input_root = QFileDialog.getExistingDirectory(
            self,
            self._tr("Select RAW Input Folder"),
            "",
        )
        if not input_root:
            return

        output_root = QFileDialog.getExistingDirectory(
            self,
            self._tr("Select Batch Output Folder"),
            "",
        )
        if not output_root:
            return

        self._run_batch_auto_analysis(Path(input_root), Path(output_root))

    def _run_auto_analysis(self, raw_path: Path, output_root: Path) -> None:
        if self._auto_analysis_worker and self._auto_analysis_worker.isRunning():
            self._properties_panel.log(self._tr("Auto analysis is already running"))
            return
        source_scope = (
            "Auto analysis reads the original RAW file. Current cropping, "
            "normalization and mass filtering are not included."
        )
        self._status_bar.showMessage(self._tr(source_scope))
        self._properties_panel.log(self._tr(source_scope))
        self._publish_ui_record(
            operation_key="auto_analysis_source",
            title="Auto analysis",
            status="info",
            summary=source_scope,
            parameters={"Source": str(raw_path), "Current preprocessing included": False},
            provenance={"Source": str(raw_path), "Input": "Original RAW event records"},
        )
        self._task_progress.setRange(0, 0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._set_status_chip(self._qc_status, "ANALYZING", state="warning")
        self._workflow_panel.mark_analysis_running(f"{raw_path.name} | single")
        self._auto_analysis_worker = AutoAnalysisWorker("single", raw_path, output_root, self)
        self._auto_analysis_worker.result_ready.connect(self._on_auto_analysis_result)
        self._auto_analysis_worker.error_occurred.connect(self._on_auto_analysis_error)
        self._auto_analysis_worker.finished.connect(self._on_window_worker_finished)
        self._auto_analysis_worker.start()
        self._update_action_states()

    def _run_batch_auto_analysis(self, input_root: Path, output_root: Path) -> None:
        if self._auto_analysis_worker and self._auto_analysis_worker.isRunning():
            self._properties_panel.log(self._tr("Auto analysis is already running"))
            return
        self._status_bar.showMessage(self._tr("Running batch auto analysis..."))
        self._task_progress.setRange(0, 0)
        self._task_progress.show()
        self._cancel_task_button.show()
        self._set_status_chip(self._qc_status, "BATCH", state="warning")
        self._workflow_panel.mark_analysis_running(f"{input_root.name} | batch")
        self._auto_analysis_worker = AutoAnalysisWorker("batch", input_root, output_root, self)
        self._auto_analysis_worker.result_ready.connect(self._on_auto_analysis_result)
        self._auto_analysis_worker.error_occurred.connect(self._on_auto_analysis_error)
        self._auto_analysis_worker.finished.connect(self._on_window_worker_finished)
        self._auto_analysis_worker.start()
        self._update_action_states()

    def _on_auto_analysis_result(self, mode: str, result) -> None:
        # Cancelling retires the worker but cannot stop it mid-run, so a retired
        # worker still emits its result. Without this guard the cancelled run is
        # logged as a completed analysis and its QC is loaded into the dashboard.
        if self.sender() is not self._auto_analysis_worker:
            return
        self._finish_task_progress()
        if mode == "single":
            report_path = result.package.root / result.package.report
            status = result.status.value
            self._properties_panel.log(f"{self._tr('Auto analysis')} {status}: {report_path}")
            self._status_bar.showMessage(f"{self._tr('Auto analysis')} {status}")
            # Surface the QC JSON the pipeline just wrote (annotation / intake /
            # reference) into the QC dashboard. Each file is optional and any
            # read error degrades to a "not available" section, never a crash.
            self._load_qc_dashboard(result.package.root)
            self._show_main_view("qc")
            # The whole point of the run was the report — offer to open it
            # instead of leaving a path string in the status bar.
            if status == "completed" and report_path.exists():
                answer = QMessageBox.question(
                    self,
                    self._tr("Analysis complete"),
                    self._tr(
                        "The report package was written.\n\n{path}\n\nOpen the report folder?"
                    ).format(path=result.package.root),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if answer == QMessageBox.Yes:
                    self._open_path_in_file_manager(result.package.root)
        else:
            status = result.status
            self._properties_panel.log(
                f"{self._tr('Batch auto analysis')} {status}: {result.report_path}"
            )
            self._status_bar.showMessage(f"{self._tr('Batch auto analysis')} {status}")
        self._set_status_chip(self._qc_status, str(status).upper(), state="active")
        self._workflow_panel.mark_analysis_complete(str(status))
        self._update_action_states()

    @staticmethod
    def _open_path_in_file_manager(path) -> None:
        """Open a folder/file in the OS file manager (Explorer on Windows)."""
        import subprocess
        import sys as _sys

        try:
            if _sys.platform == "win32":
                subprocess.Popen(["explorer", str(path)])  # noqa: S603, S607
            elif _sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])  # noqa: S603, S607
            else:
                subprocess.Popen(["xdg-open", str(path)])  # noqa: S603, S607
        except OSError:
            pass  # best-effort convenience; failure is not worth a dialog

    def _load_qc_dashboard(self, package_root) -> None:
        """Read qc/*.json from a result package and feed the QC dashboard.

        Missing or malformed JSON degrades gracefully to a "not available"
        section; the completion handler never raises on QC read errors.
        """
        import json

        qc_dir = package_root / "qc"
        report: dict[str, dict | None] = {"annotation": None, "intake": None, "reference": None}
        for key, filename in (
            ("annotation", "peak_annotation.json"),
            ("intake", "qc_summary.json"),
            ("reference", "reference_comparison.json"),
        ):
            path = qc_dir / filename
            try:
                if path.exists():
                    report[key] = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:  # malformed JSON -> leave section as None
                self._properties_panel.log(
                    f"{self._tr('Warnings')}: QC {filename}: {exc}"
                )
        self._qc_dashboard.set_qc_report(report)

    def _on_auto_analysis_error(self, mode: str, message: str) -> None:
        # Same reason as _on_auto_analysis_result: a retired worker's late failure
        # must not overwrite the state of whatever the user started afterwards.
        if self.sender() is not self._auto_analysis_worker:
            return
        self._finish_task_progress()
        label = "Auto analysis failed" if mode == "single" else "Batch auto analysis failed"
        self._properties_panel.log(f"{self._tr(label)}: {message}")
        self._status_bar.showMessage(self._tr(label))
        self._set_status_chip(self._qc_status, "FAILED", state="danger")
        self._workflow_panel.mark_analysis_complete("failed")
        self._update_action_states()
