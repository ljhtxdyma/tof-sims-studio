"""Image-tool handlers (RGB overlay / image math / topographic strip / linescan / XZ cross-section).

Extracted from ``MainWindow`` as a mixin to keep the god-object shrinking
without changing any call site. These methods are pure presentation and
delegation: each prompts for parameters via ``self._prompt_form``, calls the
matching ``self._controller.<compute>``, displays the result image or spectrum,
and publishes an auditable ``OperationRecord``. No analysis logic lives here.
"""
from __future__ import annotations

import numpy as np

from tof_sims_studio.core.operation_record import OperationIssue
from tof_sims_studio.ui.i18n import Literal


class ImageToolsMixin:
    """Handlers for RGB / image-math / topographic / linescan operations.

    Mixed into ``MainWindow``; relies on ``self._controller``,
    ``self._prompt_form``, ``self._publish_ui_record``, ``self._tr``,
    ``self._status_bar``, ``self._require_dataset``, ``self._show_main_view``,
    ``self._ensure_napari_canvas``, ``self._update_action_states``,
    ``self._log_viewer_unavailable``, ``self._volume_shape_text``,
    ``self._annotated_peaks``, ``self._depth_panel``.
    """

    def _peak_choice_items(self) -> list[tuple[str, float]]:
        """``(display, m/z)`` choices from the detected peaks, sorted by mass."""
        items = []
        for peak in self._annotated_peaks:
            mass = float(peak.get("mass", 0.0))
            label = str(peak.get("ion_label") or peak.get("formula") or "peak")
            items.append((f"{label}  ({mass:.3f})", mass))
        items.sort(key=lambda entry: entry[1])
        return items

    def _image_layer_calibration(self) -> dict[str, object]:
        """Return calibrated 2D layer metadata when the RAW header provides it."""
        dataset = self._controller.dataset
        pixel_size = getattr(getattr(dataset, "metadata", None), "pixel_size_um", None)
        try:
            pixel_size = float(pixel_size)
        except (TypeError, ValueError):
            return {}
        if not np.isfinite(pixel_size) or pixel_size <= 0.0:
            return {}
        return {
            "scale": (pixel_size, pixel_size),
            "units": ("µm", "µm"),
        }

    def _add_result_image(
        self, image, name: str, colormap: str = "viridis"
    ) -> bool:
        self._show_main_view("images")
        try:
            self._ensure_napari_canvas().add_image(
                image,
                name=name,
                colormap=colormap,
                **self._image_layer_calibration(),
            )
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            return False
        self._update_action_states()
        return True

    def _on_rgb_overlay(self) -> None:
        if not self._require_dataset():
            return
        values = self._prompt_form(
            "RGB Overlay",
            [
                ("r", "Red peak", "peak", 0.0, None),
                ("g", "Green peak", "peak", 0.0, None),
                ("b", "Blue peak", "peak", 0.0, None),
                ("tol", "Tolerance (m/z)", "double", 0.25, (0.001, 100.0, 3)),
            ],
        )
        if values is None:
            return
        cycle = self._current_cycle()
        out = self._controller.rgb_overlay_image(
            (values["r"], values["g"], values["b"]), tolerance=values["tol"], cycle=cycle
        )
        if out is None:
            self._status_bar.showMessage(self._tr("Could not build RGB overlay."))
            self._publish_ui_record(
                operation_key="rgb_overlay",
                title="RGB Overlay",
                status="warning",
                summary="RGB overlay could not be built from the selected masses.",
                parameters={
                    "Red peak": values["r"],
                    "Green peak": values["g"],
                    "Blue peak": values["b"],
                    "Tolerance (m/z)": values["tol"],
                    "Cycle": cycle,
                },
                results={"Output": "Not generated"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="rgb_overlay_empty",
                        message="Could not build RGB overlay.",
                    ),
                ),
            )
            return
        self._show_main_view("images")
        try:
            self._ensure_napari_canvas().add_rgb_image(
                out,
                name=self._tr("RGB overlay"),
                **self._image_layer_calibration(),
            )
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            self._publish_failure(
                operation_key="rgb_overlay",
                title="RGB Overlay",
                message=str(exc),
                parameters={
                    "Red peak": values["r"],
                    "Green peak": values["g"],
                    "Blue peak": values["b"],
                    "Tolerance (m/z)": values["tol"],
                    "Cycle": cycle,
                },
            )
            return
        self._update_action_states()
        self._status_bar.showMessage(self._tr("RGB overlay created"))
        self._publish_ui_record(
            operation_key="rgb_overlay",
            title="RGB Overlay",
            status="success",
            summary="Created RGB ion overlay.",
            parameters={
                "Red peak": values["r"],
                "Green peak": values["g"],
                "Blue peak": values["b"],
                "Tolerance (m/z)": values["tol"],
                "Cycle": cycle,
            },
            results={"Shape": self._volume_shape_text(np.asarray(out).shape)},
            provenance={"Source": "Current in-memory spectral image cube"},
        )

    def _on_image_math(self) -> None:
        if not self._require_dataset():
            return
        values = self._prompt_form(
            "Image Math",
            [
                ("left", "Left peak", "peak", 0.0, None),
                ("op", "Operation", "combo", "add", ["add", "subtract", "multiply", "divide"]),
                ("mode", "Operand", "combo", "image", ["image", "scalar"]),
                ("right", "Right m/z (image) or scalar", "double", 0.0, (0.0, 100000.0, 3)),
                ("tol", "Tolerance (m/z)", "double", 0.25, (0.001, 100.0, 3)),
            ],
        )
        if values is None:
            return
        values = {**values, "cycle": self._current_cycle()}
        if values["mode"] == "image":
            out = self._controller.image_math_result(
                values["op"], values["left"], right_mass=values["right"],
                tolerance=values["tol"], cycle=values["cycle"]
            )
        else:
            out = self._controller.image_math_result(
                values["op"], values["left"], scalar=values["right"],
                tolerance=values["tol"], cycle=values["cycle"]
            )
        if out is None:
            self._status_bar.showMessage(self._tr("Could not compute image operation."))
            self._publish_ui_record(
                operation_key="image_math",
                title="Image Math",
                status="warning",
                summary="Image operation could not be computed from the selected operands.",
                parameters=dict(values),
                results={"Output": "Not generated"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="image_math_empty",
                        message="Could not compute image operation.",
                    ),
                ),
            )
            return
        if self._add_result_image(
            out, name=f"{values['op']} @ m/z {values['left']:.3f}"
        ):
            self._status_bar.showMessage(self._tr("Image operation complete"))
            self._publish_ui_record(
                operation_key="image_math",
                title="Image Math",
                status="success",
                summary=f"Computed image {values['op']} operation.",
                parameters=dict(values),
                results={"Shape": self._volume_shape_text(np.asarray(out).shape)},
                provenance={"Source": "Current in-memory spectral image cube"},
            )
        else:
            self._publish_ui_record(
                operation_key="image_math",
                title="Image Math",
                status="warning",
                summary="Image operation was computed but could not be displayed.",
                parameters=dict(values),
                results={"Shape": self._volume_shape_text(np.asarray(out).shape)},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="viewer_unavailable",
                        message="Image viewer unavailable on this system.",
                    ),
                ),
            )

    def _on_topographic_strip(self) -> None:
        if not self._require_dataset():
            return
        values = self._prompt_form(
            "Topographic Strip",
            [
                ("species", "Species peak", "peak", 0.0, None),
                ("scale", "Scale (X)", "double", 100.0, (1.0, 100000.0, 1)),
                ("tol", "Tolerance (m/z)", "double", 0.25, (0.001, 100.0, 3)),
            ],
        )
        if values is None:
            return
        values = {**values, "cycle": self._current_cycle()}
        out = self._controller.topographic_strip_image(
            values["species"], scale=values["scale"], tolerance=values["tol"],
            cycle=values["cycle"]
        )
        if out is None:
            self._status_bar.showMessage(self._tr("Could not compute topographic strip."))
            self._publish_ui_record(
                operation_key="topographic_strip",
                title="Topographic Strip",
                status="warning",
                summary="Topographic strip could not be computed from the selected peak.",
                parameters=dict(values),
                results={"Output": "Not generated"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="topographic_strip_empty",
                        message="Could not compute topographic strip.",
                    ),
                ),
            )
            return
        if self._add_result_image(
            out, name=f"{self._tr('Topo strip')} @ m/z {values['species']:.3f}"
        ):
            self._status_bar.showMessage(self._tr("Topographic strip complete"))
            self._publish_ui_record(
                operation_key="topographic_strip",
                title="Topographic Strip",
                status="success",
                summary="Computed topographic strip image.",
                parameters=dict(values),
                results={"Shape": self._volume_shape_text(np.asarray(out).shape)},
                provenance={"Source": "Current in-memory spectral image cube"},
            )
        else:
            self._publish_ui_record(
                operation_key="topographic_strip",
                title="Topographic Strip",
                status="warning",
                summary="Topographic strip was computed but could not be displayed.",
                parameters=dict(values),
                results={"Shape": self._volume_shape_text(np.asarray(out).shape)},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="viewer_unavailable",
                        message="Image viewer unavailable on this system.",
                    ),
                ),
            )

    def _on_linescan(self) -> None:
        if not self._require_dataset():
            return
        # Default to a full-width horizontal line across the image centre so the
        # tool works out of the box; bound the coords to the image dimensions.
        height, width = self._controller.dataset.metadata.image_shape
        row_max = max(int(height) - 1, 0)
        col_max = max(int(width) - 1, 0)
        values = self._prompt_form(
            "Linescan",
            [
                ("mass", "Ion peak", "peak", 0.0, None),
                ("r0", "Start row", "int", row_max // 2, (0, row_max)),
                ("c0", "Start col", "int", 0, (0, col_max)),
                ("r1", "End row", "int", row_max // 2, (0, row_max)),
                ("c1", "End col", "int", col_max, (0, col_max)),
                ("w", "Averaging width (px)", "int", 3, (1, 99)),
                ("tol", "Tolerance (m/z)", "double", 0.25, (0.001, 100.0, 3)),
            ],
        )
        if values is None:
            return
        values = {**values, "cycle": self._current_cycle()}
        profile = self._controller.linescan_profile(
            values["mass"],
            (values["r0"], values["c0"]),
            (values["r1"], values["c1"]),
            width=values["w"],
            tolerance=values["tol"],
            cycle=values["cycle"],
        )
        if profile is None:
            self._status_bar.showMessage(self._tr("Could not compute linescan."))
            self._publish_ui_record(
                operation_key="linescan",
                title="Linescan",
                status="warning",
                summary="Linescan could not be computed from the selected path.",
                parameters=dict(values),
                results={"Output": "Not generated"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="linescan_empty",
                        message="Could not compute linescan.",
                    ),
                ),
            )
            return
        distances, intensities = profile
        if self._depth_panel is None:
            return
        calibration = self._image_layer_calibration()
        if calibration:
            distances = np.asarray(distances, dtype=float) * float(calibration["scale"][0])
            distance_label = "Distance (µm)"
        else:
            distance_label = "Distance (px)"
        self._depth_panel.set_log_scale(False)
        self._depth_panel.plot_spectrum(
            distances, intensities, title="Linescan"
        )
        self._depth_panel.set_axis_labels(distance_label, "Intensity (counts)")
        self._show_main_view("profiles")
        self._status_bar.showMessage(self._tr("Linescan complete"))
        distances_array = np.asarray(distances, dtype=float)
        intensities_array = np.asarray(intensities, dtype=float)
        preview_count = min(64, int(distances_array.size), int(intensities_array.size))
        notes = ()
        if distances_array.size > preview_count:
            notes = (
                f"Evidence table shows first {preview_count} of {distances_array.size} samples.",
            )
        self._publish_ui_record(
            operation_key="linescan",
            title="Linescan",
            status="success",
            summary="Computed line-scan profile.",
            parameters=dict(values),
            results={
                "Samples": int(distances_array.size),
                "Distance unit": distance_label,
                "Maximum intensity": float(np.nanmax(intensities_array))
                if intensities_array.size
                else 0.0,
            },
            evidence_columns=("Distance", "Intensity"),
            evidence_rows=tuple(
                (float(distances_array[index]), float(intensities_array[index]))
                for index in range(preview_count)
            ),
            notes=notes,
            provenance={"Source": "Current in-memory spectral image cube"},
        )

    def _on_cross_section(self) -> None:
        """XZ cross-section (depth × lateral) heatmap for one ion.

        Requires a depth-profile RAW. Prompts for ion m/z + tolerance, streams
        the RAW in a background worker (self-calibrating + frame-marker cycle
        segmentation), and displays the rendered XZ cross-section as a napari
        image layer.
        """
        from tof_sims_studio.workers.cross_section_worker import CrossSectionWorker

        dataset = self._controller.dataset
        if not self._is_raw_depth_dataset(dataset):
            self._status_bar.showMessage(
                self._raw_event_unavailable_reason(dataset)
                or self._tr("Cross-section requires a depth-profile RAW file.")
            )
            return
        raw_path = dataset.metadata.source_path
        values = self._prompt_form(
            "XZ Cross-Section",
            [
                ("mass", "Ion peak", "peak", 0.0, None),
                ("tol", "Tolerance (m/z)", "double", 0.25, (0.001, 10.0, 3)),
            ],
        )
        if values is None:
            return
        if self._cross_section_worker is not None and self._cross_section_worker.isRunning():
            self._status_bar.showMessage(self._tr("Streaming cross-section..."))
            return
        worker = CrossSectionWorker(raw_path, values["mass"], values["tol"], parent=self)
        worker.result_ready.connect(self._on_cross_section_result)
        worker.error_occurred.connect(self._on_cross_section_error)
        worker.progress_update.connect(self._status_bar.showMessage)
        worker.finished.connect(self._on_window_worker_finished)
        self._cross_section_worker = worker
        self._status_bar.showMessage(self._tr("Streaming cross-section..."))
        worker.start()

    def _on_cross_section_result(self, result) -> None:
        """Render the XZ cross-section as a napari image layer.

        Guarded on sender identity: a stream started against a previous dataset
        keeps running after a switch, and its result would otherwise be rendered
        and published as if it belonged to the dataset now loaded.
        """
        if self.sender() is not self._cross_section_worker:
            return

        from tof_sims_studio.core.analysis.cross_section import render_cross_section

        image = render_cross_section(result.xz_raw)
        label = f"XZ {result.ion_label}"
        if self._add_result_image(image, name=label, colormap="coolwarm"):
            # Also plot the per-cycle depth profile (the 1-D companion view).
            if self._depth_panel is not None:
                cycles = np.arange(result.calibration.n_cycles, dtype=float)
                if result.calibration.sputter_interval_s > 0:
                    cycles = cycles * result.calibration.sputter_interval_s
                    x_label = "Sputter time (s)"
                else:
                    x_label = "Cycle"
                self._depth_panel.set_log_scale(False)
                self._depth_panel.plot_spectrum(
                    cycles, result.series.counts_by_cycle.astype(float),
                    title=["XZ Cross-Section", Literal(f" — {result.ion_label}")],
                )
                self._depth_panel.set_axis_labels(x_label, "Intensity (counts)")
            self._status_bar.showMessage(self._tr("Cross-section complete"))
            self._publish_ui_record(
                operation_key="cross_section",
                title="XZ Cross-Section",
                status="success",
                summary=f"XZ cross-section for {result.ion_label}.",
                parameters={
                    "Ion peak": result.mass,
                    "Tolerance (m/z)": result.tolerance,
                },
                results={
                    "Cycles": result.calibration.n_cycles,
                    "Total counts": result.series.total_counts,
                    "Calibration RMS (ppm)": round(result.calibration.rms_residual_ppm, 1),
                    "Y band": f"{result.y_band[0]}–{result.y_band[1]}",
                },
                provenance={"Source": result.calibration and "Self-calibrated depth-profile RAW"},
            )
        else:
            self._publish_ui_record(
                operation_key="cross_section",
                title="XZ Cross-Section",
                status="warning",
                summary="Cross-section was computed but could not be displayed.",
                parameters={"Ion peak": result.mass, "Tolerance (m/z)": result.tolerance},
                results={"Total counts": result.series.total_counts},
            )

    def _on_cross_section_error(self, message: str) -> None:
        if self.sender() is not self._cross_section_worker:
            return

        self._status_bar.showMessage(self._tr("Could not compute cross-section."))
        self._publish_failure(
            operation_key="cross_section",
            title="XZ Cross-Section",
            message=message,
        )

    def _on_roi_stats(self) -> None:
        """Compute statistics (mean/sum/std/median) over a rectangular ROI.

        Prompts for the current ion image's top-left and bottom-right corners,
        then computes quantitative stats over that region — the basic operation
        for comparing signal strength between regions or samples.
        """
        if not self._require_dataset():
            return
        dataset = self._controller.dataset
        if dataset is None:
            return
        height, width = dataset.metadata.image_shape
        values = self._prompt_form(
            "ROI Statistics",
            [
                ("r0", "Top row", "int", 0, (0, height - 1)),
                ("c0", "Left col", "int", 0, (0, width - 1)),
                ("r1", "Bottom row", "int", height - 1, (0, height - 1)),
                ("c1", "Right col", "int", width - 1, (0, width - 1)),
                ("mass", "Ion peak", "peak", 0.0, None),
                ("tol", "Tolerance (m/z)", "double", 0.25, (0.001, 10.0, 3)),
            ],
        )
        if values is None:
            return
        values = {**values, "cycle": self._current_cycle()}
        image = self._controller.get_ion_image(
            values["mass"], tolerance=values["tol"], cycle=values["cycle"]
        )
        if image is None:
            self._status_bar.showMessage(self._tr("Could not build ion image."))
            return
        from tof_sims_studio.core.analysis.roi_stats import stats_for_rect

        stats = stats_for_rect(
            image, values["r0"], values["c0"], values["r1"], values["c1"]
        )
        self._show_main_view("images")
        self._add_result_image(image, name=f"ROI m/z {values['mass']:.3f}")
        self._publish_ui_record(
            operation_key="roi_stats",
            title="ROI Statistics",
            status="success",
            summary=(
                f"ROI [{values['r0']},{values['c0']}]-[{values['r1']},{values['c1']}] "
                f"for m/z {values['mass']:.3f}: mean={stats.mean:.2f}, "
                f"sum={stats.sum:.0f}, pixels={stats.pixel_count}."
            ),
            parameters=dict(values),
            results=stats.to_dict(),
            provenance={"Source": "Current in-memory spectral image cube"},
        )
        self._properties_panel.log(
            f"ROI: mean={stats.mean:.2f} sum={stats.sum:.0f} "
            f"std={stats.std:.2f} median={stats.median:.2f} "
            f"pixels={stats.pixel_count} ({stats.area_fraction*100:.1f}% of image)"
        )

    def _on_bin_image(self) -> None:
        """Block-sum the active image layer by 2/4/8 (TOF-DR "Bin" denoise).

        Counts are conserved; the new layer's pixel size scales with the bin
        block so the on-canvas scale bar stays truthful.
        """
        if not self._require_dataset():
            return
        try:
            canvas = self._ensure_napari_canvas()
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            return
        layer = getattr(canvas.viewer.layers.selection, "active", None)
        data = getattr(layer, "data", None)
        if layer is None or data is None or np.ndim(data) != 2:
            self._status_bar.showMessage(
                self._tr(
                    "Select a 2D image layer first; RGB and 3D layers cannot be binned."
                )
            )
            return
        values = self._prompt_form(
            "Bin Pixels",
            [("factor", "Bin factor", "combo", "2", ["2", "4", "8"])],
        )
        if values is None:
            return
        factor = int(values["factor"])
        from tof_sims_studio.core.imaging.operations import bin_image

        source = np.asarray(data, dtype=float)
        try:
            binned = bin_image(source, factor)
        except ValueError as exc:
            self._status_bar.showMessage(str(exc))
            return
        try:
            scale = tuple(float(s) * factor for s in layer.scale[-2:])
        except (AttributeError, TypeError, ValueError, IndexError):
            scale = None
        kwargs: dict[str, object] = {}
        if scale is not None:
            kwargs["scale"] = scale
            units = getattr(layer, "units", None)
            if units is not None:
                kwargs["units"] = tuple(units)[-2:]
        colormap = getattr(layer, "colormap", None)
        self._show_main_view("images")
        try:
            canvas.add_image(
                binned,
                name=f"{layer.name} Bin{factor}",
                colormap=getattr(colormap, "name", "viridis"),
                **kwargs,
            )
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            return
        self._publish_ui_record(
            operation_key="bin_image",
            title="Bin Pixels",
            status="success",
            summary=(
                f"{layer.name} binned {factor}×{factor}: "
                f"{source.shape[0]}×{source.shape[1]} → "
                f"{binned.shape[0]}×{binned.shape[1]} px."
            ),
            parameters={"Layer": layer.name, "Bin factor": factor},
            results={
                "Input shape": f"{source.shape[0]}×{source.shape[1]}",
                "Output shape": f"{binned.shape[0]}×{binned.shape[1]}",
                "Total counts (conserved)": float(source.sum()),
                "Max pixel": float(binned.max()) if binned.size else 0.0,
            },
        )
        self._update_action_states()
