"""Background worker for running analysis tasks."""
from __future__ import annotations

from qtpy.QtCore import QThread, Signal

from tof_sims_studio.core.data_model import SpectrumDataset
import copy



class AnalysisWorker(QThread):
    """Thread worker for running analysis without blocking UI.

    Snapshots only the target cycle's data to minimize memory usage
    instead of copying the entire spectra cube.

    Signals:
        result_ready: Emitted with (analysis_name, result) on success
        error_occurred: Emitted with error message string on failure
    """

    result_ready = Signal(str, object)
    error_occurred = Signal(str)

    def __init__(
        self,
        dataset: SpectrumDataset,
        analysis_name: str,
        params: dict,
        parent=None,
    ):
        super().__init__(parent)
        cycle = params.get("cycle", 0)
        # Snapshot only the target cycle instead of the full cube
        if dataset.spectra_cube is not None and dataset.mass_axis is not None:
            max_cycle = dataset.spectra_cube.shape[0] - 1
            cycle = max(0, min(cycle, max_cycle))
            cube_slice = dataset.spectra_cube[cycle:cycle + 1].copy()
            self._snapshot = SpectrumDataset(
                metadata=copy.copy(dataset.metadata),
                mass_axis=dataset.mass_axis.copy(),
                spectra_cube=cube_slice,
            )
        else:
            self._snapshot = SpectrumDataset(
                metadata=copy.copy(dataset.metadata),
                mass_axis=None,
                spectra_cube=None,
            )
        self._analysis_name = analysis_name
        # Override cycle to 0; the snapshot always contains exactly 1 cycle at index 0.
        self._params = dict(params)
        self._params["cycle"] = 0

    def run(self) -> None:
        try:
            from tof_sims_studio.core.cancellation import (
                AnalysisCancelled,
                raise_if_cancelled,
            )

            name = self._analysis_name
            params = self._params

            # Entry checkpoint: a cancel requested before (or just after) the
            # thread starts must not launch a minutes-long sklearn fit whose
            # result will be discarded anyway. Single-shot sklearn fits
            # (PCA/KMeans/MCR/PeakSearch) have no mid-fit hook, so this is the
            # one point where interruption is honoured for these analyses.
            raise_if_cancelled(self.isInterruptionRequested)

            if name == "PCA":
                from tof_sims_studio.core.analysis.pca import run_pca
                result = run_pca(self._snapshot, **params)
            elif name == "KMeans":
                from tof_sims_studio.core.analysis.clustering import run_kmeans
                result = run_kmeans(self._snapshot, **params)
            elif name == "MCR":
                from tof_sims_studio.core.analysis.mcr import run_mcr
                result = run_mcr(self._snapshot, **params)
            elif name == "PeakSearch":
                from tof_sims_studio.core.analysis.peak_search import find_peaks
                result = find_peaks(self._snapshot, **params)
            else:
                self.error_occurred.emit(f"Unknown analysis: {name}")
                return

            raise_if_cancelled(self.isInterruptionRequested)
            self.result_ready.emit(name, result)

        except AnalysisCancelled:
            # Cancelling is not a failure: no result, and no error banner.
            return
        except Exception as e:
            self.error_occurred.emit(str(e))
