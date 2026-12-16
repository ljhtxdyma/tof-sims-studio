"""3D volume and napari viewer handlers (moved out of MainWindow).

Source loading, channel display, iso-surface modelling/export,
A/B overlay, camera presets and orthogonal projections. Numerical
volume work stays in ``core.volume`` and the viewer layer.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QFileDialog, QListWidgetItem, QWidget

from tof_sims_studio.core.operation_record import OperationIssue, OperationRecord
from tof_sims_studio.ui.i18n import Literal
from tof_sims_studio.ui.volume_controls_panel import build_volume_controls_panel

if TYPE_CHECKING:
    from tof_sims_studio.ui.napari_canvas import NapariCanvas


class VolumeHandlersMixin:
    """Mixin for ``MainWindow``; relies on its widget and controller state."""

    def _generate_3d_for_selected(self) -> None:
        peak = self._selected_peak()
        dataset = self._controller.dataset
        if peak is None or not self._is_raw_depth_dataset(dataset):
            self._status_bar.showMessage(
                self._raw_event_unavailable_reason(dataset)
                or self._tr("3D requires a depth-profile dataset.")
            )
            return
        from tof_sims_studio.core.peaklist import peak_window_from_mapping

        mass, tolerance = self._peak_integration_mass_tolerance(peak)
        label = str(peak.get("ion_label") or peak.get("formula") or f"m/z {mass:.3f}")
        self._start_ion_volume(
            mass, label, mode="3d", tolerance=tolerance,
            display_bounds=peak_window_from_mapping(peak),
        )

    def _build_volume_viewer_tab(self) -> QWidget:
        return build_volume_controls_panel(self)

    def _ensure_napari_canvas(self) -> NapariCanvas:
        if self._napari_canvas is not None:
            return self._napari_canvas
        if self._napari_unavailable_reason is not None:
            raise RuntimeError(self._napari_unavailable_reason)
        from tof_sims_studio.ui.napari_canvas import NapariCanvas

        # One shared canvas; the active CanvasHostView reparents it in on view
        # switch. Created parented + hidden so it never flashes as its own window.
        try:
            self._napari_canvas = NapariCanvas(self)
        except Exception as exc:
            self._napari_unavailable_reason = str(exc) or type(exc).__name__
            raise
        self._napari_canvas.pixel_clicked.connect(self._on_pixel_clicked)
        # Keep the TOF-DR-style Cts/Max/Scale info strip in sync with the
        # active layer (selection changes, insert/remove, data updates).
        selection = self._napari_canvas.viewer.layers.selection.events
        selection.active.connect(self._on_active_layer_changed)
        layers = self._napari_canvas.viewer.layers.events
        layers.inserted.connect(self._on_active_layer_changed)
        layers.removed.connect(self._on_active_layer_changed)
        self._napari_canvas.hide()
        return self._napari_canvas

    def _on_active_layer_changed(self, _event=None) -> None:
        self._update_image_layer_info()

    def _update_image_layer_info(self) -> None:
        """TOF-DR-style per-image Cts/Max/Scale caption for the active layer."""
        host = getattr(self, "_images_view", None)
        canvas = getattr(self, "_napari_canvas", None)
        if host is None:
            return
        layer = None
        if canvas is not None:
            layer = getattr(canvas.viewer.layers.selection, "active", None)
        data = getattr(layer, "data", None)
        if layer is None or data is None or not hasattr(data, "shape"):
            host.set_info("")
            return
        arr = np.asarray(data)
        total = float(np.nansum(arr)) if arr.size else 0.0
        maximum = float(np.nanmax(arr)) if arr.size else 0.0
        shape_text = "×".join(str(int(n)) for n in arr.shape[-2:])
        scale_text = ""
        try:
            pixel_size = float(tuple(layer.scale)[-1])
            from tof_sims_studio.ui.napari_canvas import NapariCanvas

            unit = NapariCanvas._display_unit(
                tuple(getattr(layer, "units", ("px", "px")))[-1]
            )
            if pixel_size and pixel_size != 1.0:
                scale_text = f" · Scale: {pixel_size:.3g} {unit}/px"
        except (TypeError, ValueError, IndexError):
            pass
        host.set_info(
            f"{layer.name} — Cts: {total:,.0f} · Max: {maximum:,.0f} · "
            f"{shape_text} px{scale_text}"
        )

    def _open_volume_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Open 3D Volume"),
            "",
            self._tr("3D Volumes (*.h5 *.hdf5 *.npz);;All Files (*)"),
        )
        if path:
            self._load_volume_source(Path(path))

    def _open_volume_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            self._tr("Open NPZ Volume Folder"),
            "",
        )
        if path:
            self._load_volume_source(Path(path))

    @staticmethod
    def _is_volume_path(path: Path) -> bool:
        suffix = path.suffix.lower()
        if suffix in {".h5", ".hdf5", ".npz"}:
            return True
        return path.is_dir() and any(path.glob("*.npz"))

    def _load_volume_source(self, path: Path) -> None:
        from tof_sims_studio.core.volume import open_volume_data_source

        try:
            source = open_volume_data_source(path)
        except Exception as exc:
            message = f"{self._tr('3D volume open failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_source_open",
                title="3D Volume Source",
                message=str(exc),
                parameters={"Source": str(path)},
            )
            return

        replacing_event_worker = self._depth_worker is not None or self._ion_volume_worker is not None
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        self._ion_volume_cache = None
        if replacing_event_worker:
            self._finish_task_progress()
        self._volume_source = source
        self._active_path = Path(path)
        self._update_window_title()
        self._current_volume_data = None
        self._current_volume_context = None
        self._update_volume_projections()
        self._volume_peak_list.clear()
        for peak in source.peaks:
            mass_text = f"m/z {peak.mass:.4f}" if peak.mass is not None else "m/z n/a"
            item = QListWidgetItem(f"{peak.label}    {mass_text}")
            item.setData(Qt.UserRole, peak.key)
            self._volume_peak_list.addItem(item)

        if self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
        source_name = path.name if path.name else str(path)
        status = (
            f"3D volume source loaded: {source_name} | "
            f"{len(source.peaks)} peaks | {source.ion_mode}"
        )
        self._volume_status.setText(status)
        self._properties_panel.log(status)
        self._show_main_view("volume")
        self._status_bar.showMessage(status)
        evidence_columns, evidence_rows, evidence_notes = self._volume_source_evidence(
            source
        )
        issues = self._volume_source_issues(source)
        self._publish_ui_record(
            operation_key="volume_source_open",
            title="3D Volume Source",
            status="warning" if issues else "success",
            summary=f"Loaded {len(source.peaks)} 3D peak channel(s) from {source_name}.",
            parameters={"Source": str(path)},
            results={
                "Peak channels": len(source.peaks),
                "Ion mode": source.ion_mode,
                "Skipped files": len(getattr(source, "skipped_files", ()) or ()),
            },
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=evidence_notes,
            provenance={"Reader": type(source).__name__},
            issues=issues,
        )
        self._update_volume_button_states()

    def _open_volume_compare_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Open B 3D Volume"),
            "",
            self._tr("3D Volumes (*.h5 *.hdf5 *.npz);;All Files (*)"),
        )
        if path:
            self._load_volume_compare_source(Path(path))

    def _open_volume_compare_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            self._tr("Open B NPZ Volume Folder"),
            "",
        )
        if path:
            self._load_volume_compare_source(Path(path))

    def _load_volume_compare_source(self, path: Path) -> None:
        from tof_sims_studio.core.volume import open_volume_data_source

        try:
            source = open_volume_data_source(path)
        except Exception as exc:
            message = f"{self._tr('B 3D volume open failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_compare_source_open",
                title="3D Compare Source",
                message=str(exc),
                parameters={"Source": str(path), "Role": "B"},
            )
            return

        self._volume_compare_source = source
        self._volume_compare_peak_combo.clear()
        for peak in source.peaks:
            mass_text = f"{peak.mass:.4f} amu" if peak.mass is not None else "mass n/a"
            self._volume_compare_peak_combo.addItem(f"{peak.label}    {mass_text}", peak.key)
        status = f"B 3D volume source loaded: {path.name} | {len(source.peaks)} peaks"
        self._volume_status.setText(status)
        self._properties_panel.log(status)
        self._status_bar.showMessage(status)
        evidence_columns, evidence_rows, evidence_notes = self._volume_source_evidence(
            source
        )
        issues = self._volume_source_issues(source)
        self._publish_ui_record(
            operation_key="volume_compare_source_open",
            title="3D Compare Source",
            status="warning" if issues else "success",
            summary=f"Loaded {len(source.peaks)} B-side 3D peak channel(s) from {path.name}.",
            parameters={"Source": str(path), "Role": "B"},
            results={
                "Peak channels": len(source.peaks),
                "Ion mode": source.ion_mode,
                "Skipped files": len(getattr(source, "skipped_files", ()) or ()),
            },
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=evidence_notes,
            provenance={"Reader": type(source).__name__},
            issues=issues,
        )
        self._update_volume_button_states()

    def _on_export_iso_mesh(self) -> None:
        """Extract the current 3D volume's iso-surface as a triangle mesh and save
        it as PLY (the open equivalent of an official TOF-DR .3DM model)."""
        data = getattr(self, "_current_volume_data", None)
        if data is None:
            message = self._tr("Load a 3D volume first.")
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_mesh_export",
                title="Iso-Surface Mesh Export",
                status="warning",
                summary="No rendered 3D volume is available for mesh export.",
                results={"Required state": "Rendered 3D volume"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_not_rendered",
                        message="Load a 3D volume first.",
                    ),
                ),
            )
            return
        source_context = dict(self._current_volume_context or {})
        from tof_sims_studio.core.volume import (
            default_iso_threshold,
            iso_surface_mesh,
            write_mesh_ply,
        )

        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Export iso-surface mesh"),
            "iso_surface.ply",
            "PLY mesh (*.ply)",
        )
        if not path:
            return

        def _extract():
            threshold = default_iso_threshold(data)
            vmin, vmax = float(np.min(data)), float(np.max(data))
            if not (vmin < threshold < vmax):  # degenerate -> fall back to mid-range
                threshold = vmin + 0.5 * (vmax - vmin)
            verts, faces = iso_surface_mesh(data, threshold)
            write_mesh_ply(verts, faces, path)
            return len(verts), len(faces), threshold

        result = self._run_busy(
            self._tr("Extracting iso-surface mesh..."),
            _extract,
            error_title="Export Iso-Surface Mesh",
            fail_message="Mesh export failed",
            operation_key="volume_mesh_export",
            failure_parameters={"Output path": str(path)},
            failure_source_context=source_context,
        )
        if result is None:
            return
        n_verts, n_faces, threshold = result
        message = self._tr("Mesh exported: {v} vertices, {f} faces").format(
            v=n_verts, f=n_faces
        )
        self._status_bar.showMessage(message)
        self._properties_panel.log(message)
        self._publish_ui_record(
            operation_key="volume_mesh_export",
            title="Iso-Surface Mesh Export",
            status="success",
            summary=f"Exported iso-surface mesh to {Path(path).name}.",
            parameters={
                "Output path": str(path),
                "Iso threshold": float(threshold),
            },
            results={
                "Vertices": int(n_verts),
                "Faces": int(n_faces),
                "Format": "PLY",
            },
            provenance={
                "Source": "Current rendered 3D volume",
                "Algorithm": "Iso-surface extraction",
            },
            source_context=source_context,
        )

    def _volume_render_kwargs(self, data) -> dict:
        """Rendering kwargs for add_volume from the viewer's mode + opacity controls."""
        opacity = float(self._volume_opacity.value())
        if self._volume_render_combo.currentData() == "iso":
            from tof_sims_studio.core.volume import dual_threshold_iso_model

            lower = (
                float(self._volume_iso_lower.value())
                if hasattr(self, "_volume_iso_lower")
                else 20.0
            )
            _model, threshold, _ceiling = dual_threshold_iso_model(
                data, lower, 100.0
            )
            return {
                "rendering": "iso",
                "opacity": opacity,
                "iso_threshold": threshold,
            }
        return {"rendering": "attenuated_mip", "opacity": opacity}

    def _update_volume_projections(self, data=None, label: str = "") -> None:
        """Push the current volume into the orthogonal projection panel."""
        panel = getattr(self, "_volume_projection_panel", None)
        if panel is None:
            return
        panel.set_volume(data, label=label, tr=self._tr)

    def _make_iso_model(self) -> None:
        """TOF-DR "Make Model": frame the object with dual thresholds and render
        the iso-surface model of the current 3D volume."""
        data = getattr(self, "_current_volume_data", None)
        if data is None or np.asarray(data).size == 0:
            message = self._tr("Load a 3D volume first.")
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_make_model",
                title="Iso-Surface Model",
                status="warning",
                summary="No rendered 3D volume is available for modelling.",
                results={"Required state": "Rendered 3D volume"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_not_rendered",
                        message="Load a 3D volume first.",
                    ),
                ),
            )
            return
        lower = float(self._volume_iso_lower.value())
        upper = float(self._volume_iso_upper.value())
        from tof_sims_studio.core.volume import dual_threshold_iso_model

        try:
            model, threshold, ceiling = dual_threshold_iso_model(data, lower, upper)
        except ValueError:
            message = self._tr("Lower threshold must be below the upper threshold.")
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_make_model",
                title="Iso-Surface Model",
                status="warning",
                summary="Invalid dual thresholds for the iso-surface model.",
                parameters={
                    "Lower threshold (%)": lower,
                    "Upper threshold (%)": upper,
                },
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_threshold_order",
                        message="Lower threshold must be below the upper threshold.",
                    ),
                ),
            )
            return

        label = self._current_volume_label()
        try:
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_volume(
                model,
                name=f"{label} model",
                contrast_limits=(float(np.min(model)), ceiling),
                rendering="iso",
                opacity=float(self._volume_opacity.value()),
                iso_threshold=threshold,
            )
        except Exception as exc:
            message = f"{self._tr('Iso-surface model failed')}: {exc}"
            self._properties_panel.log(message)
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_make_model",
                title="Iso-Surface Model",
                message=str(exc),
                parameters={
                    "Lower threshold (%)": lower,
                    "Upper threshold (%)": upper,
                },
            )
            return
        self._update_volume_projections(model, label=label)
        voxel_count = int(np.count_nonzero(np.asarray(data) >= threshold))
        message = self._tr("Iso-surface model built: {label}").format(label=label)
        self._volume_status.setText(message)
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)
        self._publish_ui_record(
            operation_key="volume_make_model",
            title="Iso-Surface Model",
            status="success",
            summary=f"Built iso-surface model for {label}.",
            parameters={
                "Lower threshold (%)": lower,
                "Upper threshold (%)": upper,
                "Opacity": float(self._volume_opacity.value()),
            },
            results={
                "Iso threshold": float(threshold),
                "Upper ceiling": float(ceiling),
                "Voxels above threshold": voxel_count,
            },
            provenance={
                "Source": "Current rendered 3D volume",
                "Algorithm": "Dual-threshold iso-surface",
            },
        )

    def _current_volume_label(self) -> str:
        item = (
            self._volume_peak_list.currentItem()
            if hasattr(self, "_volume_peak_list")
            else None
        )
        if item is not None:
            return str(item.text()).split("    ")[0]
        return self._tr("Volume")

    def _load_selected_volume(self) -> None:
        if self._volume_source is None:
            message = self._tr("No 3D volume source loaded.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_channel_load",
                title="3D Volume Channel",
                status="warning",
                summary="No 3D volume source is loaded.",
                results={"Required state": "3D volume source"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_source_missing",
                        message="No 3D volume source loaded.",
                    ),
                ),
            )
            return

        item = self._volume_peak_list.currentItem()
        if item is None and self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
            item = self._volume_peak_list.currentItem()
        if item is None:
            message = self._tr("No 3D peak channel selected.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_channel_load",
                title="3D Volume Channel",
                status="warning",
                summary="No 3D peak channel is selected.",
                results={"Available channels": self._volume_peak_list.count()},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_channel_missing",
                        message="No 3D peak channel selected.",
                    ),
                ),
            )
            return

        key = str(item.data(Qt.UserRole) or item.text())
        peak = self._volume_source.peak_by_label(key)
        label = peak.label if peak is not None else key
        try:
            display = self._prepared_volume_display(self._volume_source, key)
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_volume(
                display.data,
                name=label,
                contrast_limits=display.contrast_limits,
                **self._volume_render_kwargs(display.data),
            )
            self._current_volume_data = display.data
            self._current_volume_context = self._volume_operation_context(
                OperationRecord.create(operation_key="volume_channel_load", title="",
                                       status="success", summary="")
            )
            self._update_volume_projections(display.data, label=label)
        except Exception as exc:
            message = f"{self._tr('3D volume load failed')}: {exc}"
            self._properties_panel.log(message)
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_channel_load",
                title="3D Volume Channel",
                message=str(exc),
                parameters={"Peak channel": label, "Source key": key},
            )
            return

        message = (
            f"3D volume loaded: {label} | "
            f"shape {display.data.shape[0]} x {display.data.shape[1]} x {display.data.shape[2]}"
        )
        self._volume_status.setText(message)
        self._properties_panel.log(message)
        self._show_main_view("volume")
        self._status_bar.showMessage(message)
        render_mode = str(self._volume_render_combo.currentData() or "")
        self._publish_ui_record(
            operation_key="volume_channel_load",
            title="3D Volume Channel",
            status="success",
            summary=f"Rendered 3D channel {label}.",
            parameters={
                "Peak channel": label,
                "Source key": key,
                "Crop fraction": self._volume_crop_fraction(),
                "Downsample": self._volume_downsample_factor(),
                "Log intensity": self._volume_log_check.isChecked(),
                "Rendering": render_mode,
                "Opacity": float(self._volume_opacity.value()),
            },
            results={
                "Shape": self._volume_shape_text(display.data.shape),
                "Contrast low": float(display.contrast_limits[0]),
                "Contrast high": float(display.contrast_limits[1]),
                "Peak mass": "" if peak is None or peak.mass is None else peak.mass,
            },
            evidence_columns=("Peak channel", "Mass (m/z)", "Shape", "Source file"),
            evidence_rows=(
                (
                    label,
                    "" if peak is None or peak.mass is None else f"{peak.mass:.6f}",
                    self._volume_shape_text(display.data.shape),
                    "" if peak is None else peak.source_file,
                ),
            ),
            provenance={
                "Reader": type(self._volume_source).__name__,
                "Viewer": "napari" if self._napari_canvas is not None else "lazy canvas",
            },
        )
        self._update_volume_button_states()

    def _plot_selected_volume_depth_profile(self) -> None:
        if self._volume_source is None:
            message = self._tr("No 3D volume source loaded.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_depth_profile",
                title="3D Depth Profile",
                status="warning",
                summary="No 3D volume source is loaded.",
                results={"Required state": "3D volume source"},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_source_missing",
                        message="No 3D volume source loaded.",
                    ),
                ),
            )
            return
        item = self._volume_peak_list.currentItem()
        if item is None and self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
            item = self._volume_peak_list.currentItem()
        if item is None:
            message = self._tr("No 3D peak channel selected.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_depth_profile",
                title="3D Depth Profile",
                status="warning",
                summary="No 3D peak channel is selected.",
                results={"Available channels": self._volume_peak_list.count()},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_channel_missing",
                        message="No 3D peak channel selected.",
                    ),
                ),
            )
            return
        key = str(item.data(Qt.UserRole) or item.text())
        peak = self._volume_source.peak_by_label(key)
        label = peak.label if peak is not None else key
        try:
            profile = self._volume_source.depth_profile(
                key,
                crop_fraction=self._volume_crop_fraction(),
            )
        except Exception as exc:
            message = f"{self._tr('Depth profile failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_depth_profile",
                title="3D Depth Profile",
                message=str(exc),
                parameters={"Peak channel": label, "Source key": key},
            )
            return

        x_axis = np.arange(profile.size, dtype=float)
        y_axis = np.asarray(profile, dtype=float)
        positive = y_axis[y_axis > 0]
        floor = float(positive.min()) if positive.size else 1.0
        y_axis = np.clip(y_axis, floor, None)
        if self._depth_panel is None:
            return
        self._depth_panel.plot_spectrum(
            x_axis,
            y_axis,
            title=["Depth profile", Literal(f": {label}")],
            color="#0b6fa4",
        )
        self._depth_panel.set_axis_labels("Cycle / slice", "Intensity (counts)")
        self._depth_panel.set_log_scale(True)
        self._label_depth_curve_end(label, "#0b6fa4")
        self._depth_curve_entries = [
            {"label": label, "mass": None, "roi": "3D volume", "color": "#0b6fa4"}
        ]
        # Imported-volume curves are a separate source/axis from RAW requests.
        self._retire_window_worker("_depth_worker")
        self._depth_curve_requests = []
        self._rebuild_depth_curve_table()
        self._show_main_view("profiles")
        message = f"Depth profile plotted: {label}"
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)
        raw_profile = np.asarray(profile, dtype=float)
        preview = tuple(
            (int(index), float(value))
            for index, value in enumerate(raw_profile[:64])
        )
        notes = ()
        if raw_profile.size > len(preview):
            notes = (f"Evidence table shows first {len(preview)} of {raw_profile.size} slices.",)
        self._publish_ui_record(
            operation_key="volume_depth_profile",
            title="3D Depth Profile",
            status="success",
            summary=f"Plotted depth profile for {label}.",
            parameters={
                "Peak channel": label,
                "Source key": key,
                "Crop fraction": self._volume_crop_fraction(),
                "Display Y scale": "log",
            },
            results={
                "Slices": int(raw_profile.size),
                "Total intensity": float(np.nansum(raw_profile)),
                "Maximum slice intensity": float(np.nanmax(raw_profile))
                if raw_profile.size
                else 0.0,
                "Positive floor": floor,
            },
            evidence_columns=("Slice", "Intensity"),
            evidence_rows=preview,
            notes=notes,
            provenance={"Reader": type(self._volume_source).__name__},
        )

    def _load_compare_volume_overlay(self) -> None:
        if self._volume_source is None or self._volume_compare_source is None:
            message = self._tr("Open both A and B 3D volume sources first.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_compare_overlay",
                title="3D A/B Overlay",
                status="warning",
                summary="Both A and B 3D volume sources are required for overlay.",
                results={
                    "A source loaded": self._volume_source is not None,
                    "B source loaded": self._volume_compare_source is not None,
                },
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_compare_source_missing",
                        message="Open both A and B 3D volume sources first.",
                    ),
                ),
            )
            return
        item = self._volume_peak_list.currentItem()
        if item is None and self._volume_peak_list.count():
            self._volume_peak_list.setCurrentRow(0)
            item = self._volume_peak_list.currentItem()
        b_key = self._volume_compare_peak_combo.currentData()
        if item is None or b_key is None:
            message = self._tr("Select A and B peak channels first.")
            self._volume_status.setText(message)
            self._status_bar.showMessage(message)
            self._publish_ui_record(
                operation_key="volume_compare_overlay",
                title="3D A/B Overlay",
                status="warning",
                summary="A and B peak channels must both be selected.",
                results={
                    "A channels": self._volume_peak_list.count(),
                    "B channels": self._volume_compare_peak_combo.count(),
                },
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="volume_compare_channel_missing",
                        message="Select A and B peak channels first.",
                    ),
                ),
            )
            return

        a_key = str(item.data(Qt.UserRole) or item.text())
        b_key = str(b_key)
        a_peak = self._volume_source.peak_by_label(a_key)
        b_peak = self._volume_compare_source.peak_by_label(b_key)
        a_label = a_peak.label if a_peak is not None else a_key
        b_label = b_peak.label if b_peak is not None else b_key
        try:
            a_display = self._prepared_volume_display(self._volume_source, a_key)
            b_display = self._prepared_volume_display(self._volume_compare_source, b_key)
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_volume(
                a_display.data,
                name=f"A: {a_label}",
                colormap="magma",
                contrast_limits=a_display.contrast_limits,
                opacity=0.62,
            )
            canvas.add_volume(
                b_display.data,
                name=f"B: {b_label}",
                colormap="green",
                contrast_limits=b_display.contrast_limits,
                opacity=0.58,
            )
            self._current_volume_data = a_display.data
            self._current_volume_context = self._volume_operation_context(
                OperationRecord.create(operation_key="volume_compare_overlay", title="",
                                       status="success", summary="")
            )
            self._update_volume_projections(
                a_display.data, label=f"A: {a_label} / B: {b_label}"
            )
        except Exception as exc:
            message = f"{self._tr('A/B overlay failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_compare_overlay",
                title="3D A/B Overlay",
                message=str(exc),
                parameters={"A channel": a_label, "B channel": b_label},
            )
            return

        message = f"A/B overlay loaded: {a_label} vs {b_label}"
        self._volume_status.setText(message)
        self._properties_panel.log(message)
        self._show_main_view("volume")
        self._status_bar.showMessage(message)
        self._publish_ui_record(
            operation_key="volume_compare_overlay",
            title="3D A/B Overlay",
            status="success",
            summary=f"Loaded A/B overlay: {a_label} vs {b_label}.",
            parameters={
                "A channel": a_label,
                "B channel": b_label,
                "Crop fraction": self._volume_crop_fraction(),
                "Downsample": self._volume_downsample_factor(),
                "Log intensity": self._volume_log_check.isChecked(),
            },
            results={
                "A shape": self._volume_shape_text(a_display.data.shape),
                "B shape": self._volume_shape_text(b_display.data.shape),
                "A colormap": "magma",
                "B colormap": "green",
            },
            evidence_columns=("Role", "Peak channel", "Mass (m/z)", "Shape", "Source file"),
            evidence_rows=(
                (
                    "A",
                    a_label,
                    "" if a_peak is None or a_peak.mass is None else f"{a_peak.mass:.6f}",
                    self._volume_shape_text(a_display.data.shape),
                    "" if a_peak is None else a_peak.source_file,
                ),
                (
                    "B",
                    b_label,
                    "" if b_peak is None or b_peak.mass is None else f"{b_peak.mass:.6f}",
                    self._volume_shape_text(b_display.data.shape),
                    "" if b_peak is None else b_peak.source_file,
                ),
            ),
            provenance={
                "A reader": type(self._volume_source).__name__,
                "B reader": type(self._volume_compare_source).__name__,
            },
        )
        self._update_volume_button_states()

    def _record_volume_turntable_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Record 3D Turntable"),
            "",
            self._tr("GIF (*.gif);;MP4 (*.mp4);;All Files (*)"),
        )
        if not path:
            return
        try:
            frames = self._ensure_napari_canvas().record_turntable(path)
        except Exception as exc:
            message = f"{self._tr('Turntable export failed')}: {exc}"
            self._properties_panel.log(message)
            self._status_bar.showMessage(message)
            self._publish_failure(
                operation_key="volume_turntable_export",
                title="3D Turntable Export",
                message=str(exc),
                parameters={"Output path": str(path)},
            )
            return
        message = f"{self._tr('Turntable exported')}: {path} ({frames} frames)"
        self._properties_panel.log(message)
        self._status_bar.showMessage(message)
        self._publish_ui_record(
            operation_key="volume_turntable_export",
            title="3D Turntable Export",
            status="success",
            summary=f"Exported 3D turntable animation to {Path(path).name}.",
            parameters={"Output path": str(path)},
            results={"Frames": int(frames), "Format": Path(path).suffix.lower()},
            provenance={"Viewer": "napari"},
        )

    def _prepared_volume_display(self, source, key: str):
        from tof_sims_studio.core.volume import preprocess_volume_for_display

        volume = source.get_volume(
            key,
            crop_fraction=self._volume_crop_fraction(),
        )
        return preprocess_volume_for_display(
            volume,
            downsample=self._volume_downsample_factor(),
            log_scale=self._volume_log_check.isChecked(),
        )

    def _save_volume_camera_preset(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("Save 3D View Preset"),
            "",
            self._tr("JSON (*.json);;All Files (*)"),
        )
        if not path:
            return
        try:
            self._ensure_napari_canvas().save_camera_preset(path)
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            self._publish_failure(
                operation_key="volume_view_preset_save",
                title="3D View Preset Save",
                message=str(exc),
                parameters={"Preset path": str(path)},
            )
            return
        self._properties_panel.log(f"{self._tr('Saved 3D view preset')}: {path}")
        self._publish_ui_record(
            operation_key="volume_view_preset_save",
            title="3D View Preset Save",
            status="success",
            summary=f"Saved 3D view preset to {Path(path).name}.",
            parameters={"Preset path": str(path)},
            results={"Format": "JSON"},
            provenance={"Viewer": "napari camera state"},
        )

    def _load_volume_camera_preset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("Load 3D View Preset"),
            "",
            self._tr("JSON (*.json);;All Files (*)"),
        )
        if not path:
            return
        try:
            self._ensure_napari_canvas().load_camera_preset(path)
        except Exception as exc:
            self._log_viewer_unavailable(exc)
            self._publish_failure(
                operation_key="volume_view_preset_load",
                title="3D View Preset Load",
                message=str(exc),
                parameters={"Preset path": str(path)},
            )
            return
        self._properties_panel.log(f"{self._tr('Loaded 3D view preset')}: {path}")
        self._publish_ui_record(
            operation_key="volume_view_preset_load",
            title="3D View Preset Load",
            status="success",
            summary=f"Loaded 3D view preset from {Path(path).name}.",
            parameters={"Preset path": str(path)},
            results={"Format": "JSON"},
            provenance={"Viewer": "napari camera state"},
        )

    def _volume_downsample_factor(self) -> int:
        text = self._volume_downsample_combo.currentText().strip().lower().replace("x", "")
        try:
            return max(1, int(text))
        except ValueError:
            return 1

    def _volume_crop_fraction(self) -> float:
        text = self._volume_crop_combo.currentText().strip().replace("%", "")
        try:
            return max(0.01, min(1.0, float(text) / 100.0))
        except ValueError:
            return 1.0
