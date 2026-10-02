"""Visible-result routing and CPU fallbacks for viewer-dependent actions."""
from __future__ import annotations

import numpy as np

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.ui.main_window import MainWindow


def _dense_dataset(*, cycles: int = 2) -> SpectrumDataset:
    axis = np.array([10.0, 20.0, 30.0, 40.0])
    metadata = DatasetMetadata(
        source_path="sample.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(3, 4),
        mass_range_amu=(10.0, 40.0),
        n_cycles=cycles,
        is_depth_profile=cycles > 1,
        raw_metadata={},
    )
    cube = np.arange(cycles * 3 * 4 * axis.size, dtype=float).reshape(
        cycles, 3, 4, axis.size
    )
    return SpectrumDataset(metadata=metadata, mass_axis=axis, spectra_cube=cube)


def test_linescan_routes_the_result_to_profiles(monkeypatch):
    window = MainWindow()
    window.controller._dataset = _dense_dataset()
    monkeypatch.setattr(
        window,
        "_prompt_form",
        lambda *_args, **_kwargs: {
            "mass": 20.0,
            "r0": 1,
            "c0": 0,
            "r1": 1,
            "c1": 3,
            "w": 1,
            "tol": 0.25,
        },
    )
    monkeypatch.setattr(
        window.controller,
        "linescan_profile",
        lambda *_args, **_kwargs: (
            np.arange(4, dtype=float),
            np.array([1.0, 2.0, 3.0, 4.0]),
        ),
    )

    window._on_linescan()

    assert window._view_stack.currentWidget() is window._views["profiles"]
    assert window._depth_panel.ax.get_title() == "Linescan"
    assert window._depth_panel.ax.get_yscale() == "linear"
    np.testing.assert_array_equal(
        window._depth_panel.ax.lines[0].get_ydata(), [1.0, 2.0, 3.0, 4.0]
    )
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "linescan"
    assert dict(record.results)["Samples"] == 4
    assert record.evidence_rows[0] == (0.0, 1.0)


def test_rgb_overlay_publishes_auditable_result(monkeypatch):
    window = MainWindow()
    window.controller._dataset = _dense_dataset(cycles=1)

    class FakeCanvas:
        def __init__(self):
            self.rgb = None

        def add_rgb_image(self, image, *, name, **_kwargs):
            self.rgb = (name, image)

    window._napari_canvas = FakeCanvas()
    monkeypatch.setattr(
        window,
        "_prompt_form",
        lambda *_args, **_kwargs: {"r": 10.0, "g": 20.0, "b": 30.0, "tol": 0.25},
    )

    window._on_rgb_overlay()

    assert window._napari_canvas.rgb is not None
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "rgb_overlay"
    assert record.status == "success"
    assert dict(record.parameters)["Red peak"] == 10.0


def test_image_math_publishes_auditable_result(monkeypatch):
    window = MainWindow()
    window.controller._dataset = _dense_dataset(cycles=1)

    class FakeCanvas:
        def __init__(self):
            self.images = []

        def add_image(self, image, *, name, **_kwargs):
            self.images.append((name, image))

    window._napari_canvas = FakeCanvas()
    monkeypatch.setattr(
        window,
        "_prompt_form",
        lambda *_args, **_kwargs: {
            "left": 20.0,
            "op": "divide",
            "mode": "scalar",
            "right": 2.0,
            "tol": 0.25,
        },
    )
    monkeypatch.setattr(
        window.controller,
        "image_math_result",
        lambda *_args, **_kwargs: np.ones((3, 4), dtype=float),
    )

    window._on_image_math()

    assert window._napari_canvas.images
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "image_math"
    assert record.status == "success"
    assert dict(record.parameters)["op"] == "divide"


def test_topographic_strip_publishes_auditable_result(monkeypatch):
    window = MainWindow()
    window.controller._dataset = _dense_dataset(cycles=1)

    class FakeCanvas:
        def __init__(self):
            self.images = []

        def add_image(self, image, *, name, **_kwargs):
            self.images.append((name, image))

    window._napari_canvas = FakeCanvas()
    monkeypatch.setattr(
        window,
        "_prompt_form",
        lambda *_args, **_kwargs: {"species": 20.0, "scale": 100.0, "tol": 0.25},
    )
    monkeypatch.setattr(
        window.controller,
        "topographic_strip_image",
        lambda *_args, **_kwargs: np.ones((3, 4), dtype=float),
    )

    window._on_topographic_strip()

    assert window._napari_canvas.images
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "topographic_strip"
    assert record.status == "success"
    assert dict(record.parameters)["species"] == 20.0


def test_roi_crop_masks_dataset_and_publishes_auditable_result(monkeypatch):
    window = MainWindow()
    window.controller._dataset = _dense_dataset(cycles=1)
    monkeypatch.setattr(
        window,
        "_prompt_roi_crop_options",
        lambda _dataset: {
            "mode": "rectangle",
            "x0": 1,
            "x1": 3,
            "y0": 1,
            "y1": 3,
        },
    )

    window._on_roi_crop_dialog()

    cropped = window.controller.dataset.spectra_cube
    assert cropped[0, 0, 0, :].sum() == 0
    assert cropped[0, 1, 1, :].sum() > 0
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "roi_crop"
    assert record.status == "success"
    assert dict(record.results)["Retained pixels"] == 4
    assert dict(record.parameters)["Mode"] == "rectangle"


def test_pixel_click_routes_the_result_to_spectrum():
    window = MainWindow()
    dataset = _dense_dataset(cycles=1)
    window.controller._dataset = dataset
    window._show_main_view("peaks")

    window._on_pixel_clicked(1, 2)

    assert window._view_stack.currentWidget() is window._views["spectrum"]
    np.testing.assert_array_equal(
        window._spec_intensity, dataset.get_spectrum(1, 2, cycle=0)
    )
    assert "Pixel (1, 2)" in window.spectrum_panel.ax.get_title()


def test_cycle_change_keeps_cpu_spectrum_working_without_opengl():
    window = MainWindow()
    dataset = _dense_dataset(cycles=2)
    window.controller._dataset = dataset
    window._napari_unavailable_reason = "no OpenGL context"
    window._setup_cycle_slider(dataset)

    window._on_cycle_changed(1)

    expected = dataset.spectra_cube[1].sum(axis=(0, 1))
    np.testing.assert_array_equal(window._spec_intensity, expected)
    np.testing.assert_array_equal(
        window.spectrum_panel.ax.lines[0].get_ydata(), expected
    )
    assert window._cycle_label.text() == "1"
    assert "unavailable" in window._status_bar.currentMessage().lower()


def test_result_image_fails_closed_when_viewer_is_unavailable():
    window = MainWindow()
    window._napari_unavailable_reason = "no OpenGL context"

    displayed = window._add_result_image(np.ones((2, 2)), "result")

    assert displayed is False
    assert window._view_stack.currentWidget() is window._views["images"]
    assert "unavailable" in window._status_bar.currentMessage().lower()
    assert "unavailable" in window._images_view._placeholder.text().lower()


def test_analysis_result_does_not_escape_viewer_initialization_failure():
    window = MainWindow()
    window._napari_unavailable_reason = "no OpenGL context"

    class PCAResult:
        scores = np.ones((1, 2, 2, 1), dtype=float)
        explained_variance_ratio = np.array([1.0])

        @staticmethod
        def get_score_image(_index):
            return np.ones((2, 2), dtype=float)

    window._on_analysis_complete("PCA", PCAResult())

    assert window._view_stack.currentWidget() is window._views["images"]
    assert "unavailable" in window._status_bar.currentMessage().lower()
