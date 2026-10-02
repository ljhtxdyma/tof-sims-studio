"""Background worker: stream a per-cycle ion-image volume for one m/z (depth profiles)."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from qtpy.QtCore import QThread, Signal


class IonVolumeWorker(QThread):
    """Builds a (selected-cycles, H, W) ion volume for one m/z off the UI thread.

    Signals:
        result_ready: emitted with a DepthIonVolume on success
        error_occurred: emitted with an error message string on failure
        progress_update: emitted with a short status string
    """

    result_ready = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(str)

    def __init__(
        self, raw_path, mass: float, tolerance: float = 0.25, parent=None,
        *, calibration=None, max_cycles: int = 120, display_bounds=None,
    ):
        super().__init__(parent)
        self._raw_path = Path(raw_path)
        self._mass = float(mass)
        self._tolerance = float(tolerance)
        self._calibration = deepcopy(calibration)
        self._max_cycles = max_cycles
        self._display_bounds = tuple(display_bounds) if display_bounds is not None else None
        self.integration_evidence: dict | None = None

    def run(self) -> None:
        try:
            from tof_sims_studio.core.cancellation import AnalysisCancelled
            from tof_sims_studio.pipeline.report_volume import build_calibrated_ion_volume

            self.progress_update.emit("Streaming ion volume...")
            volume, evidence = build_calibrated_ion_volume(
                self._raw_path,
                mass=self._mass,
                tolerance=self._tolerance,
                lo=self._display_bounds[0] if self._display_bounds is not None else None,
                hi=self._display_bounds[1] if self._display_bounds is not None else None,
                calibration=self._calibration,
                max_cycles=self._max_cycles,
                should_cancel=self.isInterruptionRequested,
            )
            if self.isInterruptionRequested():
                return
            self.integration_evidence = evidence
            self.result_ready.emit(volume)
        except AnalysisCancelled:
            return
        except Exception as exc:  # surfaced to the UI as a message
            self.error_occurred.emit(str(exc))
