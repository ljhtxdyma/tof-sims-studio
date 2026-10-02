"""Report screenshots must contain the volume at every exported angle."""
import json
import os
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.reporting import volume_render


@pytest.mark.parametrize("fail_capture", [False, True])
@pytest.mark.parametrize("initial_visible", [False, True])
def test_turntable_labels_restore_all_overlay_state_after_success_or_failure(
    fail_capture, initial_visible,
):
    from napari.components import Dims
    from napari.components.overlays import TextOverlay

    overlay = TextOverlay(text="original caption", visible=initial_visible, position="bottom_right",
                          color="red", font_size=19, opacity=0.6, order=42, box=False)
    viewer = SimpleNamespace(
        dims=Dims(ndim=3, axis_labels=("Z (sampled cycle)", "Y (px)", "X (px)")),
        text_overlay=overlay,
    )
    original = overlay.model_dump_json()
    labels = tuple(viewer.dims.axis_labels)

    def capture():
        with volume_render._report_turntable_labels(viewer):
            assert viewer.dims.axis_labels == ("Z", "Y", "X")
            assert overlay.text == "Z: sampled cycle\nX/Y: pixel index"
            assert overlay.position == "top_left"
            assert overlay.visible is True
            assert overlay.font_size == 12
            assert overlay.opacity == 1
            np.testing.assert_array_equal(overlay.color, [0, 0, 0, 1])
            if fail_capture:
                raise RuntimeError("encoder failure")

    if fail_capture:
        with pytest.raises(RuntimeError, match="encoder failure"):
            capture()
    else:
        capture()
    assert viewer.dims.axis_labels == labels
    assert overlay.model_dump_json() == original


def test_report_view_projects_sampled_cycle_upward_without_degenerate_axes():
    from napari.components import Camera

    camera = Camera(center=(39.5, 127.5, 127.5), zoom=2.0)
    volume_render._set_report_view(camera)
    view = np.asarray(camera.view_direction)
    up = np.asarray(camera.up_direction)
    right = np.cross(view, up)
    projected_axes = np.column_stack([right, up])

    assert view == pytest.approx(np.full(3, -1 / np.sqrt(3)))
    assert np.linalg.norm(projected_axes, axis=1) == pytest.approx(
        np.full(3, np.sqrt(2 / 3)))
    assert projected_axes[0, 0] == pytest.approx(0, abs=1e-12)
    assert projected_axes[0, 1] > 0.8
    assert projected_axes[1, 0] * projected_axes[2, 0] < 0
    assert camera.center == (39.5, 127.5, 127.5)
    assert camera.zoom == 2.0


@pytest.mark.parametrize("adapter", ["present", "absent", "missing_text", "invalid_positions"])
def test_report_label_padding_is_optional_and_changes_only_text(adapter):
    axis = object()
    positions = np.eye(3) + 0.1
    text = SimpleNamespace(pos=positions.copy())
    surface = SimpleNamespace()
    canvas = SimpleNamespace(viewer=SimpleNamespace(axes=axis),
                             _qt_viewer=SimpleNamespace(canvas=surface))
    if adapter != "absent":
        visual = SimpleNamespace(node=SimpleNamespace(text=text))
        if adapter == "missing_text":
            visual.node = SimpleNamespace()
        if adapter == "invalid_positions":
            text.pos = np.full((3, 3), np.nan)
        surface._overlay_to_visual = {axis: [visual]}
    assert volume_render._space_report_axis_labels(canvas) is (adapter == "present")
    if adapter == "present":
        np.testing.assert_allclose(text.pos, positions * 1.4)
    np.testing.assert_array_equal(positions, np.eye(3) + 0.1)


