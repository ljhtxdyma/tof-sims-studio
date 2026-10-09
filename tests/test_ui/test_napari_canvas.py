"""Tests for napari canvas widget."""

import os

import numpy as np
import pytest

from tof_sims_studio.ui.napari_canvas import NapariCanvas

# napari's QtViewer needs a real OpenGL context; the offscreen platform has
# none (its QOpenGLWidget cannot create a context), so every test here fails
# at canvas construction. Native window sessions (QT_QPA_PLATFORM=windows)
# provide the GPU rendering evidence for this module.
pytestmark = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen",
    reason="napari canvas requires an OpenGL context; offscreen runs cannot produce rendering evidence",
)


class TestNapariCanvas:
    def test_create_canvas_instantiates_viewer(self):
        """Canvas creation should instantiate a napari ViewerModel."""
        canvas = NapariCanvas()
        assert canvas.viewer is not None
        assert len(canvas.viewer.layers) == 0

    def test_canvas_shows_orientation_axes_and_scale_bar(self):
        """The viewer should show a 3D orientation gizmo and a scale bar so users
        can read axis directions and feature sizes (learned from ToF_SIMS_Viewer)."""
        canvas = NapariCanvas()
        assert canvas.viewer.axes.visible is True
        assert canvas.viewer.scale_bar.visible is True

    def test_add_layer_increases_count(self):
        """Adding a layer should increase viewer layer count."""
        canvas = NapariCanvas()
        canvas.add_image(np.zeros((10, 10)))
        assert len(canvas.viewer.layers) == 1

    def test_first_layer_fits_camera_to_image_extent(self, qapp):
        """A stale camera extent must not leave a fresh ion image tiny in a
        corner: the first added layer triggers a view fit."""
        canvas = NapariCanvas()
        canvas.resize(800, 600)  # sized canvas -> fit can run immediately
        canvas.viewer.camera.center = (0.0, 5000.0, 5000.0)
        canvas.viewer.camera.zoom = 0.001

        canvas.add_image(np.zeros((256, 256)), scale=(2.34, 2.34))

        center = tuple(canvas.viewer.camera.center)
        assert abs(center[-2] - 256 * 2.34 / 2) < 100.0
        assert abs(center[-1] - 256 * 2.34 / 2) < 100.0
        assert canvas.viewer.camera.zoom > 0.01

    def test_first_layer_fit_defers_while_canvas_has_no_size(self, qapp):
        """A sizeless (hidden tab) canvas must not produce a degenerate zoom;
        the fit is deferred until a real resize arrives."""
        canvas = NapariCanvas()
        canvas.viewer.camera.center = (0.0, 5000.0, 5000.0)
        canvas.viewer.camera.zoom = 0.001
        # Simulate a hidden tab page reporting no usable geometry.
        canvas._has_fit_size = lambda: False

        canvas.add_image(np.zeros((256, 256)), scale=(2.34, 2.34))

        assert canvas._pending_fit  # deferred
        # napari auto-fits the first layer; on a hidden GL canvas that yields a
        # degenerate zoom.  Simulate that so the deferred fit must correct it.
        canvas.viewer.camera.center = (0.0, 5000.0, 5000.0)
        canvas.viewer.camera.zoom = 0.04

        del canvas._has_fit_size  # restore the real geometry check
        canvas.show()  # hidden tab page becomes current -> pending fit runs
        qapp.processEvents()

        assert not canvas._pending_fit
        center = tuple(canvas.viewer.camera.center)
        assert abs(center[-2] - 256 * 2.34 / 2) < 100.0
        assert canvas.viewer.camera.zoom > 0.1  # corrected, not degenerate

    def test_pending_fit_reruns_when_hidden_canvas_is_shown(self, qapp):
        """A fit attempted while the tab page is hidden can use stale geometry,
        so showing the canvas must re-fit the first layer."""
        canvas = NapariCanvas()
        canvas.resize(800, 600)
        canvas.viewer.camera.center = (0.0, 5000.0, 5000.0)
        canvas.viewer.camera.zoom = 0.001

        canvas.add_image(np.zeros((256, 256)), scale=(2.34, 2.34))

        assert canvas._pending_fit  # hidden: refit scheduled
        canvas.show()
        qapp.processEvents()

        assert not canvas._pending_fit
        assert canvas.viewer.camera.zoom > 0.01

    def test_calibrated_image_scale_and_world_pixel_probe(self):
        canvas = NapariCanvas()
        layer = canvas.add_image(
            np.zeros((5, 6)),
            scale=(2.0, 2.0),
            units=("µm", "µm"),
        )
        layer.translate = (10.0, 20.0)
        canvas.viewer.cursor.position = (12.0, 24.0)
        seen = []
        canvas.pixel_clicked.connect(lambda x, y: seen.append((x, y)))

        canvas._emit_pixel_at_cursor()

        np.testing.assert_allclose(layer.scale, (2.0, 2.0))
        assert seen == [(2, 1)]
        assert canvas.viewer.dims.axis_labels == ("Y (µm)", "X (µm)")

    def test_uncalibrated_image_uses_named_pixel_axes(self):
        canvas = NapariCanvas()

        canvas.add_image(np.zeros((5, 6)))

        assert canvas.viewer.dims.axis_labels == ("Y (px)", "X (px)")

    @pytest.mark.parametrize("shape,rgb", [
        ((4, 8), False), ((2, 4, 8), False),
        ((4, 8, 3), True), ((2, 4, 8, 4), True),
    ])
    def test_pixel_probe_uses_spatial_bounds_for_scalar_and_rgb_layers(self, shape, rgb):
        canvas = NapariCanvas()
        ndim = len(shape) - int(rgb)
        layer = canvas.viewer.add_image(np.zeros(shape), rgb=rgb, scale=(2.0,) * ndim)
        layer.translate = (10.0,) * ndim
        seen = []
        canvas.pixel_clicked.connect(lambda x, y: seen.append((x, y)))

        for y, x in ((1, 5), (4, 5), (1, 8)):
            data_position = (0,) * (ndim - 2) + (y, x)
            canvas.viewer.cursor.position = layer.data_to_world(data_position)
            canvas._emit_pixel_at_cursor()

        assert seen == [(5, 1)]

    def test_clear_layers_removes_all(self):
        """Clear method should remove all layers."""
        canvas = NapariCanvas()
        canvas.add_image(np.zeros((10, 10)))
        canvas.add_image(np.ones((10, 10)))
        assert len(canvas.viewer.layers) == 2
        canvas.clear_layers()
        assert len(canvas.viewer.layers) == 0

    def test_add_volume_switches_to_3d_display(self):
        """Adding a volume should create a 3D napari image layer."""
        canvas = NapariCanvas()

        layer = canvas.add_volume(
            np.ones((3, 4, 5), dtype=np.float32),
            name="Ga+ volume",
            contrast_limits=(0.0, 1.0),
        )

        assert layer.name == "Ga+ volume"
        assert len(canvas.viewer.layers) == 1
        assert canvas.viewer.dims.ndisplay == 3
        assert canvas.viewer.dims.axis_labels == ("Z (slice)", "Y (px)", "X (px)")

    def test_volume_accepts_semantic_cycle_axes(self):
        canvas = NapariCanvas()

        canvas.add_volume(
            np.ones((3, 4, 5), dtype=np.float32),
            name="Ga+ volume",
            scale=(1.0, 2.0, 2.0),
            units=("cycle", "µm", "µm"),
            axis_labels=("Cycle", "Y (µm)", "X (µm)"),
        )

        assert canvas.viewer.dims.axis_labels == ("Cycle", "Y (µm)", "X (µm)")

    def test_camera_preset_round_trips_to_json(self, tmp_path):
        """Camera presets should be serializable for reproducible 3D views."""
        canvas = NapariCanvas()
        path = tmp_path / "view_preset.json"

        canvas.apply_camera_preset(
            {
                "ndisplay": 3,
                "angles": [25.0, -35.0, 10.0],
                "zoom": 1.7,
                "center": [1.0, 2.0, 3.0],
            }
        )
        saved = canvas.save_camera_preset(path)
        canvas.apply_camera_preset({"ndisplay": 2, "zoom": 0.5})

        loaded = canvas.load_camera_preset(path)

        assert saved["ndisplay"] == 3
        assert loaded["ndisplay"] == 3
        assert canvas.viewer.dims.ndisplay == 3
        assert loaded["zoom"] == 1.7

    def test_record_turntable_writes_animation(self, tmp_path, monkeypatch):
        """Turntable export should write captured viewer frames to an animation."""
        canvas = NapariCanvas()
        path = tmp_path / "turntable.gif"

        monkeypatch.setattr(
            canvas._qt_viewer,
            "screenshot",
            lambda **kwargs: np.zeros((2, 2, 4), dtype=np.uint8),
        )

        written = canvas.record_turntable(path, frames=3, degrees=90)

        assert written == 3
        assert path.exists()
