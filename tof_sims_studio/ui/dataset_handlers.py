"""Dataset display and cycle-selection handlers (moved out of MainWindow).

Publishes loaded/metadata-only datasets, streamed total spectra and
cycle changes while keeping derived analysis state invalidated at the
same dataset boundary.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QHBoxLayout, QLabel, QSlider, QWidget

from tof_sims_studio.core.operation_record import OperationRecord


def _is_depth_profile_memory_limit_message(message: str) -> bool:
    normalized = str(message or "").lower()
    return (
        "full depth profile cube" in normalized
        or "in-memory reader limit" in normalized
        or "streaming depth profile analysis pipeline" in normalized
    )


class DatasetDisplayMixin:
    """Mixin for ``MainWindow``; relies on its widget and controller state."""

    def _on_dataset_loaded(self, dataset) -> None:
        self._display_dataset(dataset)
        self._record_recent_file(str(self._active_path or ""))

    def _on_metadata_loaded(self, dataset, message: str) -> None:
        # Metadata-only is still a successful open (large depth profiles take
        # this path), so it belongs in Recent Files.
        self._display_dataset(dataset, load_message=message)
        self._record_recent_file(str(self._active_path or ""))

    def _on_total_spectrum_ready(self, mass_axis, intensity) -> None:
        """Plot a streamed total spectrum for depth-profile / oversized files that
        were loaded metadata-only (no in-memory cube). Best-effort and isolated so
        it can never disrupt the rest of the UI."""
        try:
            self._spec_mass_axis = np.asarray(mass_axis, dtype=float)
            self._spec_intensity = np.asarray(intensity, dtype=float)
            dataset = self._controller.dataset
            label = None
            if dataset is not None:
                self._spec_polarity = dataset.metadata.polarity or "Positive"
                label = Path(dataset.metadata.source_path).stem if dataset.metadata.source_path else None
            if self._spectrum_overlay_mode and self._spectrum_panel._current_mass_axis is not None:
                self._spectrum_panel.overlay_spectrum(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    label=label or "overlay",
                    color="#e74c3c",
                )
            else:
                self._spectrum_panel.plot_spectrum(
                    self._spec_mass_axis,
                    self._spec_intensity,
                    title="Total Spectrum (all cycles, streamed)",
                )
            self._finish_task_progress()
            self._update_action_states()
            self._status_bar.showMessage(
                self._tr(
                    "Streamed total spectrum ready. "
                    "Use Analyze for the full depth-profile result."
                )
            )
            self._publish_ui_record(
                operation_key="stream_total_spectrum", title="Streamed Total Spectrum",
                status="success", summary="The total spectrum was streamed successfully; no dense cube was loaded.",
                results={"Mass bins": int(self._spec_mass_axis.size),
                         "Total counts": float(self._spec_intensity.sum())},
                provenance={"Source view": "Total Spectrum (all cycles, streamed)"},
                reveal=False,
            )
        except Exception:  # display is best-effort; never break the UI
            pass

    def _on_total_spectrum_summary_ready(self, summary) -> None:
        """Annotate the already-streamed spectrum without a second RAW pass."""
        dataset = self._controller.dataset
        if dataset is None:
            return
        self._properties_panel.log(self._tr("Calibrating and annotating spectrum..."))
        self._controller.run_annotation_summary(
            summary,
            polarity=dataset.metadata.polarity,
        )
        worker = self._controller._annotation_worker
        try:
            annotation_running = worker is not None and worker.isRunning()
        except RuntimeError:
            annotation_running = False
        if annotation_running:
            self._task_progress.setRange(0, 0)
            self._task_progress.show()
            self._cancel_task_button.show()
            self._status_bar.showMessage(self._tr("Calibrating and annotating spectrum..."))

    def _on_dataset_replaced(self, dataset) -> None:
        # Any preprocessing changes the scientific document revision. Derived
        # peaks, candidates, maps, profiles and volumes must not silently survive.
        self._dataset_generation += 1
        self._reset_dataset_analysis_state(preserve_calibration=True)
        self._display_dataset(dataset, preserve_analysis=True)

    def _reset_dataset_analysis_state(self, *, preserve_calibration: bool = False) -> None:
        """Clear state that must never cross a dataset boundary."""
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        # A cross-section stream started against the previous dataset must not
        # deliver its XZ image into the new one.
        self._retire_window_worker("_cross_section_worker")
        self._annotated_peaks = []
        self._set_peak_list(None)
        self._candidates = []
        self._selected_peak_mass = None
        self._spec_mass_axis = None
        self._spec_intensity = None
        self._last_box_selection = None
        self._saturation_suspect_masses = ()
        if not preserve_calibration:
            self._last_calibration_report = None
            self._display_mass_calibration = {"status": "not_applied"}
        self._update_calibration_chip()
        self._analysis_operation_context.clear()
        self._depth_summary_cache = None
        self._ion_volume_cache = None
        self._current_volume_data = None
        self._current_volume_context = None
        self._update_volume_projections()
        if self._peak_table is not None:
            self._peak_table.setRowCount(0)
        if self._candidate_table is not None:
            self._candidate_table.setRowCount(0)
            self._candidate_table.clearSelection()
        if hasattr(self, "_peaks_view"):
            self._peaks_view.clear_peak_list()
        if hasattr(self, "_properties_panel"):
            self._properties_panel.clear_peak_review()
        if self._depth_panel is not None:
            self._depth_panel.clear_spectrum()
        if hasattr(self, "_depth_curve_entries"):
            self._depth_curve_entries = []
            self._rebuild_depth_curve_table()
        if hasattr(self, "_qc_dashboard"):
            self._qc_dashboard.set_qc_report(
                {"annotation": None, "intake": None, "reference": None}
            )
        for button in (self._map_btn, self._depth_btn, self._peak3d_btn):
            if button is not None:
                button.setEnabled(False)
        if hasattr(self, "_volume_buttons"):
            self._update_volume_button_states()

    def _invalidate_peak_analysis(self) -> None:
        """Drop peak-derived state after the mass coordinate system changes."""
        self._invalidate_depth_curves()
        self._retire_window_worker("_ion_volume_worker")
        self._ion_volume_cache = None
        self._annotated_peaks = []
        self._set_peak_list(None)
        self._candidates = []
        self._selected_peak_mass = None
        if hasattr(self, "_peaks_view"):
            self._peaks_view.clear_peak_list()
            self._peaks_view.set_candidate_assignment_available(False)
        if hasattr(self, "_properties_panel"):
            self._properties_panel.clear_peak_review()
        if self._candidate_table is not None:
            self._candidate_table.setRowCount(0)
            self._candidate_table.clearSelection()
        for button in (self._map_btn, self._depth_btn, self._peak3d_btn):
            if button is not None:
                button.setEnabled(False)

    def _display_dataset(
        self,
        dataset,
        load_message: str | None = None,
        *,
        preserve_analysis: bool = False,
    ) -> None:
        self._loading_in_progress = False
        self._analysis_operation_context.clear()
        self._finish_task_progress()
        self._view_stack.setEnabled(True)
        if not preserve_analysis:
            self._dataset_generation += 1
            self._reset_dataset_analysis_state()
        source_path = Path(dataset.metadata.source_path)
        self._active_path = source_path
        self._loading_previous_path = None
        self._update_window_title()
        self._remember_open_file(source_path)
        self._set_status_chip(
            self._data_status, dataset.metadata.polarity.upper(), state="info"
        )
        mode = "DEPTH PROFILE" if dataset.metadata.is_depth_profile else "SPECTRUM"
        state = "warning" if dataset.metadata.is_depth_profile else "info"
        self._set_status_chip(self._mode_status, mode, state=state)
        self._set_status_chip(self._qc_status, "QC PENDING", state="warning")
        self._workflow_panel.mark_dataset_loaded(
            name=source_path.name,
            cycles=int(dataset.metadata.n_cycles),
            mode=mode,
        )
        # A surviving slider belongs to the previous dataset. Reset it without
        # firing cycle callbacks, before indexing or publishing a new spectrum.
        if dataset.spectra_cube is not None and dataset.mass_axis is not None:
            self._setup_cycle_slider(dataset)
        else:
            self._hide_cycle_slider()

        self._properties_panel.display_metadata({
            self._tr("Instrument"): dataset.metadata.instrument,
            self._tr("Polarity"): dataset.metadata.polarity,
            self._tr("Image Size"): f"{dataset.image_shape[0]} x {dataset.image_shape[1]}",
            self._tr("Mass Range"): f"{dataset.metadata.mass_range_amu[0]:.1f} - {dataset.metadata.mass_range_amu[1]:.1f} m/z",
            self._tr("Cycles"): dataset.metadata.n_cycles,
            self._tr("Depth Profile"): self._tr("Yes") if dataset.metadata.is_depth_profile else self._tr("No"),
        })

        if not preserve_analysis:
            dense_loaded = dataset.spectra_cube is not None and dataset.mass_axis is not None
            file_size = source_path.stat().st_size if source_path.exists() else None
            notes = (load_message,) if load_message else ()
            self._publish_operation(
                OperationRecord.create(
                    operation_key="data_import",
                    title="Data Import",
                    status="success" if dense_loaded else "warning",
                    summary=(
                        "Dataset import completed with an in-memory spectra cube."
                        if dense_loaded
                        else "Only dataset metadata was imported; no dense spectrum cube is available."
                    ),
                    dataset=source_path.name,
                    parameters={
                        "Source file": str(source_path),
                        "Load mode": "Dense spectra cube" if dense_loaded else "Metadata only",
                        "Requested format": source_path.suffix.lower() or "unknown",
                    },
                    results={
                        "Instrument": dataset.metadata.instrument,
                        "Polarity": dataset.metadata.polarity,
                        "Image shape": f"{dataset.image_shape[0]} x {dataset.image_shape[1]}",
                        "Cycles": int(dataset.metadata.n_cycles),
                        "Mass range": (
                            f"{dataset.metadata.mass_range_amu[0]:.6f}-"
                            f"{dataset.metadata.mass_range_amu[1]:.6f} m/z"
                        ),
                        "Mass bins": (
                            int(dataset.mass_axis.size)
                            if dataset.mass_axis is not None
                            else "Streamed"
                        ),
                        "Source file size (bytes)": file_size,
                    },
                    notes=notes,
                    provenance={
                        "Parser": "PHI RAW reader" if source_path.suffix.lower() == ".raw" else "Application reader registry",
                        "Source mass axis": ("Vendor RAW header" if source_path.suffix.lower() == ".raw"
                                             else "Original input mass axis"),
                    },
                )
            )

        # Kick off calibration + formula annotation when an in-memory spectrum is
        # available. Metadata-only depth-profile loads receive a streamed total
        # spectrum from LoadWorker and should not start a second RAW scan here.
        raw_source = getattr(dataset.metadata, "source_path", "") or ""
        has_spectrum_data = dataset.spectra_cube is not None and dataset.mass_axis is not None
        if (
            not preserve_analysis
            and has_spectrum_data
            and str(raw_source).lower().endswith(".raw")
        ):
            self._properties_panel.log(self._tr("Calibrating and annotating spectrum..."))
            self._controller.run_annotation(raw_source, polarity=dataset.metadata.polarity)

        if dataset.spectra_cube is None or dataset.mass_axis is None:
            self._clear_viewer_layers_safely()
            self._spectrum_panel.clear_spectrum()
            self._hide_cycle_slider()
            hint = (
                (
                    "Depth profile metadata loaded; full in-memory cube was skipped. "
                    "Use Analyze for the streaming depth-profile pipeline."
                )
                if dataset.metadata.is_depth_profile
                else (
                    "Spectrum metadata loaded; the dense in-memory cube was skipped. "
                    "A total spectrum will be streamed instead."
                )
            )
            self._properties_panel.log(self._tr(hint))
            if load_message and not _is_depth_profile_memory_limit_message(load_message):
                self._properties_panel.log(load_message)
            self._status_bar.showMessage(self._tr(hint))
            self._update_action_states()
            return

        cycle = self._current_cycle()

        # Total spectrum first. This is a matplotlib (CPU) view with no GPU
        # dependency, so the core 2D analysis view always renders even if the
        # OpenGL ion-image viewer cannot initialise on this system.
        if dataset.mass_axis is not None and dataset.spectra_cube is not None:
            total_spec = dataset.spectra_cube[cycle].sum(axis=(0, 1))
            self._spec_mass_axis = np.asarray(dataset.mass_axis, dtype=float)
            self._spec_intensity = np.asarray(total_spec, dtype=float)
            self._spec_polarity = dataset.metadata.polarity or "Positive"
            self._spectrum_panel.plot_spectrum(
                dataset.mass_axis,
                total_spec,
                title="Total Spectrum",
            )

        # TIC ion-image viewer. napari/OpenGL can be unavailable on some user
        # systems (no GPU, remote desktop, old drivers); a viewer failure must
        # never abort the load or blank the spectrum view, so it is isolated and
        # degrades gracefully.
        try:
            tic = dataset.get_tic_image(cycle=cycle)
            canvas = self._ensure_napari_canvas()
            self._clear_viewer_layers_safely()
            canvas.add_image(
                tic,
                name=f"TIC (cycle {cycle})",
                colormap="viridis",
                **self._image_layer_calibration(),
            )
        except Exception as exc:  # GPU/OpenGL viewer issues must not abort the load
            import logging

            logging.getLogger(__name__).warning("Ion image viewer unavailable: %s", exc)
            self._properties_panel.log(
                self._tr(
                    "Image viewer unavailable on this system; "
                    "showing spectrum and metadata only."
                )
            )

        self._status_bar.showMessage(self._tr("Ready"))
        self._update_action_states()

    def _current_cycle(self) -> int:
        if self._cycle_slider is not None:
            return self._cycle_slider.value()
        return 0

    def _setup_cycle_slider(self, dataset) -> None:
        if dataset.n_cycles <= 1:
            self._hide_cycle_slider()
            return

        if self._cycle_slider is None:
            slider_container = QWidget()
            slider_container.setObjectName("CycleSelector")
            self._cycle_container = slider_container
            layout = QHBoxLayout(slider_container)
            layout.setContentsMargins(4, 0, 4, 0)
            self._cycle_slider = QSlider(Qt.Horizontal)
            self._cycle_slider.setRange(0, dataset.n_cycles - 1)
            self._cycle_slider.valueChanged.connect(self._on_cycle_changed)
            self._cycle_label = QLabel("0")
            cycle_title = QLabel()
            self._bind_text(cycle_title, "Cycle:")
            layout.addWidget(cycle_title)
            layout.addWidget(self._cycle_slider, stretch=1)
            layout.addWidget(self._cycle_label)
            self._status_bar.addPermanentWidget(slider_container)
        else:
            previous = self._cycle_slider.blockSignals(True)
            try:
                self._cycle_slider.setRange(0, dataset.n_cycles - 1)
                self._cycle_slider.setValue(0)
            finally:
                self._cycle_slider.blockSignals(previous)
        if self._cycle_label is not None:
            self._cycle_label.setText("0")

        if self._cycle_container is not None:
            self._cycle_container.show()

    def _hide_cycle_slider(self) -> None:
        if self._cycle_slider is not None:
            previous = self._cycle_slider.blockSignals(True)
            try:
                self._cycle_slider.setRange(0, 0)
                self._cycle_slider.setValue(0)
            finally:
                self._cycle_slider.blockSignals(previous)
        if self._cycle_label is not None:
            self._cycle_label.setText("0")
        if self._cycle_container is not None:
            self._cycle_container.hide()

    def _on_cycle_changed(self, value: int) -> None:
        dataset = self._controller.dataset
        if dataset is None or dataset.spectra_cube is None:
            return
        if self._cycle_label:
            self._cycle_label.setText(f"{value}")
        tic = dataset.get_tic_image(cycle=value)

        # Update only the TIC layer, preserve analysis overlays. The CPU spectrum
        # update below must still happen when OpenGL is unavailable.
        try:
            canvas = self._ensure_napari_canvas()
            viewer = canvas.viewer
            tic_layer = None
            for layer in viewer.layers:
                if layer.name.startswith("TIC"):
                    tic_layer = layer
                    break
            if tic_layer is not None:
                tic_layer.data = tic
                tic_layer.name = f"TIC (cycle {value})"
            else:
                canvas.add_image(
                    tic,
                    name=f"TIC (cycle {value})",
                    colormap="viridis",
                    **self._image_layer_calibration(),
                )
        except Exception as exc:
            self._log_viewer_unavailable(exc)

        # Update spectrum for the selected cycle
        if dataset.mass_axis is not None and dataset.spectra_cube is not None:
            total_spec = dataset.spectra_cube[value].sum(axis=(0, 1))
            self._spec_mass_axis = np.asarray(dataset.mass_axis, dtype=float)
            self._spec_intensity = np.asarray(total_spec, dtype=float)
            self._spectrum_panel.plot_spectrum(
                dataset.mass_axis,
                total_spec,
                title="Total Spectrum",
            )
