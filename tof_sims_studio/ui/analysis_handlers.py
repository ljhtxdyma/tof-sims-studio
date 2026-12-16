"""Preprocessing and peak-search handlers (moved out of MainWindow).

UI orchestration for TIC normalization, mass filtering, ROI cropping
and peak search. Numerical work stays in ``ApplicationController`` and
the core preprocessing/analysis modules.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
)

from tof_sims_studio.core.operation_record import OperationIssue, OperationRecord
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.ui.roi_crop_dialog import prompt_roi_crop_options


class AnalysisHandlersMixin:
    """Mixin for ``MainWindow``; relies on its widget and controller state."""

    def _on_normalize_tic(self) -> None:
        if not self._require_dataset():
            return
        before = self._controller.dataset
        if before is None or before.spectra_cube is None:
            return
        started = time.monotonic()
        cube = np.asarray(before.spectra_cube)
        input_total = float(np.sum(cube, dtype=np.float64))
        pixel_tic = np.sum(cube, axis=-1, dtype=np.float64)
        nonzero_pixels = int(np.count_nonzero(pixel_tic))
        calibration_source = (
            str(self._last_calibration_report.get("title"))
            if self._last_calibration_report
            else "Vendor RAW header"
        )
        self._controller.apply_normalize_tic()
        after = self._controller.dataset
        output_total = (
            float(np.sum(after.spectra_cube, dtype=np.float64))
            if after is not None and after.spectra_cube is not None
            else 0.0
        )
        record = OperationRecord.create(
            operation_key="normalize_tic",
            title="TIC Normalization",
            status="success",
            summary="Each non-zero pixel spectrum was divided by its total ion count.",
            dataset=self._active_dataset_label(),
            parameters={
                "Scope": "Every cycle and pixel",
                "Zero-TIC policy": "Leave zero spectra unchanged",
            },
            results={
                "Non-zero pixel spectra": nonzero_pixels,
                "Input total intensity": input_total,
                "Output total intensity": output_total,
                "Output data type": (
                    str(after.spectra_cube.dtype)
                    if after is not None and after.spectra_cube is not None
                    else "-"
                ),
                "Peak assignments invalidated": "Yes",
            },
            notes=(
                "This preprocessing step created a new dataset state and cleared derived peak results.",
            ),
            provenance={
                "Algorithm": "Per-pixel total ion count normalization",
                "Input mass calibration": calibration_source,
            },
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
        self._publish_operation(record)
        self._properties_panel.log(self._tr("Applied TIC normalization"))

    def _on_mass_filter_dialog(self) -> None:
        dataset = self._controller.dataset
        if not self._require_dataset() or dataset is None:
            return
        # Metadata retains the immutable vendor-header range.  After lock-mass
        # calibration (or an earlier filter), the effective data range is the
        # active mass axis and must drive the dialog and its audit record.
        effective_axis = (
            np.asarray(dataset.mass_axis, dtype=float)
            if dataset.mass_axis is not None
            else np.asarray((), dtype=float)
        )
        finite_axis = effective_axis[
            np.isfinite(effective_axis) & (effective_axis >= 0.0)
        ]
        if finite_axis.size >= 2:
            low, high = float(np.min(finite_axis)), float(np.max(finite_axis))
        else:
            low, high = dataset.metadata.mass_range_amu
        dialog = QDialog(self)
        dialog.setWindowTitle(self._tr("Mass Filter"))
        layout = QFormLayout(dialog)
        low_spin = QDoubleSpinBox()
        low_spin.setRange(low, high)
        low_spin.setDecimals(2)
        low_spin.setSingleStep(0.5)
        low_spin.setValue(low)
        high_spin = QDoubleSpinBox()
        high_spin.setRange(low, high)
        high_spin.setDecimals(2)
        high_spin.setSingleStep(0.5)
        high_spin.setValue(high)
        low_spin.valueChanged.connect(high_spin.setMinimum)
        high_spin.valueChanged.connect(low_spin.setMaximum)
        layout.addRow(self._tr("Low m/z:"), low_spin)
        layout.addRow(self._tr("High m/z:"), high_spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            selected_low = float(low_spin.value())
            selected_high = float(high_spin.value())
            input_bins = int(dataset.mass_axis.size) if dataset.mass_axis is not None else 0
            calibration_source = (
                str(self._last_calibration_report.get("title"))
                if self._last_calibration_report
                else "Vendor RAW header"
            )
            started = time.monotonic()
            self._controller.apply_mass_filter(selected_low, selected_high)
            output = self._controller.dataset
            output_bins = (
                int(output.mass_axis.size)
                if output is not None and output.mass_axis is not None
                else 0
            )
            retained_fraction = output_bins / input_bins if input_bins else 0.0
            record = OperationRecord.create(
                operation_key="mass_filter",
                title="Mass Filter",
                status="success",
                summary="Only mass bins inside the selected inclusive range were retained.",
                dataset=self._active_dataset_label(),
                parameters={
                    "Low m/z": selected_low,
                    "High m/z": selected_high,
                    "Boundary rule": "Inclusive",
                },
                results={
                    "Input mass bins": input_bins,
                    "Retained mass bins": output_bins,
                    "Retained fraction": retained_fraction,
                    "Peak assignments invalidated": "Yes",
                },
                notes=(
                    "This preprocessing step created a new dataset state and cleared derived peak results.",
                ),
                provenance={
                    "Algorithm": "Inclusive mass-axis mask",
                    "Input mass calibration": calibration_source,
                },
                duration_ms=(time.monotonic() - started) * 1000.0,
            )
            self._publish_operation(record)
            self._properties_panel.log(
                f"{self._tr('Mass filter')}: "
                f"{selected_low} - {selected_high} m/z"
            )

    def _on_roi_crop_dialog(self) -> None:
        dataset = self._controller.dataset
        if not self._require_dataset() or dataset is None:
            return
        options = self._prompt_roi_crop_options(dataset)
        if options is None:
            return
        try:
            mask = self._crop_mask_from_options(dataset, options)
        except Exception as exc:
            self._publish_failure(
                operation_key="roi_crop",
                title="ROI Crop / RAW Cropper",
                message=str(exc),
                parameters={str(key): value for key, value in options.items()},
            )
            return
        retained_pixels = int(np.count_nonzero(mask))
        total_pixels = int(mask.size)
        if retained_pixels <= 0:
            self._publish_ui_record(
                operation_key="roi_crop",
                title="ROI Crop / RAW Cropper",
                status="warning",
                summary="ROI crop was not applied because the selected region is empty.",
                parameters={str(key): value for key, value in options.items()},
                results={"Retained pixels": 0, "Total pixels": total_pixels},
                issues=(
                    OperationIssue.create(
                        severity="warning",
                        code="empty_roi",
                        message="ROI crop produced an empty selection.",
                    ),
                ),
            )
            self._status_bar.showMessage(self._tr("ROI crop produced an empty selection."))
            return

        before = self._controller.dataset
        input_total = (
            float(np.sum(before.spectra_cube, dtype=np.float64))
            if before is not None and before.spectra_cube is not None
            else 0.0
        )
        raw_source = self._current_raw_path()
        raw_output = options.get("output_path")
        raw_export_status = "Not requested"
        raw_export_size: int | str = "-"
        issues: list[OperationIssue] = []
        started = time.monotonic()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._controller.apply_crop(mask)
            if raw_output:
                if raw_source is None:
                    raw_export_status = "Skipped"
                    issues.append(
                        OperationIssue.create(
                            severity="warning",
                            code="raw_source_missing",
                            message="No RAW source path is available for cropped RAW export.",
                        )
                    )
                else:
                    try:
                        from tof_sims_studio.core.preprocessing.raw_writer import (
                            write_cropped_raw,
                        )

                        write_cropped_raw(raw_source, raw_output, mask=mask)
                        raw_export_status = "Written"
                        raw_export_size = Path(str(raw_output)).stat().st_size
                    except Exception as exc:
                        raw_export_status = "Failed"
                        issues.append(
                            OperationIssue.create(
                                severity="warning",
                                code="cropped_raw_export_failed",
                                message=str(exc),
                                details={
                                    "Input RAW": str(raw_source),
                                    "Output RAW": str(raw_output),
                                },
                            )
                        )
        except Exception as exc:
            self._publish_failure(
                operation_key="roi_crop",
                title="ROI Crop / RAW Cropper",
                message=str(exc),
                parameters={str(key): value for key, value in options.items()},
            )
            return
        finally:
            QApplication.restoreOverrideCursor()

        after = self._controller.dataset
        output_total = (
            float(np.sum(after.spectra_cube, dtype=np.float64))
            if after is not None and after.spectra_cube is not None
            else 0.0
        )
        retained_fraction = retained_pixels / total_pixels if total_pixels else 0.0
        parameters = self._crop_parameters_for_record(options)
        record = OperationRecord.create(
            operation_key="roi_crop",
            title="ROI Crop / RAW Cropper",
            status="warning" if issues else "success",
            summary="Applied a spatial ROI crop to the current dataset state.",
            dataset=self._active_dataset_label(),
            parameters=parameters,
            results={
                "Image shape": self._volume_shape_text(mask.shape),
                "Retained pixels": retained_pixels,
                "Total pixels": total_pixels,
                "Retained fraction": retained_fraction,
                "Input total intensity": input_total,
                "Output total intensity": output_total,
                "RAW export": raw_export_status,
                "RAW output": str(raw_output or ""),
                "RAW output size (bytes)": raw_export_size,
                "Peak assignments invalidated": "Yes",
            },
            evidence_columns=("ROI", "X start", "X end", "Y start", "Y end", "Pixels"),
            evidence_rows=(
                (
                    str(parameters.get("Mode", "ROI")),
                    parameters.get("X start (px)", ""),
                    parameters.get("X end (px)", ""),
                    parameters.get("Y start (px)", ""),
                    parameters.get("Y end (px)", ""),
                    retained_pixels,
                ),
            ),
            notes=(
                "This preprocessing step created a new dataset state and cleared derived peak results.",
                "Cropped RAW export is explicit and preserves RAW structure by zeroing events outside the ROI.",
            ),
            provenance={
                "Mask source": "GUI ROI Crop / RAW Cropper",
                "In-memory algorithm": "Boolean spatial mask",
                "RAW writer status": "candidate module; explicit user-triggered export only",
            },
            issues=tuple(issues),
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
        self._publish_operation(record)
        self._properties_panel.log(self._tr("ROI crop applied"))
        self._status_bar.showMessage(self._tr("ROI crop applied"))

    def _prompt_roi_crop_options(self, dataset) -> dict[str, object] | None:
        return prompt_roi_crop_options(
            self,
            dataset.image_shape,
            self._current_raw_path(),
            self._language,
        )

    @staticmethod
    def _crop_mask_from_options(dataset, options: dict[str, object]) -> np.ndarray:
        from tof_sims_studio.core.preprocessing.crop import crop_mask_from_options

        return crop_mask_from_options(dataset, options)

    @staticmethod
    def _crop_parameters_for_record(options: dict[str, object]) -> dict[str, object]:
        from tof_sims_studio.core.preprocessing.crop import crop_parameters_for_record

        return crop_parameters_for_record(options)

    def _on_peak_search(self) -> None:
        if not self._require_dataset():
            return
        cycle = self._current_cycle()
        min_height_fraction = 0.005
        started = time.monotonic()
        peaks = (
            self._controller.run_peak_search()
            if cycle == 0
            else self._controller.run_peak_search(
                cycle=cycle,
                min_height_fraction=min_height_fraction,
            )
        )
        if peaks:
            from types import SimpleNamespace

            detected = []
            for peak in peaks:
                mass = float(peak.get("centroid_mass", peak.get("mass", 0.0)))
                fwhm = max(0.0, float(peak.get("fwhm", 0.0)))
                detected.append(
                    SimpleNamespace(
                        mass=mass,
                        apex_mass=float(peak.get("apex_mass", peak.get("mass", mass))),
                        intensity=float(peak.get("intensity", 0.0)),
                        area=float(peak.get("area", peak.get("intensity", 0.0))),
                        fwhm_da=fwhm,
                        resolution=(mass / fwhm if fwhm > 0.0 else 0.0),
                        snr=float(peak.get("snr", 0.0)),
                    )
                )
            base = self._peak_list if self._peak_list is not None else PeakList()
            self._set_peak_list(base.merge_detected(detected))
            self._refresh_peak_list()
            self._show_main_view("spectrum")
            self._properties_panel.log(f"{self._tr('Found')} {len(peaks)} {self._tr('peaks')}")
        else:
            self._properties_panel.log(self._tr("No peaks found"))
        displayed_peaks = peaks[:500]
        evidence_rows = [
            (
                index,
                f"{float(peak.get('centroid_mass', peak.get('mass', 0.0))):.6f}",
                f"{float(peak.get('intensity', 0.0)):.6g}",
                f"{float(peak.get('area', 0.0)):.6g}",
                f"{float(peak.get('snr', 0.0)):.3f}",
                f"{float(peak.get('fwhm', 0.0)):.6f}",
            )
            for index, peak in enumerate(displayed_peaks, start=1)
        ]
        masses = [
            float(peak.get("centroid_mass", peak.get("mass", 0.0))) for peak in peaks
        ]
        notes = []
        if len(peaks) > len(displayed_peaks):
            notes.append(
                "The evidence preview is limited to the first 500 peaks; the Peaks workspace contains the complete result."
            )
        record = OperationRecord.create(
            operation_key="peak_search",
            title="Peak Search",
            status="success" if peaks else "info",
            summary=(
                "Peak detection completed and the authoritative peak list was updated."
                if peaks
                else "Peak detection completed; no peaks met the effective threshold."
            ),
            dataset=self._active_dataset_label(),
            parameters={
                "Cycle": cycle,
                "Minimum height fraction": min_height_fraction,
                "Minimum peak spacing (bins)": 10,
                "Threshold basis": "Fraction of total-spectrum maximum",
            },
            results={
                "Detected peak count": len(peaks),
                "Detected mass range": (
                    f"{min(masses):.6f}-{max(masses):.6f} m/z" if masses else "-"
                ),
                "Peak list state": "Updated",
            },
            evidence_columns=(
                "Peak #",
                "Centroid m/z",
                "Intensity",
                "Area",
                "SNR",
                "FWHM (Da)",
            ),
            evidence_rows=evidence_rows,
            notes=notes,
            provenance={
                "Algorithm": "SciPy prominence peak detection with centroid refinement",
                "Input mass calibration": (
                    str(self._last_calibration_report.get("title"))
                    if self._last_calibration_report
                    else "Vendor RAW header"
                ),
            },
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
        self._publish_operation(record)
        if self._peak_list is not None:
            selected_peak_id = (
                int(self._peak_list.peaks[0].peak_id)
                if self._peak_list.peaks
                else None
            )
            self._properties_panel.show_peak_review(
                self._peak_list,
                selected_peak_id=selected_peak_id,
            )
            self._reveal_results_inspector()
        self._update_action_states()
