"""Background worker: stream a depth profile summary for interactive depth curves."""
from __future__ import annotations

from pathlib import Path
from copy import deepcopy

from qtpy.QtCore import QThread, Signal


class DepthProfileWorker(QThread):
    """Streams summarize_depth_profile() off the UI thread.

    Signals:
        result_ready: emitted with a DepthProfileSummary on success
        error_occurred: emitted with an error message string on failure
        progress_update: emitted with a short status string
        progress_percent: emitted with a 0-100 completion fraction
    """

    result_ready = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(str)
    progress_percent = Signal(int)

    def __init__(
        self,
        raw_path,
        n_mass_bins: int = 500,
        top_n_peaks: int = 12,
        representative_cycles=None,
        parent=None,
        *,
        windows=None,
        calibration=None,
    ):
        super().__init__(parent)
        self._raw_path = Path(raw_path)
        self._n_mass_bins = n_mass_bins
        self._top_n_peaks = top_n_peaks
        self._representative_cycles = representative_cycles
        self._windows = tuple(tuple(window) for window in windows) if windows is not None else None
        self._calibration = deepcopy(calibration)
        self.integration_evidence: dict | None = None

    def run(self) -> None:
        try:
            from tof_sims_studio.core.cancellation import (
                AnalysisCancelled,
                cancellable_progress,
            )
            from tof_sims_studio.pipeline.depth_profile import summarize_depth_profile

            self.progress_update.emit("Streaming depth profile...")
            progress = cancellable_progress(
                self.isInterruptionRequested,
                forward=lambda fraction: self.progress_percent.emit(int(fraction * 100)),
            )
            if self.isInterruptionRequested():
                return
            if self._windows is None:
                # Preserve the summary API for non-interactive callers.
                summary = summarize_depth_profile(
                    self._raw_path,
                    n_mass_bins=self._n_mass_bins,
                    top_n_peaks=self._top_n_peaks,
                    representative_cycles=self._representative_cycles,
                    progress_cb=progress,
                )
            else:
                from tof_sims_studio.pipeline.depth_profile import summarize_calibrated_depth_windows

                summary, evidence = summarize_calibrated_depth_windows(
                    self._raw_path,
                    self._windows,
                    calibration=self._calibration,
                    progress_cb=progress,
                    should_cancel=self.isInterruptionRequested,
                )
                self.integration_evidence = evidence
            if self.isInterruptionRequested():
                return
            self.result_ready.emit(summary)
        except AnalysisCancelled:
            return
        except Exception as exc:  # surfaced to the UI as a message
            self.error_occurred.emit(str(exc))
