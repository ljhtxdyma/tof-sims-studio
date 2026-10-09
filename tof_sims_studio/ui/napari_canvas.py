"""napari viewer canvas widget for embedding in PyQt application."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from qtpy.QtCore import Signal
from qtpy.QtWidgets import QApplication, QWidget, QVBoxLayout

from napari.components import ViewerModel
from napari.qt import QtViewer


class NapariCanvas(QWidget):
    """Embeddable napari viewer widget.

    Uses ViewerModel + QtViewer pattern for embedding napari
    into a custom PyQt/PySide application without opening
    a separate napari window.
    """

    pixel_clicked = Signal(int, int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # Assigned before anything can fail: close() must stay callable on a
        # canvas whose viewer construction aborted (e.g. no OpenGL context).
        self._qt_viewer: QtViewer | None = None
        self._viewer = ViewerModel()
        # Orientation gizmo + scale bar so users can read axis directions in 3D and
        # gauge feature sizes (learned from ToF_SIMS_Viewer's AxesIndicator).
        self._viewer.axes.visible = True
        self._viewer.axes.colored = True
        self._viewer.axes.labels = True
        self._viewer.scale_bar.visible = True
        try:
            self._qt_viewer = QtViewer(self._viewer)
        except Exception:
            self._dispose_aborted_qt_viewers()
            raise
        # Light canvas matching the app's light instrument theme; black hides
        # dim structure both on screen and in exported report figures.
        try:
            self._qt_viewer.canvas.bgcolor = "#f4f7fa"
        except Exception:  # older vispy without settable bgcolor
            pass
        self._pixel_press_pos: tuple[float, float] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._qt_viewer)
        self.setLayout(layout)
        # A camera fit derives zoom from the canvas size; a hidden tab page
        # reports no (or stale) geometry, so the first-layer fit is reapplied
        # once the canvas is actually shown (see _fit_first_layer).
        self._pending_fit = False

        # Ctrl+click is the explicit linked-spectrum probe. Plain clicks and
        # drags remain fully owned by napari selection/pan/rotate interaction.
        self._qt_viewer.canvas.events.mouse_press.connect(self._on_mouse_press)
        self._qt_viewer.canvas.events.mouse_release.connect(self._on_mouse_release)
        # napari creates scene text before the canvas has its final screen DPI.
        # Reapply the point size after DPI changes; otherwise high-DPI windows
        # magnify the axis labels until they overlap or leave the viewport.
        self._qt_viewer.canvas.events.draw.connect(self._sync_axes_label_size)

    def _sync_axes_label_size(self, _event=None) -> None:
        """Keep orientation labels at 10 pt without changing axis names/units."""
        visuals = getattr(self._qt_viewer.canvas, "_overlay_to_visual", {})
        for visual in visuals.get(self._viewer.axes, ()):
            text = getattr(getattr(visual, "node", None), "text", None)
            if text is not None and not np.isclose(text.font_size, 10.0):
                text.font_size = 10.0
            # World-origin axes can sit at the left edge after reset_view.
            # Left anchoring keeps complete names/units inside the viewport.
            if text is not None and text.anchors[0] != "left":
                text.anchors = ("left", text.anchors[1])

    @property
    def viewer(self) -> ViewerModel:
        """Access the underlying napari ViewerModel."""
        return self._viewer

    def add_image(
        self,
        data: np.ndarray,
        name: str | None = None,
        colormap: str = "viridis",
        *,
        scale=None,
        units=None,
        axis_labels: tuple[str, ...] | None = None,
    ):
        """Add an image layer to the viewer."""
        kwargs = {"name": name, "colormap": colormap}
        if scale is not None:
            kwargs["scale"] = scale
        if units is not None:
            kwargs["units"] = units
        layer = self._viewer.add_image(data, **kwargs)
        if len(self._viewer.layers) == 1:
            # Fit the camera to the first layer: the shared canvas may carry a
            # stale extent from a previous 3D session, leaving a freshly mapped
            # ion image tiny in a corner instead of filling the view.
            self._fit_first_layer()
        self._set_spatial_axis_labels(layer.ndim, units=units, labels=axis_labels)
        return layer

    def add_rgb_image(
        self,
        data: np.ndarray,
        name: str | None = None,
        *,
        scale=None,
        units=None,
    ):
        """Add an ``(H, W, 3)`` RGB image layer (e.g. an RGB ion overlay)."""
        kwargs = {"name": name, "rgb": True}
        if scale is not None:
            kwargs["scale"] = scale
        if units is not None:
            kwargs["units"] = units
        layer = self._viewer.add_image(data, **kwargs)
        if len(self._viewer.layers) == 1:
            # Same first-layer camera fit as add_image (RGB overlay paths).
            self._fit_first_layer()
        self._set_spatial_axis_labels(layer.ndim, units=units)
        return layer

    def _fit_first_layer(self) -> None:
        """Fit the camera to the first layer.

        A stale camera extent (e.g. from a previous 3D session) leaves a
        freshly mapped ion image tiny in a corner.  ``ViewerModel.reset_view``
        additionally derives zoom from the vispy canvas size, which is ~0 px
        while the canvas sits on a hidden tab page and yields a degenerate
        zoom; the 2D fit is therefore computed from the widget geometry, and
        any fit attempted while hidden is redone once the canvas is shown.
        """
        if self._has_fit_size():
            self._fit_camera()
        if not self.isVisible():
            # Hidden tab pages report no reliable geometry; re-fit on show.
            self._pending_fit = True

    def _has_fit_size(self) -> bool:
        return self.width() > 10 and self.height() > 10

    def _retry_pending_fit(self) -> None:
        if self._pending_fit and self._has_fit_size():
            self._pending_fit = False
            self._fit_camera()

    def _fit_camera(self) -> None:
        if int(self._viewer.dims.ndisplay) == 2:
            self._fit_camera_2d()
        else:
            # 3D uses a perspective camera; defer to napari's own fit.
            self._viewer.reset_view()

    def _fit_camera_2d(self) -> None:
        """Center and zoom the 2D camera on the full layer extent.

        Unlike ``ViewerModel.reset_view`` this does not depend on the vispy
        canvas having a valid GL size, so it also works right after a hidden
        tab page becomes visible.
        """
        world = np.asarray(self._viewer.layers.extent.world, dtype=float)
        if world.ndim != 2 or world.shape[0] != 2 or world.shape[1] < 2:
            self._viewer.reset_view()
            return
        y0, y1 = float(world[0, -2]), float(world[1, -2])
        x0, x1 = float(world[0, -1]), float(world[1, -1])
        h_world = max(y1 - y0, 1e-9)
        w_world = max(x1 - x0, 1e-9)
        dpr = float(self.devicePixelRatioF() or 1.0)
        px_w = max(float(self.width()) * dpr, 1.0)
        px_h = max(float(self.height()) * dpr, 1.0)
        camera = self._viewer.camera
        center = [float(v) for v in camera.center]
        while len(center) < 3:
            center.insert(0, 0.0)
        center[-2] = 0.5 * (y0 + y1)
        center[-1] = 0.5 * (x0 + x1)
        camera.center = tuple(center)
        camera.zoom = 0.95 * min(px_w / w_world, px_h / h_world)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._retry_pending_fit()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().showEvent(event)
        self._retry_pending_fit()

    def add_volume(
        self,
        data: np.ndarray,
        *,
        name: str | None = None,
        colormap: str = "magma",
        contrast_limits: tuple[float, float] | None = None,
        rendering: str = "attenuated_mip",
        attenuation: float = 0.3,
        opacity: float = 0.92,
        iso_threshold: float | None = None,
        scale=None,
        units=None,
        axis_labels: tuple[str, ...] | None = None,
    ):
        """Add a 3D volume layer and switch napari to 3D display mode.

        Pass ``rendering="iso"`` with an ``iso_threshold`` to display an
        iso-surface model; ``opacity`` then controls its transparency.
        """
        self._viewer.dims.ndisplay = 3
        kwargs = dict(
            name=name,
            colormap=colormap,
            contrast_limits=contrast_limits,
            rendering=rendering,
            attenuation=attenuation,
            opacity=opacity,
        )
        if iso_threshold is not None:
            kwargs["iso_threshold"] = iso_threshold
        if scale is not None:
            kwargs["scale"] = scale
        if units is not None:
            kwargs["units"] = units
        layer = self._viewer.add_image(data, **kwargs)
        if len(self._viewer.layers) == 1:
            self._fit_first_layer()
        self._set_spatial_axis_labels(layer.ndim, units=units, labels=axis_labels)
        return layer

    def add_labels(
        self,
        data: np.ndarray,
        name: str | None = None,
        *,
        scale=None,
        units=None,
    ) -> None:
        """Add a labels layer to the viewer."""
        kwargs = {"name": name}
        if scale is not None:
            kwargs["scale"] = scale
        if units is not None:
            kwargs["units"] = units
        layer = self._viewer.add_labels(data, **kwargs)
        self._set_spatial_axis_labels(layer.ndim, units=units)
        return layer

    def _set_spatial_axis_labels(
        self,
        ndim: int,
        *,
        units=None,
        labels: tuple[str, ...] | None = None,
    ) -> None:
        """Replace napari's default ``-2/-1`` axis names with scientific labels."""
        if labels is not None:
            resolved = tuple(labels)
        elif int(ndim) >= 3:
            z_unit = self._display_unit(units[0] if units and len(units) >= 3 else "slice")
            y_unit = self._display_unit(units[-2] if units and len(units) >= 2 else "px")
            x_unit = self._display_unit(units[-1] if units and len(units) >= 1 else "px")
            resolved = (f"Z ({z_unit})", f"Y ({y_unit})", f"X ({x_unit})")
        else:
            y_unit = self._display_unit(units[-2] if units and len(units) >= 2 else "px")
            x_unit = self._display_unit(units[-1] if units and len(units) >= 1 else "px")
            resolved = (f"Y ({y_unit})", f"X ({x_unit})")
        try:
            self._viewer.dims.axis_labels = resolved
        except Exception:
            for index, label in enumerate(resolved):
                self._viewer.dims.set_axis_label(index, label)

    @staticmethod
    def _display_unit(unit: object) -> str:
        text = str(unit or "px").strip()
        normalized = text.lower().replace("micrometer", "um").replace("µ", "u")
        if normalized in {"um", "umeter", "u m"}:
            return "µm"
        if normalized in {"pixel", "pixels"}:
            return "px"
        return text

    def clear_layers(self) -> None:
        """Remove all layers from the viewer."""
        self._pending_fit = False
        self._viewer.layers.clear()

    def screenshot(self, path: str | Path) -> None:
        """Write a screenshot of the embedded viewer to *path*."""
        self._qt_viewer.screenshot(path=str(path), flash=False)

    def camera_preset(self) -> dict[str, object]:
        """Return the current 3D view camera preset as JSON-safe values."""
        camera = self._viewer.camera
        preset: dict[str, object] = {"ndisplay": int(self._viewer.dims.ndisplay)}
        for name in ("angles", "center"):
            value = getattr(camera, name, None)
            if value is not None:
                preset[name] = [float(item) for item in value]
        zoom = getattr(camera, "zoom", None)
        if zoom is not None:
            preset["zoom"] = float(zoom)
        return preset

    def apply_camera_preset(self, preset: dict[str, object]) -> None:
        """Apply a saved 3D camera preset."""
        if "ndisplay" in preset:
            self._viewer.dims.ndisplay = int(preset["ndisplay"])
        camera = self._viewer.camera
        if "angles" in preset:
            camera.angles = tuple(float(item) for item in preset["angles"])
        if "zoom" in preset:
            camera.zoom = float(preset["zoom"])
        if "center" in preset and preset["center"] is not None:
            camera.center = tuple(float(item) for item in preset["center"])

    def save_camera_preset(self, path: str | Path) -> dict[str, object]:
        """Save the current camera preset to a JSON file."""
        preset = self.camera_preset()
        Path(path).write_text(json.dumps(preset, indent=2), encoding="utf-8")
        return preset

    def load_camera_preset(self, path: str | Path) -> dict[str, object]:
        """Load and apply a camera preset from a JSON file."""
        preset = json.loads(Path(path).read_text(encoding="utf-8"))
        self.apply_camera_preset(preset)
        return preset

    def record_turntable(
        self,
        path: str | Path,
        *,
        frames: int = 90,
        degrees: float = 360.0,
        fps: int = 24,
    ) -> int:
        """Export a simple turntable animation from the current 3D camera."""
        import imageio.v2 as imageio

        output = Path(path)
        total_frames = max(1, int(frames))
        camera = self._viewer.camera
        original_angles = tuple(float(item) for item in getattr(camera, "angles", (0, 0, 0)))
        if len(original_angles) < 3:
            original_angles = (*original_angles, *([0.0] * (3 - len(original_angles))))
        original_zoom = getattr(camera, "zoom", None)
        captured = []
        try:
            for frame_index in range(total_frames):
                step = float(degrees) * frame_index / total_frames
                camera.angles = (
                    original_angles[0],
                    original_angles[1],
                    original_angles[2] + step,
                )
                captured.append(self._qt_viewer.screenshot(path=None, flash=False))
            save_kwargs = {"fps": max(1, int(fps))}
            if output.suffix.lower() == ".gif":
                save_kwargs = {"duration": 1.0 / max(1, int(fps))}
            imageio.mimsave(output, captured, **save_kwargs)
            return len(captured)
        finally:
            camera.angles = original_angles
            if original_zoom is not None:
                camera.zoom = original_zoom

    def _dispose_aborted_qt_viewers(self) -> None:
        """Neutralize half-constructed QtViewer widgets left by a failed init.

        napari's QtViewer registers as a top-level widget before finishing
        __init__. When its canvas creation fails (e.g. offscreen platform
        without OpenGL), the leftover widget has no ``canvas``/``dims`` and
        its own closeEvent crashes with AttributeError the next time anyone
        closes top-level widgets (app shutdown, dialog teardown). Reparenting
        to this never-shown canvas removes it from the top-level list at once;
        deleteLater then drops it without invoking closeEvent.
        """
        app = QApplication.instance()
        if app is None:
            return
        for widget in app.topLevelWidgets():
            if isinstance(widget, QtViewer) and not hasattr(widget, "canvas"):
                try:
                    widget.setParent(self)
                except RuntimeError:
                    pass
                widget.deleteLater()

    def close(self) -> None:
        """Clean up napari viewer resources."""
        if self._qt_viewer is not None:
            dims = getattr(self._qt_viewer, "dims", None)
            animation_thread = getattr(dims, "_animation_thread", None)
            if dims is not None:
                try:
                    dims.stop()
                except RuntimeError:
                    pass
            if animation_thread is not None:
                try:
                    if animation_thread.isRunning():
                        animation_thread.quit()
                        animation_thread.wait(1500)
                except RuntimeError:
                    pass
            self._qt_viewer.close()
        self._viewer.layers.clear()
        super().close()

    def _on_mouse_press(self, event) -> None:
        """Remember a potential explicit 2D pixel probe."""
        self._pixel_press_pos = None
        if self._viewer.dims.ndisplay != 2 or not self._is_probe_click(event):
            return
        pos = getattr(event, "pos", None)
        if pos is None or len(pos) < 2:
            return
        self._pixel_press_pos = (float(pos[0]), float(pos[1]))

    def _on_mouse_release(self, event) -> None:
        """Probe after a stationary Ctrl+primary click in the 2D viewer."""
        start = self._pixel_press_pos
        self._pixel_press_pos = None
        if start is None or self._viewer.dims.ndisplay != 2:
            return
        if not self._is_probe_click(event):
            return
        pos = getattr(event, "pos", None)
        if pos is None or len(pos) < 2:
            return
        movement = float(np.hypot(float(pos[0]) - start[0], float(pos[1]) - start[1]))
        if movement > 4.0:
            return
        self._emit_pixel_at_cursor()

    @staticmethod
    def _is_primary_click(event) -> bool:
        button = getattr(event, "button", None)
        button_name = str(getattr(button, "name", button)).lower()
        return button_name in {"1", "left", "mousebutton.left"}

    @classmethod
    def _is_probe_click(cls, event) -> bool:
        """Reserve Ctrl+click for linked-spectrum probing; plain click stays napari-owned."""
        if not cls._is_primary_click(event):
            return False
        modifiers = getattr(event, "modifiers", ()) or ()
        if isinstance(modifiers, str):
            modifiers = (modifiers,)
        names = " ".join(str(getattr(item, "name", item)).lower() for item in modifiers)
        return "control" in names or "ctrl" in names

    def _emit_pixel_at_cursor(self) -> None:
        if not self._viewer.layers:
            return
        layer = getattr(self._viewer.layers.selection, "active", None)
        if layer is None or not hasattr(layer, "data"):
            layer = self._viewer.layers[-1]
        cursor_pos = self._viewer.cursor.position
        if len(cursor_pos) >= 2:
            try:
                data_pos = layer.world_to_data(cursor_pos)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                data_pos = cursor_pos
            y = int(round(data_pos[-2]))
            x = int(round(data_pos[-1]))
            if layer.data is not None and hasattr(layer.data, "shape"):
                spatial_shape = layer.data.shape
                if getattr(layer, "rgb", False):
                    spatial_shape = spatial_shape[:-1]
                if len(spatial_shape) < 2:
                    return
                h, w = spatial_shape[-2:]
                if 0 <= y < h and 0 <= x < w:
                    self.pixel_clicked.emit(x, y)
