"""Background worker: build an XZ cross-section for one m/z (depth profiles)."""
from __future__ import annotations

from pathlib import Path

from qtpy.QtCore import QThread, Signal


class CrossSectionWorker(QThread):
    """Builds an XZ cross-section for one m/z off the UI thread.

    Signals:
        result_ready: emitted with a CrossSectionResult on success
        error_occurred: emitted with an error message string on failure
        progress_update: emitted with a short status string
    """

    result_ready = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(str)

    def __init__(self, raw_path, mass: float, tolerance: float = 0.25, parent=None):
        super().__init__(parent)
        self._raw_path = Path(raw_path)
        self._mass = float(mass)
        self._tolerance = float(tolerance)

    def run(self) -> None:
        try:
            from tof_sims_studio.core.cancellation import AnalysisCancelled
            from tof_sims_studio.pipeline.cross_section import build_cross_section

            self.progress_update.emit("Streaming cross-section...")
            result = build_cross_section(
                self._raw_path,
                self._mass,
                tolerance=self._tolerance,
                ion_label=f"m/z {self._mass:.3f}",
                # Without this the two streaming passes run to completion no matter
                # what, so requestInterruption() could not stop a job on a 500 MB RAW.
                should_cancel=self.isInterruptionRequested,
            )
            self.result_ready.emit(result)
        except AnalysisCancelled:
            # The user asked for this; it is not a failure and must not be reported
            # as one. No result is emitted, so nothing partial reaches the UI.
            return
        except Exception as exc:  # surfaced to the UI as a message
            self.error_occurred.emit(str(exc))
