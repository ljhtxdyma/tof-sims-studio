"""Napari-rendered 3D ion-volume report figures.

Renders per-peak ion volumes with the same embedded napari viewer the GUI
uses (attenuated MIP, 3D camera, optional turntable GIF), writing report-
grade PNG/GIF artifacts. Requires a GL-capable platform; callers degrade
gracefully to no output when GL is unavailable (returns []).

This module owns Qt/napari imports so the analysis pipeline itself stays
Qt-free; ``auto_analyze`` treats it as an optional report enhancement.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import numpy as np

from tof_sims_studio.core.cancellation import AnalysisCancelled, CancelCheck
from tof_sims_studio.pipeline.report_volume import build_report_ion_volume


def _set_report_view(camera) -> None:
    """Show the sampled-cycle axis upward with all three axes in view.

    Camera directions follow the volume's (cycle, y, x) array order. Supply
    a unit vector: napari versions that project the up vector before
    normalizing the view vector otherwise produce the wrong orientation.
    This changes only the camera, never voxel spacing or the source array.
    """
    direction = tuple(np.full(3, -1.0 / np.sqrt(3.0)))
    camera.set_view_direction(direction, up_direction=(1.0, 0.0, 0.0))


def _space_report_axis_labels(canvas) -> bool:
    """Separate the existing label glyphs from axis endpoints in reports.

    Napari does not expose label padding on its overlay model. Use the same
    optional visual adapter as the embedded canvas's font-size adjustment;
    older adapters keep napari's default placement. This moves text only.
    """
    visuals = getattr(canvas._qt_viewer.canvas, "_overlay_to_visual", {})
    adjusted = False
    for visual in visuals.get(canvas.viewer.axes, ()):
        text = getattr(getattr(visual, "node", None), "text", None)
        if text is None:
            continue
        try:
            positions = np.asarray(text.pos, dtype=float)
            if positions.shape != (3, 3) or not np.isfinite(positions).all():
                continue
            text.pos = positions * 1.4
            adjusted = True
        except (AttributeError, TypeError, ValueError):
            continue
    return adjusted


@contextmanager
def _report_turntable_labels(viewer):
    """Keep rotating axis labels short and their units fixed on the canvas.

    The static figure retains descriptive labels. During the turntable,
    screen-aligned units avoid overlapping those labels as the camera rotates.
    Restore every changed setting even if animation capture or encoding fails.
    """
    labels = tuple(viewer.dims.axis_labels)
    overlay = viewer.text_overlay
    fields = ("text", "visible", "position", "color", "font_size", "opacity")
    original = {name: deepcopy(getattr(overlay, name)) for name in fields}
    try:
        viewer.dims.axis_labels = ("Z", "Y", "X")
        overlay.text = "Z: sampled cycle\nX/Y: pixel index"
        overlay.position = "top_left"
        overlay.color = "black"
        overlay.font_size = 12
        overlay.opacity = 1.0
        overlay.visible = True
        yield
    finally:
        for name, value in original.items():
            setattr(overlay, name, value)
        viewer.dims.axis_labels = labels


def _fit_report_camera(canvas, *, turntable_frames: int, margin: float = 0.08) -> dict:
    """Use one zoom that contains the volume at every exported camera angle.

    Call after the native canvas has received its final geometry. Older napari
    versions without ``fit_to_view`` use a rotation-invariant bounding sphere
    in the report's orthographic camera, measured against the actual GL widget.
    """
    if not 0 <= margin < 1:
        raise ValueError("report framing margin must be between zero and one")
    viewer = canvas.viewer
    camera = viewer.camera
    original_angles = tuple(camera.angles)
    original_center = tuple(camera.center)
    original_zoom = float(camera.zoom)
    frames = max(1, int(turntable_frames))
    native = canvas._qt_viewer.canvas.native
    width, height = int(native.width()), int(native.height())
    if min(width, height) <= 1:
        raise ValueError("report canvas has no usable viewport")
    try:
        fit = getattr(viewer, "fit_to_view", None)
        if callable(fit):
            zooms = []
            for index in range(frames):
                camera.angles = (
                    original_angles[0], original_angles[1],
                    original_angles[2] + 360.0 * index / frames,
                )
                fit(margin=margin)
                zooms.append(float(camera.zoom))
            if not np.isfinite(zooms).all() or min(zooms) <= 0:
                raise ValueError("report camera fit produced an invalid zoom")
            zoom = min(zooms)
            method = "angle_aware_fit"
        else:
            # A sphere bounds every rotation of the complete voxel box. Use
            # logical viewport pixels: napari zoom already handles screen DPR.
            if float(camera.perspective) != 0:
                raise ValueError("legacy report framing requires an orthographic camera")
            extent = viewer.layers.extent
            world = np.asarray(extent.world, dtype=float)
            step = np.asarray(extent.step, dtype=float)
            if (
                world.shape != (2, 3) or step.shape != (3,)
                or not np.isfinite(world).all() or not np.isfinite(step).all()
                or np.any(world[1] < world[0]) or np.any(step <= 0)
            ):
                raise ValueError("report volume has invalid spatial bounds")
            diagonal = float(np.linalg.norm(world[1] - world[0] + step))
            if not np.isfinite(diagonal) or diagonal <= 0:
                raise ValueError("report volume has no finite spatial extent")
            camera.center = tuple(world.mean(axis=0))
            zoom = (1 - margin) * min(width, height) / diagonal
            method = "orthographic_bounding_sphere"
        camera.angles = original_angles
        camera.zoom = zoom
    except Exception:
        camera.angles = original_angles
        camera.center = original_center
        camera.zoom = original_zoom
        raise
    return {"method": method, "margin": margin, "zoom": zoom,
            "angles": list(original_angles), "turntable_frames": frames,
            "viewport_logical_pixels": [width, height]}


def render_napari_volume_artifacts(
    raw_path: Path,
    package_root: Path,
    *,
    peaks: list[dict],
    max_volumes: int = 4,
    max_cycles: int = 80,
    turntable_frames: int = 36,
    calibration: dict | None = None,
    should_cancel: CancelCheck | None = None,
) -> list[dict]:
    """Render the strongest peaks' 3D volumes with napari; return records.

    Returns one record per rendered volume (``png``/``turntable`` keys point
    into the package). Returns an empty list when Qt/GL is unavailable or
    invoked outside the GUI thread. Scientific and rendering failures produce
    explicit failed records; cooperative cancellation propagates to the caller.
    """
    # QWidget/OpenGL creation is only legal on the QApplication thread. The
    # automatic-analysis worker already writes Qt-free volume montages; trying
    # to add optional napari figures there can deadlock the whole application.
    # A caller off the main thread can never render here, so it returns before
    # Qt is imported at all: the web server runs report jobs on worker threads
    # and must stay free of Qt.
    import threading

    if threading.current_thread() is not threading.main_thread():
        return []

    try:
        from qtpy.QtCore import QThread
        from qtpy.QtWidgets import QApplication
    except Exception:
        return []

    app = QApplication.instance()
    if app is not None and QThread.currentThread() != app.thread():
        return []
    if app is None:
        app = QApplication(["volume-render"])

    try:
        from tof_sims_studio.ui.napari_canvas import NapariCanvas
    except Exception:
        return []

    volumes_dir = package_root / "figures" / "volumes3d"
    volumes_dir.mkdir(parents=True, exist_ok=True)

    strongest = sorted(peaks, key=lambda p: float(p["intensity"]), reverse=True)
    records: list[dict] = []

    canvas = None
    try:
        canvas = NapariCanvas()
        canvas.show()
    except Exception:
        # GL context unavailable (offscreen/headless): not a report failure.
        return []

    from qtpy.QtCore import QEventLoop, QTimer

    def _pump(ms: int = 120) -> None:
        """Give VisPy paint events time to produce a real frame."""
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    # Keep report overlays readable on the light print background. These are
    # instance settings; the interactive viewer's appearance is independent.
    canvas.viewer.theme = "light"
    canvas.viewer.axes.colored = False
    # Napari's 3D cone tips overlap the first character of endpoint labels
    # at this viewing angle; the labelled positive axes remain unambiguous.
    canvas.viewer.axes.arrows = False
    try:
        canvas._qt_viewer.canvas.bgcolor = "#f4f7fa"
    except Exception:
        pass

    try:
        for index, peak in enumerate(strongest[:max_volumes], start=1):
            mass = float(peak["mass"])
            try:
                result, evidence = build_report_ion_volume(
                    raw_path, peak, calibration=calibration, max_cycles=max_cycles,
                    should_cancel=should_cancel,
                )
            except AnalysisCancelled:
                raise
            except Exception as exc:
                records.append({"mass": mass, "status": "failed", "render": "napari",
                                "error": str(exc)})
                continue
            if not int(result.volume.sum()):
                records.append({"mass": mass, "status": "empty", "render": "napari",
                                "total_counts": 0, **evidence})
                continue
            data = result.volume.astype("float32")
            ion_label = str(peak.get("best_ion_label") or peak.get("best_formula") or "")
            title = f"{ion_label} {mass:.4f}" if ion_label else f"{mass:.4f} amu"
            mass_token = f"{mass:.4f}".replace(".", "p")

            canvas.clear_layers()
            canvas.viewer.dims.ndisplay = 3
            canvas.add_volume(
                data,
                name=title,
                rendering="attenuated_mip",
                opacity=0.55,
                colormap="magma",
                axis_labels=("Z (sampled cycle)", "Y (px)", "X (px)"),
            )
            # Let the GL viewport settle before fitting the actual export
            # angles. A default-angle fit clips the rotated volume.
            _set_report_view(canvas.viewer.camera)
            _pump(500)

            png_rel = f"figures/volumes3d/vol3d_{index:02d}_{mass_token}.png"
            try:
                framing = _fit_report_camera(canvas, turntable_frames=turntable_frames)
                _space_report_axis_labels(canvas)
                _pump()
                canvas.screenshot(package_root / png_rel)
            except Exception as exc:
                records.append({"mass": mass, "status": "failed", "render": "napari",
                                "error": str(exc), **evidence})
                continue

            gif_rel = ""
            render_warnings = []
            try:
                gif_rel = f"figures/volumes3d/vol3d_{index:02d}_{mass_token}_turntable.gif"
                with _report_turntable_labels(canvas.viewer):
                    canvas.record_turntable(
                        package_root / gif_rel,
                        frames=turntable_frames,
                        degrees=360.0,
                        fps=12,
                    )
            except Exception as exc:
                gif_rel = ""
                render_warnings.append(f"Ion volume turntable skipped: {exc}")

            records.append(
                {
                    "mass": mass,
                    "status": "rendered",
                    "ion_label": ion_label,
                    "intensity": float(peak["intensity"]),
                    "cycles_sampled": int(result.volume.shape[0]),
                    "total_counts": int(result.volume.sum()),
                    "render": "napari attenuated_mip",
                    "png": png_rel,
                    "turntable": gif_rel,
                    "framing": framing,
                    **evidence,
                    "warnings": [*evidence["warnings"], *render_warnings],
                }
            )
    finally:
        try:
            canvas.close()
        except Exception:
            pass
    return records
