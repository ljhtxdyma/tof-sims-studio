"""Auditable, spectrum-linked mass calibration workspace."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.core.annotation.calibration import apply_sqrt_mass_model
from tof_sims_studio.core.annotation.calibration_list import (
    load_calibration_list,
    save_calibration_list,
    snap_observed_mass,
)
from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.ui.i18n import normalize_language, translate
from tof_sims_studio.ui.spectrum_panel import SpectrumPanel


class MassCalibrationDialog(QDialog):
    """Fit and review a calibration without hiding its reference evidence."""

    _HEADERS = (
        "Use",
        "Observed m/z",
        "Formula",
        "Exact m/z",
        "Calibrated m/z",
        "Residual (mDa)",
        "Residual (ppm)",
    )

    def __init__(
        self,
        *,
        mass_axis=None,
        intensity=None,
        annotated_peaks=(),
        language: str = "en",
        dataset_label: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._language = normalize_language(language)
        self._fit = None
        self._fit_row_indices: tuple[int, ...] = ()
        self._updating_table = False
        self._list_source = ""
        self._dataset_label = str(dataset_label)
        self.setWindowTitle(self._tr("Mass Calibration"))
        self.setMinimumSize(900, 600)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        intro = QLabel(
            self._tr(
                "Review every reference peak before applying the calibration. "
                "Selecting a row opens that peak in the linked spectrum."
            )
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        splitter = QSplitter(Qt.Horizontal)
        self.spectrum_panel = SpectrumPanel(
            peak_selection_enabled=False,
            x_minimum=0.0,
            title_source="Calibration reference spectrum",
            x_label_source="m/z",
            y_label_source="Intensity (counts)",
            empty_message_source="Load a spectrum before mass calibration.",
        )
        self.spectrum_panel.set_language(self._language)
        self.spectrum_panel.set_log_scale(False)
        axis = np.asarray(mass_axis if mass_axis is not None else (), dtype=float)
        counts = np.asarray(intensity if intensity is not None else (), dtype=float)
        self._mass_axis = axis
        self._intensity = counts
        if axis.size and axis.shape == counts.shape:
            self.spectrum_panel.plot_spectrum(
                axis,
                counts,
                title="Calibration reference spectrum",
            )
        splitter.addWidget(self.spectrum_panel)

        reference_panel = QWidget()
        reference_layout = QVBoxLayout(reference_panel)
        reference_layout.setContentsMargins(0, 0, 0, 0)
        reference_layout.setSpacing(6)
        reference_title = QLabel(self._tr("Reference peaks used for fit"))
        reference_title.setObjectName("SectionTitle")
        reference_layout.addWidget(reference_title)
        self.reference_table = QTableWidget(0, len(self._HEADERS))
        self.reference_table.setObjectName("CalibrationReferenceTable")
        self.reference_table.setHorizontalHeaderLabels(
            [self._tr(header) for header in self._HEADERS]
        )
        self.reference_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.reference_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.reference_table.setAlternatingRowColors(True)
        self.reference_table.setShowGrid(False)
        self.reference_table.verticalHeader().hide()
        header = self.reference_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        # Formula used to be the Stretch column; with real data the
        # ResizeToContents columns consumed the whole width and Formula
        # collapsed below its own header text. Give every column its content
        # width and guarantee Formula at least fits its header.
        header.setMinimumSectionSize(40)
        self.reference_table.setColumnWidth(2, max(90, header.minimumSectionSize()))
        reference_layout.addWidget(self.reference_table, 1)

        row_buttons = QHBoxLayout()
        self.add_button = QPushButton(self._tr("Add Row"))
        self.remove_button = QPushButton(self._tr("Remove Row"))
        self.load_list_button = QPushButton(self._tr("Load List..."))
        self.load_list_button.setToolTip(
            self._tr(
                "Reuse a saved calibration list; observed masses are re-locked "
                "onto this spectrum's nearest local maxima."
            )
        )
        self.save_list_button = QPushButton(self._tr("Save List..."))
        self.save_list_button.setToolTip(
            self._tr(
                "Save the checked reference peaks as a portable calibration list (JSON)."
            )
        )
        self.fit_button = QPushButton(self._tr("Fit"))
        self.fit_button.setProperty("variant", "primary")
        self.add_button.clicked.connect(self.add_row)
        self.remove_button.clicked.connect(self.remove_selected_row)
        self.load_list_button.clicked.connect(self._on_load_list)
        self.save_list_button.clicked.connect(self._on_save_list)
        self.fit_button.clicked.connect(self.fit_calibration)
        row_buttons.addWidget(self.add_button)
        row_buttons.addWidget(self.remove_button)
        row_buttons.addWidget(self.load_list_button)
        row_buttons.addWidget(self.save_list_button)
        row_buttons.addStretch(1)
        row_buttons.addWidget(self.fit_button)
        reference_layout.addLayout(row_buttons)
        splitter.addWidget(reference_panel)
        splitter.setSizes([520, 620])
        root.addWidget(splitter, 1)

        result_group = QGroupBox(self._tr("Calibration result"))
        result_layout = QVBoxLayout(result_group)
        result_header = QHBoxLayout()
        self.quality_label = QLabel(self._tr("Not fitted"))
        self.quality_label.setProperty("role", "statusChip")
        self.quality_label.setProperty("state", "neutral")
        self.model_label = QLabel(
            self._tr(
                "Model: sqrt(m_exact) = slope × sqrt(m_observed) + intercept"
            )
        )
        result_header.addWidget(self.quality_label)
        result_header.addWidget(self.model_label, 1)
        result_layout.addLayout(result_header)
        self.result_label = QLabel(
            self._tr(
                "Fit the selected references to see coefficients and residuals."
            )
        )
        self.result_label.setObjectName("CalibrationFitSummary")
        self.result_label.setWordWrap(True)
        result_layout.addWidget(self.result_label)
        impact = QLabel(
            self._tr(
                "Applying creates a new mass-axis revision and invalidates existing "
                "peak assignments; the complete fit remains in Results & Activity."
            )
        )
        impact.setWordWrap(True)
        impact.setObjectName("CalibrationImpactNote")
        result_layout.addWidget(impact)
        root.addWidget(result_group)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Apply | QDialogButtonBox.Close
        )
        self.apply_button = self.button_box.button(QDialogButtonBox.Apply)
        self.apply_button.setEnabled(False)
        self.apply_button.setProperty("variant", "primary")
        self.apply_button.clicked.connect(self._accept_fit)
        self.button_box.accepted.connect(self._accept_fit)
        self.button_box.rejected.connect(self.reject)
        root.addWidget(self.button_box)

        prefilled = [peak for peak in annotated_peaks if peak.get("formula")]
        for peak in prefilled[:12]:
            self.add_row(
                observed=f"{float(peak.get('mass', 0.0)):.6f}",
                formula=str(peak.get("formula")),
            )
        if not prefilled:
            self.add_row()
            self.add_row()
        self.reference_table.itemChanged.connect(self._on_reference_changed)
        self.reference_table.currentCellChanged.connect(self._focus_reference)
        if self.reference_table.rowCount():
            self.reference_table.selectRow(0)
            self._focus_reference(0, 0, -1, -1)
        self.resize(1180, 720)

    @property
    def fit(self):
        return self._fit

    @property
    def fit_row_indices(self) -> tuple[int, ...]:
        return self._fit_row_indices

    @property
    def list_source(self) -> str:
        """Path of the calibration list this table was loaded from, if any."""
        return self._list_source

    def save_list_to(self, path: str | Path) -> tuple[int, Path]:
        """Save the checked reference pairs (and fit provenance) to JSON."""
        pairs = self.reference_pairs()
        saved = save_calibration_list(
            path,
            pairs,
            sqrt_slope=None if self._fit is None else float(self._fit.sqrt_slope),
            sqrt_intercept=(
                None if self._fit is None else float(self._fit.sqrt_intercept)
            ),
            source=self._dataset_label,
        )
        return len(pairs), saved

    def load_list_from(self, path: str | Path) -> int:
        """Load a saved list; observed masses re-lock onto local maxima.

        The saved fit coefficients are provenance only — the analyst re-fits
        against this sample, so a stale slope never silently applies.
        """
        calibration_list = load_calibration_list(path)
        self.reference_table.setRowCount(0)
        for entry in calibration_list.entries:
            observed = snap_observed_mass(
                self._mass_axis,
                self._intensity,
                entry.observed_mass,
            )
            self.add_row(
                checked=True,
                observed=f"{observed:.6f}",
                formula=entry.formula,
            )
        self._list_source = str(path)
        self._invalidate_fit()
        self.result_label.setText(
            self._tr(
                "Loaded {n} references from {name}; fit again before applying."
            ).format(n=len(calibration_list.entries), name=Path(path).name)
        )
        if self.reference_table.rowCount():
            self.reference_table.selectRow(0)
        return len(calibration_list.entries)

    def _on_save_list(self) -> None:
        path, _selected = QFileDialog.getSaveFileName(
            self,
            self._tr("Save Calibration List"),
            "calibration_list.json",
            self._tr("Calibration lists (*.json)"),
        )
        if not path:
            return
        try:
            count, saved = self.save_list_to(path)
        except (TypeError, ValueError, OSError) as exc:
            self._invalidate_fit()
            self._set_quality("error", self._tr("Save failed"))
            self.result_label.setText(
                self._tr("Save failed: {msg}").format(msg=str(exc))
            )
            return
        self.result_label.setText(
            self._tr("Saved {n} references to {name}.").format(
                n=count, name=Path(saved).name
            )
        )

    def _on_load_list(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            self._tr("Load Calibration List"),
            "",
            self._tr("Calibration lists (*.json)"),
        )
        if not path:
            return
        try:
            self.load_list_from(path)
        except (TypeError, ValueError, KeyError, OSError) as exc:
            self._set_quality("error", self._tr("Load failed"))
            self.result_label.setText(
                self._tr("Load failed: {msg}").format(msg=str(exc))
            )

    def reference_pairs(self) -> list[tuple[float, str]]:
        """Return the checked, valid input pairs currently visible in the table."""
        return [pair for _, pair in self._collect_pairs()]

    def add_row(self, checked=True, observed: str = "", formula: str = "") -> None:
        row = self.reference_table.rowCount()
        self.reference_table.insertRow(row)
        use_item = QTableWidgetItem("")
        use_item.setFlags(
            Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
        )
        use_item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.reference_table.setItem(row, 0, use_item)
        self.reference_table.setItem(row, 1, QTableWidgetItem(str(observed)))
        self.reference_table.setItem(row, 2, QTableWidgetItem(str(formula)))
        for column in range(3, len(self._HEADERS)):
            item = QTableWidgetItem("")
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.reference_table.setItem(row, column, item)

    def remove_selected_row(self) -> None:
        selected = self.reference_table.selectionModel().selectedRows()
        if selected:
            self.reference_table.removeRow(selected[0].row())
        elif self.reference_table.rowCount():
            self.reference_table.removeRow(self.reference_table.rowCount() - 1)
        self._invalidate_fit()

    def _collect_pairs(self) -> list[tuple[int, tuple[float, str]]]:
        pairs: list[tuple[int, tuple[float, str]]] = []
        for row in range(self.reference_table.rowCount()):
            use_item = self.reference_table.item(row, 0)
            if use_item is None or use_item.checkState() != Qt.Checked:
                continue
            observed_item = self.reference_table.item(row, 1)
            formula_item = self.reference_table.item(row, 2)
            observed_text = observed_item.text().strip() if observed_item else ""
            formula = formula_item.text().strip() if formula_item else ""
            if not observed_text and not formula:
                continue
            if not observed_text or not formula:
                raise ValueError(
                    self._tr(
                        "Row {row}: enter both observed m/z and formula, or leave both blank."
                    ).format(row=row + 1)
                )
            try:
                observed = float(observed_text)
            except ValueError as exc:
                raise ValueError(
                    self._tr("Row {row}: observed m/z is not a number.").format(
                        row=row + 1
                    )
                ) from exc
            if not np.isfinite(observed) or observed <= 0.0:
                raise ValueError(
                    self._tr("Row {row}: observed m/z must be positive.").format(
                        row=row + 1
                    )
                )
            pairs.append((row, (observed, formula)))
        return pairs

    def fit_calibration(self) -> None:
        from tof_sims_studio.core.annotation.calibration import (
            calibration_fit_from_pairs,
        )

        try:
            indexed_pairs = self._collect_pairs()
            fit = calibration_fit_from_pairs(pair for _, pair in indexed_pairs)
        except (TypeError, ValueError) as exc:
            self._invalidate_fit()
            self._set_quality("error", self._tr("Fit failed"))
            self.result_label.setText(
                self._tr("Fit failed: {msg}").format(msg=str(exc))
            )
            return

        self._fit = fit
        self._fit_row_indices = tuple(row for row, _ in indexed_pairs)
        self._populate_reference_results(indexed_pairs, fit)
        rms = float(fit.rms_residual_ppm)
        max_abs = self._max_abs_residual_ppm(indexed_pairs, fit)
        mass_range = self._reference_mass_range(indexed_pairs)
        if rms <= 20.0:
            state, label = "success", self._tr("Fit ready")
        elif rms <= 100.0:
            state, label = "warning", self._tr("Review fit")
        else:
            state, label = "warning", self._tr("High residual")
        self._set_quality(state, label)
        self.result_label.setText(
            self._tr(
                "{n} references · RMS {rms:.2f} ppm · max |residual| "
                "{maximum:.2f} ppm · Correl. {correlation:.10f} · "
                "range {low:.4f}–{high:.4f} m/z · "
                "slope {slope:.9g} · intercept {intercept:.9g}"
            ).format(
                n=fit.n_points,
                rms=rms,
                maximum=max_abs,
                correlation=float(getattr(fit, "correlation", 0.0)),
                low=mass_range[0],
                high=mass_range[1],
                slope=fit.sqrt_slope,
                intercept=fit.sqrt_intercept,
            )
        )
        self.apply_button.setEnabled(True)

    def _populate_reference_results(self, indexed_pairs, fit) -> None:
        self._updating_table = True
        try:
            for row in range(self.reference_table.rowCount()):
                for column in range(3, len(self._HEADERS)):
                    self.reference_table.item(row, column).setText("")
            references = tuple(getattr(fit, "references", ()) or ())
            for index, (row, (observed, formula)) in enumerate(indexed_pairs):
                if index < len(references):
                    reference = references[index]
                    exact = float(reference.exact_mass)
                    calibrated = float(reference.calibrated_mass)
                    residual_da = float(reference.residual_da)
                    residual_ppm = float(reference.residual_ppm)
                else:
                    exact = float(formula_mass(formula))
                    calibrated = self._predict_mass(fit, observed)
                    residual_da = exact - calibrated
                    residual_ppm = residual_da / exact * 1.0e6 if exact else 0.0
                values = (
                    f"{exact:.6f}",
                    f"{calibrated:.6f}",
                    f"{residual_da * 1.0e3:+.3f}",
                    f"{residual_ppm:+.2f}",
                )
                for column, value in enumerate(values, start=3):
                    self.reference_table.item(row, column).setText(value)
        finally:
            self._updating_table = False

    def _max_abs_residual_ppm(self, indexed_pairs, fit) -> float:
        references = tuple(getattr(fit, "references", ()) or ())
        if references:
            return max(abs(float(reference.residual_ppm)) for reference in references)
        values = []
        for _row, (observed, formula) in indexed_pairs:
            exact = float(formula_mass(formula))
            calibrated = self._predict_mass(fit, observed)
            values.append(abs((exact - calibrated) / exact * 1.0e6))
        return max(values, default=0.0)

    @staticmethod
    def _predict_mass(fit, observed: float) -> float:
        """Evaluate the documented model without mutating an instrument adapter."""
        return float(
            apply_sqrt_mass_model(
                float(fit.sqrt_slope), float(fit.sqrt_intercept), observed
            )
        )

    @staticmethod
    def _reference_mass_range(indexed_pairs) -> tuple[float, float]:
        exact = [float(formula_mass(formula)) for _row, (_observed, formula) in indexed_pairs]
        return min(exact), max(exact)

    def _on_reference_changed(self, _item) -> None:
        if not self._updating_table:
            self._invalidate_fit()

    def _invalidate_fit(self) -> None:
        self._fit = None
        self._fit_row_indices = ()
        self.apply_button.setEnabled(False)
        self._set_quality("neutral", self._tr("Not fitted"))
        self.result_label.setText(
            self._tr("References changed; fit again before applying.")
        )
        self._updating_table = True
        try:
            for row in range(self.reference_table.rowCount()):
                for column in range(3, len(self._HEADERS)):
                    item = self.reference_table.item(row, column)
                    if item is not None:
                        item.setText("")
        finally:
            self._updating_table = False

    def _focus_reference(self, row: int, _column: int, _old_row: int, _old_column: int) -> None:
        if row < 0:
            return
        item = self.reference_table.item(row, 1)
        try:
            mass = float(item.text()) if item is not None else float("nan")
        except ValueError:
            return
        if not np.isfinite(mass) or mass < 0.0:
            return
        half_width = max(0.6, mass * 0.008)
        self.spectrum_panel.set_view_limits(
            xlim=(max(0.0, mass - half_width), mass + half_width)
        )
        self.spectrum_panel.fit_visible_y()
        self.spectrum_panel.highlight_mass(mass)

    def _set_quality(self, state: str, text: str) -> None:
        style_state = {
            "success": "active",
            "warning": "warning",
            "error": "danger",
            "neutral": "neutral",
        }[state]
        self.quality_label.setText(text)
        self.quality_label.setProperty("state", style_state)
        self.quality_label.style().unpolish(self.quality_label)
        self.quality_label.style().polish(self.quality_label)

    def _accept_fit(self) -> None:
        if self._fit is not None:
            self.accept()

    def _tr(self, text: str) -> str:
        return translate(text, self._language)
