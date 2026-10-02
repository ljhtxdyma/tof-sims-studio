"""Background workers for long-running automatic analysis tasks."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from qtpy.QtCore import QThread, Signal

AnalysisMode = Literal["single", "batch"]


class AutoAnalysisWorker(QThread):
    """Run auto-analysis pipelines outside the GUI thread."""

    result_ready = Signal(str, object)
    error_occurred = Signal(str, str)

    def __init__(
        self,
        mode: AnalysisMode,
        input_path: Path,
        output_root: Path,
        parent=None,
    ):
        super().__init__(parent)
        self._mode = mode
        self._input_path = Path(input_path)
        self._output_root = Path(output_root)

    @property
    def mode(self) -> AnalysisMode:
        return self._mode

    def run(self) -> None:
        try:
            from tof_sims_studio.core.cancellation import AnalysisCancelled

            if self._mode == "single":
                import tof_sims_studio.pipeline as pipeline

                result = pipeline.run_auto_analysis(
                    self._input_path,
                    output_root=self._output_root,
                    should_cancel=self.isInterruptionRequested,
                )
            elif self._mode == "batch":
                import tof_sims_studio.pipeline as pipeline

                result = pipeline.run_batch_auto_analysis(
                    [self._input_path],
                    output_root=self._output_root,
                    should_cancel=self.isInterruptionRequested,
                )
            else:  # pragma: no cover - guarded by the type and constructor usage
                raise ValueError(f"Unknown auto-analysis mode: {self._mode}")
        except AnalysisCancelled:
            # Cancelling is not a failure: emit nothing and let ``finished``
            # re-enable the UI; a partial package is never reported as done.
            return
        except Exception as exc:
            self.error_occurred.emit(self._mode, str(exc))
            return

        self.result_ready.emit(self._mode, result)


class PluginHealthWorker(QThread):
    """Probe optional plugin runtimes without freezing the workbench."""

    result_ready = Signal(object)
    error_occurred = Signal(str)

    def run(self) -> None:
        try:
            from tof_sims_studio.plugins import plugin_health_report

            # An explicit user refresh must probe the current environment rather
            # than replaying the process-local 15 minute cache.
            self.result_ready.emit(plugin_health_report(use_cache=False))
        except Exception as exc:
            self.error_occurred.emit(str(exc))
