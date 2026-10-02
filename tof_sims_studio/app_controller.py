"""Application controller that mediates between UI widgets and core logic."""
from __future__ import annotations

from pathlib import Path
import time

import numpy as np
from qtpy.QtCore import QObject, QThread, Signal

from tof_sims_studio.core.data_model import SpectrumDataset
from collections import OrderedDict
from tof_sims_studio.workers.load_worker import LoadWorker
from tof_sims_studio.workers.analysis_worker import AnalysisWorker
from tof_sims_studio.workers.annotation_worker import AnnotationWorker

_ION_CACHE_MAX = 64


class ApplicationController(QObject):
    """Mediates between UI widgets, workers, and analysis functions."""

    dataset_loaded = Signal(object)
    metadata_loaded = Signal(object, str)
    total_spectrum_ready = Signal(object, object)  # (mass_axis, intensity)
    total_spectrum_summary_ready = Signal(object)
    dataset_replaced = Signal(object)
    error_occurred = Signal(str)
    progress_update = Signal(int, int, str)
    analysis_complete = Signal(str, object)
    annotation_ready = Signal(object)
    annotation_progress = Signal(str)
    worker_state_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dataset: SpectrumDataset | None = None
        self._load_worker: LoadWorker | None = None
        self._analysis_worker: AnalysisWorker | None = None
        self._annotation_worker: AnnotationWorker | None = None
        # Superseded workers may still be finishing non-cooperative scientific
        # kernels. Keep them alive until ``finished`` so they cannot emit stale
        # results into a new dataset or be destroyed while running.
        self._retired_workers: list[QThread] = []
        self._ion_cache: OrderedDict[tuple, np.ndarray] = OrderedDict()
        # Automatic annotation is computed from the vendor-header mass axis in
        # a separate worker.  Remember which transforms have already been
        # reconciled with the active in-memory dataset so a repeated signal can
        # never calibrate that axis twice.
        self._applied_mass_transform_ids: set[str] = set()

    def run_annotation(self, raw_path, polarity: str | None = None, top_n_peaks: int = 30) -> None:
        """Calibrate + annotate the total spectrum off the UI thread."""
        self._retire_current_worker("_annotation_worker")
        self._annotation_worker = AnnotationWorker(
            raw_path, polarity=polarity, top_n_peaks=top_n_peaks, parent=self
        )
        self._annotation_worker.result_ready.connect(self._on_annotation_result)
        self._annotation_worker.error_occurred.connect(self._on_worker_error)
        self._annotation_worker.progress_update.connect(self._on_annotation_progress)
        self._annotation_worker.finished.connect(self._on_worker_finished)
        self._annotation_worker.start()
        self.worker_state_changed.emit()

    def run_annotation_summary(
        self,
        summary,
        polarity: str | None = None,
        top_n_peaks: int = 30,
    ) -> None:
        """Annotate an already-streamed total spectrum without rereading RAW."""
        self._retire_current_worker("_annotation_worker")
        self._annotation_worker = AnnotationWorker(
            polarity=polarity,
            top_n_peaks=top_n_peaks,
            summary=summary,
            parent=self,
        )
        self._annotation_worker.result_ready.connect(self._on_annotation_result)
        self._annotation_worker.error_occurred.connect(self._on_worker_error)
        self._annotation_worker.progress_update.connect(self._on_annotation_progress)
        self._annotation_worker.finished.connect(self._on_worker_finished)
        self._annotation_worker.start()
        self.worker_state_changed.emit()

    @property
    def dataset(self) -> SpectrumDataset | None:
        return self._dataset

    @property
    def has_running_workers(self) -> bool:
        """Return whether controller-owned background workers are still running."""
        for worker in self._all_workers():
            try:
                if worker.isRunning():
                    return True
            except RuntimeError:
                continue
        return False

    def stop_workers(self, timeout_ms: int = 1500) -> bool:
        """Request controller-owned workers to stop; return True if all finished."""
        workers = self._all_workers()
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        for worker in workers:
            abort = getattr(worker, "abort", None)
            if callable(abort):
                abort()
            try:
                running = worker.isRunning()
            except RuntimeError:
                continue
            if not running:
                continue
            worker.requestInterruption()
            worker.quit()
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if remaining_ms:
                worker.wait(remaining_ms)

        return not self.has_running_workers

    def cancel_active_tasks(self) -> None:
        """Cooperatively cancel current tasks and ignore any late results."""
        for attribute in ("_load_worker", "_analysis_worker", "_annotation_worker"):
            self._retire_current_worker(attribute)
        self.worker_state_changed.emit()

    def _all_workers(self) -> list[QThread]:
        workers = [
            self._load_worker,
            self._analysis_worker,
            self._annotation_worker,
            *self._retired_workers,
        ]
        unique: list[QThread] = []
        for worker in workers:
            if worker is not None and worker not in unique:
                unique.append(worker)
        return unique

    def _retire_current_worker(self, attribute: str) -> None:
        worker = getattr(self, attribute)
        if worker is None:
            return
        try:
            running = worker.isRunning()
        except RuntimeError:
            running = False
        if running:
            abort = getattr(worker, "abort", None)
            if callable(abort):
                abort()
            worker.requestInterruption()
            if worker not in self._retired_workers:
                self._retired_workers.append(worker)
        setattr(self, attribute, None)
        self.worker_state_changed.emit()

    def _on_worker_finished(self) -> None:
        worker = self.sender()
        for attribute in ("_load_worker", "_analysis_worker", "_annotation_worker"):
            if getattr(self, attribute) is worker:
                setattr(self, attribute, None)
        if worker in self._retired_workers:
            self._retired_workers.remove(worker)
        if isinstance(worker, QThread):
            worker.deleteLater()
        self.worker_state_changed.emit()

    def _is_current_worker(self, worker: object) -> bool:
        return worker in (
            self._load_worker,
            self._analysis_worker,
            self._annotation_worker,
        )

    def _on_worker_error(self, message: str) -> None:
        if self._is_current_worker(self.sender()):
            self.error_occurred.emit(message)

    def _on_annotation_result(self, result) -> None:
        if self.sender() is self._annotation_worker:
            self.annotation_ready.emit(result)

    def _on_annotation_progress(self, message: str) -> None:
        if self.sender() is self._annotation_worker:
            self.annotation_progress.emit(message)

    def load_file(self, path: Path, n_mass_bins: int = 500) -> None:
        """Start loading a file in a background thread."""
        # Loading a different dataset invalidates analysis/annotation work from
        # the previous one. Retire those threads without blocking the UI; their
        # signals are ignored by the guarded slots above.
        self._retire_current_worker("_load_worker")
        self._retire_current_worker("_analysis_worker")
        self._retire_current_worker("_annotation_worker")

        self._load_worker = LoadWorker(path, n_mass_bins=n_mass_bins, parent=self)
        self._load_worker.result_ready.connect(self._on_loaded)
        self._load_worker.metadata_ready.connect(self._on_metadata_loaded)
        self._load_worker.total_spectrum_ready.connect(self._on_total_spectrum_ready)
        self._load_worker.total_spectrum_summary_ready.connect(
            self._on_total_spectrum_summary_ready
        )
        self._load_worker.error_occurred.connect(self._on_worker_error)
        self._load_worker.progress_update.connect(self._on_load_progress)
        self._load_worker.finished.connect(self._on_worker_finished)
        self._load_worker.start()
        self.worker_state_changed.emit()

    def _on_loaded(self, dataset) -> None:
        if self.sender() is not self._load_worker:
            return
        self._dataset = dataset
        self._applied_mass_transform_ids.clear()
        self._ion_cache.clear()
        self.dataset_loaded.emit(dataset)

    def _on_metadata_loaded(self, dataset, message: str) -> None:
        if self.sender() is not self._load_worker:
            return
        self._dataset = dataset
        self._applied_mass_transform_ids.clear()
        self._ion_cache.clear()
        self.metadata_loaded.emit(dataset, message)

    def _on_total_spectrum_ready(self, mass_axis, intensity) -> None:
        if self.sender() is self._load_worker:
            self.total_spectrum_ready.emit(mass_axis, intensity)

    def _on_total_spectrum_summary_ready(self, summary) -> None:
        if self.sender() is self._load_worker:
            self.total_spectrum_summary_ready.emit(summary)

    def _on_load_progress(self, current: int, total: int, message: str) -> None:
        if self.sender() is self._load_worker:
            self.progress_update.emit(current, total, message)

    # --- Ion image caching ---

    def get_ion_image(
        self, mass: float, tolerance: float = 0.1, cycle: int = 0
    ) -> np.ndarray | None:
        """Get an ion image, using an LRU cache for repeated queries."""
        if self._dataset is None:
            return None
        key = (round(mass, 4), round(tolerance, 4), cycle)
        if key in self._ion_cache:
            self._ion_cache.move_to_end(key)
            return self._ion_cache[key]
        img = self._dataset.get_ion_image(mass, tolerance, cycle)
        if img is not None:
            self._ion_cache[key] = img
            if len(self._ion_cache) > _ION_CACHE_MAX:
                self._ion_cache.popitem(last=False)
        return img

    # --- Preprocessing ---

    def apply_normalize_tic(self) -> None:
        from tof_sims_studio.core.preprocessing.normalization import normalize_tic

        if self._dataset is None:
            return
        self._dataset = normalize_tic(self._dataset)
        self._publish_dataset_replacement()

    def apply_mass_filter(self, low: float, high: float) -> None:
        from tof_sims_studio.core.preprocessing.mass_filter import filter_mass_range

        if self._dataset is None:
            return
        self._dataset = filter_mass_range(self._dataset, low=low, high=high)
        self._publish_dataset_replacement()

    def apply_crop(self, mask: np.ndarray) -> None:
        from tof_sims_studio.core.preprocessing.crop import apply_mask_to_dataset

        if self._dataset is None:
            return
        self._dataset = apply_mask_to_dataset(self._dataset, mask)
        self._publish_dataset_replacement()

    def _publish_dataset_replacement(self) -> None:
        """Invalidate work from the previous scientific revision before routing it."""
        self._retire_current_worker("_analysis_worker")
        self._retire_current_worker("_annotation_worker")
        self._ion_cache.clear()
        self.dataset_replaced.emit(self._dataset)

    def has_applied_mass_transform(self, transform_id: str) -> bool:
        """Return whether ``transform_id`` already defines the active mass axis."""
        return str(transform_id) in self._applied_mass_transform_ids

    def apply_mass_calibration(self, fit, *, transform_id: str | None = None) -> bool:
        """Remap the dataset's mass axis through a fitted calibration (no-op if
        no dataset / mass axis is loaded).

        ``transform_id`` is used by asynchronous automatic calibration to make
        delivery idempotent.  Manual calibration intentionally omits it so a
        user-approved fit always creates a new scientific revision.
        """
        if self._dataset is None or self._dataset.mass_axis is None:
            return False
        normalized_id = str(transform_id) if transform_id is not None else None
        if normalized_id is not None and normalized_id in self._applied_mass_transform_ids:
            return False

        original = np.asarray(self._dataset.mass_axis, dtype=np.float64)
        transformed = np.asarray(fit.apply(original), dtype=np.float64)
        if transformed.shape != original.shape:
            raise ValueError("mass calibration changed the mass-axis shape")
        if not np.all(np.isfinite(transformed)):
            raise ValueError("mass calibration produced non-finite mass values")
        if transformed.size > 1 and np.any(np.diff(transformed) < -1.0e-12):
            raise ValueError("mass calibration produced a non-monotonic mass axis")

        if normalized_id is not None:
            self._applied_mass_transform_ids.add(normalized_id)
            if np.array_equal(transformed, original):
                return False

        self._dataset.mass_axis = transformed
        self._publish_dataset_replacement()
        return True

    # --- Analysis (background workers) ---

    def _run_analysis_async(self, name: str, params: dict) -> None:
        """Run an analysis task in a background thread."""
        if self._dataset is None:
            return
        self._retire_current_worker("_analysis_worker")
        self._analysis_worker = AnalysisWorker(self._dataset, name, params, parent=self)
        self._analysis_worker.result_ready.connect(self._on_analysis_result)
        self._analysis_worker.error_occurred.connect(self._on_worker_error)
        self._analysis_worker.finished.connect(self._on_worker_finished)
        self._analysis_worker.start()
        self.worker_state_changed.emit()

    def _on_analysis_result(self, name: str, result) -> None:
        if self.sender() is self._analysis_worker:
            self.analysis_complete.emit(name, result)

    # --- Image Viewer operations ---

    def rgb_overlay_image(
        self, masses, *, tolerance: float = 0.25, cycle: int = 0
    ) -> np.ndarray | None:
        """Composite three ion images (R, G, B masses) into an RGB image."""
        from tof_sims_studio.core.imaging.operations import rgb_overlay

        if self._dataset is None:
            return None
        images = [self.get_ion_image(float(m), tolerance, cycle) for m in masses]
        if any(image is None for image in images):
            return None
        return rgb_overlay(images[0], images[1], images[2])

    def image_math_result(
        self,
        op: str,
        left_mass: float,
        *,
        right_mass: float | None = None,
        scalar: float | None = None,
        tolerance: float = 0.25,
        cycle: int = 0,
    ) -> np.ndarray | None:
        """Image arithmetic between two ion images, or an image and a scalar."""
        from tof_sims_studio.core.imaging.operations import image_op, scalar_op

        if self._dataset is None:
            return None
        left = self.get_ion_image(float(left_mass), tolerance, cycle)
        if left is None:
            return None
        if right_mass is not None:
            right = self.get_ion_image(float(right_mass), tolerance, cycle)
            if right is None:
                return None
            return image_op(left, right, op)
        if scalar is not None:
            return scalar_op(left, op, float(scalar))
        return None

    def topographic_strip_image(
        self,
        species_mass: float,
        *,
        tolerance: float = 0.25,
        cycle: int = 0,
        scale: float = 100.0,
    ) -> np.ndarray | None:
        """Topographic-strip image of a species against the total ion image."""
        from tof_sims_studio.core.imaging.operations import topographic_strip

        if self._dataset is None:
            return None
        species = self.get_ion_image(float(species_mass), tolerance, cycle)
        total = self._dataset.get_tic_image(cycle)
        if species is None or total is None:
            return None
        return topographic_strip(species, total, scale=scale)

    def linescan_profile(
        self,
        mass: float,
        start,
        end,
        *,
        width: int = 1,
        tolerance: float = 0.25,
        cycle: int = 0,
    ):
        """Intensity profile of an ion image along a line. Returns (dist, intensity)."""
        from tof_sims_studio.core.imaging.operations import linescan

        if self._dataset is None:
            return None
        image = self.get_ion_image(float(mass), tolerance, cycle)
        if image is None:
            return None
        return linescan(image, start, end, width=width)

    def run_peak_search(self, cycle: int = 0, min_height_fraction: float = 0.005) -> list[dict]:
        # Peak search is fast enough to run synchronously.
        from tof_sims_studio.core.analysis.peak_search import find_peaks

        if self._dataset is None:
            return []
        return find_peaks(self._dataset, cycle=cycle, min_height_fraction=min_height_fraction)

    def run_pca_analysis(self, n_components: int = 5, cycle: int = 0) -> None:
        self._run_analysis_async("PCA", {"n_components": n_components, "cycle": cycle})

    def run_kmeans_analysis(self, n_clusters: int = 5, cycle: int = 0) -> None:
        self._run_analysis_async("KMeans", {"n_clusters": n_clusters, "cycle": cycle})

    def run_mcr_analysis(self, n_components: int = 3, cycle: int = 0) -> None:
        self._run_analysis_async("MCR", {"n_components": n_components, "cycle": cycle})
