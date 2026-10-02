"""Tests for ApplicationController operations that are pure enough to unit test
(the qapp fixture in this package supplies a QApplication for the QObject)."""
import threading

import numpy as np
from qtpy.QtCore import QThread, Signal

from tof_sims_studio.app_controller import ApplicationController
from tof_sims_studio.core.annotation.calibration import fit_mass_calibration
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset


np.random.seed(42)  # deterministic test fixtures

def _dataset(mass_axis):
    meta = DatasetMetadata(
        source_path="/tmp/t.raw", instrument="test", polarity="Positive",
        pixel_size_um=1.0, image_shape=(2, 2), mass_range_amu=(2.0, 100.0),
        n_cycles=1, is_depth_profile=False, raw_metadata={},
    )
    cube = np.ones((1, 2, 2, mass_axis.size), dtype=float)
    return SpectrumDataset(metadata=meta, mass_axis=np.asarray(mass_axis, float), spectra_cube=cube)


class TestApplyMassCalibration:
    def test_identity_fit_leaves_mass_axis_unchanged(self):
        ctrl = ApplicationController()
        ctrl._dataset = _dataset(np.array([10.0, 20.0, 30.0]))
        fit = fit_mass_calibration([10.0, 20.0, 30.0], [10.0, 20.0, 30.0])
        ctrl.apply_mass_calibration(fit)
        assert np.allclose(ctrl.dataset.mass_axis, [10.0, 20.0, 30.0])

    def test_apply_transforms_mass_axis(self):
        ctrl = ApplicationController()
        axis = np.array([9.0, 19.0, 29.0])
        ctrl._dataset = _dataset(axis.copy())
        fit = fit_mass_calibration([9.0, 19.0, 29.0], [10.0, 20.0, 30.0])
        ctrl.apply_mass_calibration(fit)
        assert np.allclose(ctrl.dataset.mass_axis, fit.apply(axis))

    def test_apply_without_dataset_is_noop(self):
        ctrl = ApplicationController()
        fit = fit_mass_calibration([10.0, 20.0], [10.0, 20.0])
        ctrl.apply_mass_calibration(fit)  # must not raise
        assert ctrl.dataset is None


class TestImageOperations:
    def _loaded(self):
        ctrl = ApplicationController()
        axis = np.array([10.0, 20.0, 30.0, 40.0])
        cube = np.random.rand(1, 3, 3, axis.size) * 100.0
        ctrl._dataset = _dataset(axis)
        ctrl._dataset.spectra_cube = cube
        return ctrl

    def test_rgb_overlay_image_returns_rgb_uint8(self):
        ctrl = self._loaded()
        out = ctrl.rgb_overlay_image((10.0, 20.0, 30.0), tolerance=0.5)
        assert out.shape == (3, 3, 3)
        assert out.dtype == np.uint8

    def test_topographic_strip_image_returns_2d(self):
        ctrl = self._loaded()
        out = ctrl.topographic_strip_image(20.0, tolerance=0.5)
        assert out.shape == (3, 3)

    def test_image_ops_without_dataset_return_none(self):
        ctrl = ApplicationController()
        assert ctrl.rgb_overlay_image((10.0, 20.0, 30.0)) is None
        assert ctrl.topographic_strip_image(20.0) is None


class TestWorkerSupersession:
    def test_superseded_annotation_cannot_emit_into_new_dataset(
        self, monkeypatch, qapp
    ):
        created = []

        class GatedWorker(QThread):
            result_ready = Signal(object)
            error_occurred = Signal(str)
            progress_update = Signal(str)

            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)
                self.release = threading.Event()
                self.payload = f"request-{len(created) + 1}"
                created.append(self)

            def run(self):
                self.release.wait(5)
                self.result_ready.emit(self.payload)

        monkeypatch.setattr(
            "tof_sims_studio.app_controller.AnnotationWorker",
            GatedWorker,
        )
        controller = ApplicationController()
        received = []
        controller.annotation_ready.connect(received.append)

        controller.run_annotation("first.raw")
        controller.run_annotation("second.raw")
        assert len(created) == 2

        created[0].release.set()
        created[1].release.set()
        assert created[0].wait(5000)
        assert created[1].wait(5000)
        qapp.processEvents()

        assert received == ["request-2"]
        assert not controller.has_running_workers
        assert controller._annotation_worker is None
        assert controller._retired_workers == []

    def test_superseded_load_cannot_emit_late_summary_or_progress(
        self, monkeypatch, qapp
    ):
        created = []

        class GatedLoadWorker(QThread):
            result_ready = Signal(object)
            metadata_ready = Signal(object, str)
            total_spectrum_ready = Signal(object, object)
            total_spectrum_summary_ready = Signal(object)
            error_occurred = Signal(str)
            progress_update = Signal(int, int, str)

            def __init__(self, path, *_args, parent=None, **_kwargs):
                super().__init__(parent)
                self.path = str(path)
                self.release = threading.Event()
                created.append(self)

            def abort(self):
                return None

            def run(self):
                self.release.wait(5)
                self.progress_update.emit(100, 100, self.path)
                self.total_spectrum_summary_ready.emit(self.path)

        monkeypatch.setattr(
            "tof_sims_studio.app_controller.LoadWorker",
            GatedLoadWorker,
        )
        controller = ApplicationController()
        summaries = []
        progress = []
        controller.total_spectrum_summary_ready.connect(summaries.append)
        controller.progress_update.connect(
            lambda _current, _total, message: progress.append(message)
        )

        controller.load_file("old.raw")
        controller.load_file("new.raw")
        created[0].release.set()
        created[1].release.set()
        assert created[0].wait(5000)
        assert created[1].wait(5000)
        qapp.processEvents()

        assert summaries == ["new.raw"]
        assert progress == ["new.raw"]