def _canvas(*, fit=None, perspective=0, width=800, height=596):
    camera = SimpleNamespace(angles=(45.0, 25.0, 0.0), center=(1.0, 2.0, 3.0),
                             zoom=2.2, perspective=perspective)
    extent = SimpleNamespace(world=np.array([[0., 0., 0.], [79., 255., 255.]]),
                             step=np.ones(3))
    viewer = SimpleNamespace(camera=camera, layers=SimpleNamespace(extent=extent))
    if fit is not None:
        viewer.fit_to_view = fit
    return SimpleNamespace(viewer=viewer, _qt_viewer=SimpleNamespace(canvas=SimpleNamespace(
        native=SimpleNamespace(width=lambda: width, height=lambda: height))))


def test_one_fixed_zoom_covers_every_scheduled_angle_and_restores_first_angle():
    canvas = _canvas()
    calls = []

    def fit(*, margin):
        angle = canvas.viewer.camera.angles
        calls.append((angle, margin))
        canvas.viewer.camera.zoom = 2.0 - 0.5 * np.sin(np.deg2rad(angle[2]))

    canvas.viewer.fit_to_view = fit
    framing = volume_render._fit_report_camera(canvas, turntable_frames=36)

    assert [call[0] for call in calls] == [(45., 25., float(i * 10)) for i in range(36)]
    assert all(call[1] == 0.08 for call in calls)
    assert canvas.viewer.camera.angles == (45., 25., 0.)
    assert canvas.viewer.camera.zoom == pytest.approx(1.5)
    assert framing["method"] == "angle_aware_fit"
    assert framing["turntable_frames"] == 36


def test_missing_public_fit_uses_complete_voxel_bounds_in_logical_viewport():
    canvas = _canvas()
    framing = volume_render._fit_report_camera(canvas, turntable_frames=36)
    camera = canvas.viewer.camera
    assert framing["method"] == "orthographic_bounding_sphere"
    assert camera.center == (39.5, 127.5, 127.5)
    # The entire 80x256x256 voxel box, not only its voxel centers, must fit.
    diameter = np.linalg.norm([80, 256, 256])
    assert camera.zoom * diameter == pytest.approx(596 * 0.92)
    assert camera.angles == (45., 25., 0.)


@pytest.mark.parametrize("failure", ["exception", "nan_zoom"])
def test_public_fit_failure_is_not_silently_replaced_and_restores_camera(failure):
    canvas = _canvas()
    original = dict(vars(canvas.viewer.camera))

    def fit(*, margin):
        canvas.viewer.camera.center = (100., 200., 300.)
        if failure == "exception":
            raise RuntimeError("fit failed")
        canvas.viewer.camera.zoom = np.nan

    canvas.viewer.fit_to_view = fit
    with pytest.raises((RuntimeError, ValueError), match="fit"):
        volume_render._fit_report_camera(canvas, turntable_frames=3)
    assert vars(canvas.viewer.camera) == original


@pytest.mark.parametrize("canvas,reason", [
    (_canvas(perspective=30), "orthographic"),
    (_canvas(width=0), "viewport"),
])
def test_unsupported_fallback_geometry_is_an_explicit_error(canvas, reason):
    with pytest.raises(ValueError, match=reason):
        volume_render._fit_report_camera(canvas, turntable_frames=3)


@pytest.fixture
def native_app():
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in {"offscreen", "minimal"}:
        pytest.skip("report framing needs a native OpenGL canvas")
    from qtpy.QtWidgets import QApplication

    return QApplication.instance() or QApplication(["report-framing-test"])


