"""Background worker: calibrate + annotate a total spectrum for the interactive GUI."""
from __future__ import annotations

from pathlib import Path

from qtpy.QtCore import QThread, Signal


class AnnotationWorker(QThread):
    """Runs high-resolution calibration + formula annotation off the UI thread.

    Signals:
        result_ready: emitted with an InteractiveAnnotation on success
        error_occurred: emitted with an error message string on failure
        progress_update: emitted with a short status string
    """

    result_ready = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(str)

    def __init__(
        self,
        raw_path=None,
        polarity: str | None = None,
        top_n_peaks: int = 30,
        *,
        summary=None,
        parent=None,
    ):
        super().__init__(parent)
        self._raw_path = Path(raw_path) if raw_path is not None else None
        self._summary = summary
        self._polarity = polarity
        self._top_n_peaks = top_n_peaks

    def run(self) -> None:
        try:
            from tof_sims_studio.core.cancellation import AnalysisCancelled
            from tof_sims_studio.pipeline.peak_annotation import (
                annotate_spectrum_summary,
                annotate_total_spectrum,
            )

            self.progress_update.emit("Calibrating and annotating spectrum...")
            if self._summary is not None:
                result = annotate_spectrum_summary(
                    self._summary,
                    polarity=self._polarity,
                    top_n_peaks=self._top_n_peaks,
                    should_cancel=self.isInterruptionRequested,
                )
            else:
                result = annotate_total_spectrum(
                    self._raw_path,
                    polarity=self._polarity,
                    top_n_peaks=self._top_n_peaks,
                    should_cancel=self.isInterruptionRequested,
                )
            self.result_ready.emit(result)
        except AnalysisCancelled:
            # Cancelling is not a failure: no result, and no error banner.
            self.progress_update.emit("Annotation cancelled")
            return
        except Exception as exc:  # surfaced to the UI as a message
            self.error_occurred.emit(str(exc))