@pytest.mark.parametrize("legacy_fallback", [False, True])
def test_native_report_png_and_all_gif_frames_have_margin_and_fixed_zoom(
    native_app, tmp_path, monkeypatch, record_property, legacy_fallback,
):
    from PIL import Image
    from tof_sims_studio.ui.napari_canvas import NapariCanvas

    captures, restored, presentation, animation_labels = [], [], [], []

    class TrackedCanvas(NapariCanvas):
        def __init__(self):
            super().__init__()
            # Isolate volume framing from decorative overlays in pixel checks.
            self.viewer.axes.visible = False
            self.viewer.scale_bar.visible = False
            screenshot = self._qt_viewer.screenshot

            def capture(**kwargs):
                captures.append((tuple(self.viewer.camera.angles), self.viewer.camera.zoom))
                if not presentation:
                    layer = self.viewer.layers[0]
                    presentation.append({
                        "labels": tuple(self.viewer.dims.axis_labels),
                        "theme": self.viewer.theme,
                        "colored": self.viewer.axes.colored,
                        "arrows": self.viewer.axes.arrows,
                        "scale": np.array(layer.scale),
                        "data": np.array(layer.data),
                        "view": self.viewer.camera.view_direction,
                        "up": self.viewer.camera.up_direction,
                    })
                overlay = self.viewer.text_overlay
                if overlay.visible:
                    animation_labels.append((tuple(self.viewer.dims.axis_labels), overlay.text))
                # As with the hidden axes above, isolate voxel-box framing
                # from fixed explanatory text; native RAW captures separately
                # verify the complete report overlay throughout all 36 frames.
                visible = overlay.visible
                try:
                    overlay.visible = False
                    return screenshot(**kwargs)
                finally:
                    overlay.visible = visible

            self._qt_viewer.screenshot = capture

        def record_turntable(self, *args, **kwargs):
            before = self.camera_preset()
            result = super().record_turntable(*args, **kwargs)
            restored.append(self.camera_preset() == before)
            return result

    monkeypatch.setattr("tof_sims_studio.ui.napari_canvas.NapariCanvas", TrackedCanvas)
    if legacy_fallback:
        original_fit = volume_render._fit_report_camera

        def fit_without_new_api(canvas, **kwargs):
            # Keep current napari's layer initialization intact; model the
            # absence only at the compatibility boundary under test.
            with monkeypatch.context() as patch:
                patch.setattr(type(canvas.viewer), "fit_to_view", None)
                return original_fit(canvas, **kwargs)

        monkeypatch.setattr(volume_render, "_fit_report_camera", fit_without_new_api)
    data = np.ones((20, 64, 64), dtype=np.uint32)
    data[10, 32, 32] = 0  # Ensure nondegenerate [0, 1] contrast limits.
    evidence = {"warnings": [], "integration": {"method": "synthetic_no_raw_read"}}
    monkeypatch.setattr(volume_render, "build_report_ion_volume",
                        lambda *args, **kwargs: (SimpleNamespace(volume=data), evidence))
    records = volume_render.render_napari_volume_artifacts(
        tmp_path / "not-read.raw", tmp_path,
        peaks=[{"mass": 51.0, "intensity": 1.0}], turntable_frames=36,
    )
    assert len(records) == 1
    record = records[0]
    assert record["status"] == "rendered", record
    assert record["turntable"]
    assert len(captures) == 37
    assert len({zoom for _, zoom in captures}) == 1
    first_angles = captures[0][0]
    assert [angle for angle, _ in captures[1:]] == [
        (first_angles[0], first_angles[1], first_angles[2] + float(i * 10))
        for i in range(36)
    ]
    actual = presentation[0]
    assert actual["labels"] == ("Z (sampled cycle)", "Y (px)", "X (px)")
    assert actual["theme"] == "light"
    assert actual["colored"] is False
    assert actual["arrows"] is False
    np.testing.assert_array_equal(actual["data"], data)
    np.testing.assert_array_equal(actual["scale"], np.ones(3))
    assert actual["view"] == pytest.approx(np.full(3, -1 / np.sqrt(3)))
    assert actual["up"][0] > 0.8
    assert restored == [True]
    assert animation_labels == [
        (("Z", "Y", "X"), "Z: sampled cycle\nX/Y: pixel index")
    ] * 36
    expected_method = "orthographic_bounding_sphere" if legacy_fallback else "angle_aware_fit"
    assert record["framing"]["method"] == expected_method
    frame_margins = []
    for relative in [record["png"], record["turntable"]]:
        with Image.open(tmp_path / relative) as image:
            for index in range(getattr(image, "n_frames", 1)):
                image.seek(index)
                rgb = np.asarray(image.convert("RGB")).astype(int)
                foreground = np.max(np.abs(rgb - [244, 247, 250]), axis=2) > 12
                y, x = np.where(foreground)
                assert x.size > 0
                padding = min(x.min(), y.min(), image.width - 1 - x.max(),
                              image.height - 1 - y.max())
                assert padding >= 0.03 * min(image.width, image.height), (relative, index, padding)
                frame_margins.append(int(padding))
    assert len(frame_margins) == 37
    record_property("framing", json.dumps(record["framing"]))
    record_property("minimum_foreground_margin_pixels", min(frame_margins))
    record_property("png", str(tmp_path / record["png"]))
    record_property("gif", str(tmp_path / record["turntable"]))
    record_property("camera_restored_after_gif", True)
    record_property("raw_reads", 0)


def test_turntable_failure_restores_report_overlays_and_keeps_static_png(
    native_app, tmp_path, monkeypatch,
):
    from tof_sims_studio.ui.napari_canvas import NapariCanvas

    before, after = [], []

    class FailingCanvas(NapariCanvas):
        def screenshot(self, *args, **kwargs):
            before.append((tuple(self.viewer.dims.axis_labels),
                           self.viewer.text_overlay.model_dump_json()))
            return super().screenshot(*args, **kwargs)

        def record_turntable(self, *args, **kwargs):
            assert self.viewer.dims.axis_labels == ("Z", "Y", "X")
            assert self.viewer.text_overlay.visible is True
            raise RuntimeError("encoder failure")

        def close(self):
            after.append((tuple(self.viewer.dims.axis_labels),
                          self.viewer.text_overlay.model_dump_json()))
            super().close()

    monkeypatch.setattr("tof_sims_studio.ui.napari_canvas.NapariCanvas", FailingCanvas)
    evidence = {"warnings": [], "integration": {"method": "synthetic_no_raw_read"}}
    data = np.ones((8, 8, 8), dtype=np.uint32)
    data[0, 0, 0] = 0
    monkeypatch.setattr(volume_render, "build_report_ion_volume", lambda *args, **kwargs: (
        SimpleNamespace(volume=data), evidence))
    records = volume_render.render_napari_volume_artifacts(
        tmp_path / "not-read.raw", tmp_path, peaks=[{"mass": 51., "intensity": 1.}],
    )
    assert len(records) == 1
    record = records[0]
    assert record["status"] == "rendered"
    assert (tmp_path / record["png"]).is_file()
    assert record["turntable"] == ""
    assert record["warnings"] == ["Ion volume turntable skipped: encoder failure"]
    assert before == after


def test_framing_failure_has_explicit_record_and_closes_canvas(native_app, tmp_path, monkeypatch):
    from tof_sims_studio.ui.napari_canvas import NapariCanvas

    closed = []

    class TrackedCanvas(NapariCanvas):
        def close(self):
            closed.append(True)
            super().close()

    monkeypatch.setattr("tof_sims_studio.ui.napari_canvas.NapariCanvas", TrackedCanvas)
    evidence = {"warnings": [], "integration": {"method": "synthetic_no_raw_read"}}
    monkeypatch.setattr(volume_render, "build_report_ion_volume", lambda *args, **kwargs: (
        SimpleNamespace(volume=np.ones((8, 8, 8), dtype=np.uint32)), evidence))

    def fail_fit(*args, **kwargs):
        raise RuntimeError("framing unavailable")

    monkeypatch.setattr(volume_render, "_fit_report_camera", fail_fit)
    records = volume_render.render_napari_volume_artifacts(
        tmp_path / "not-read.raw", tmp_path, peaks=[{"mass": 51., "intensity": 1.}],
    )
    assert len(records) == 1
    assert records[0]["status"] == "failed"
    assert records[0]["error"] == "framing unavailable"
    assert records[0]["integration"] == evidence["integration"]
    assert "png" not in records[0]
    assert closed == [True]
