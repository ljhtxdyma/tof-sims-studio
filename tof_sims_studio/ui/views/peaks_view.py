"""Peaks curation workbench: the manual-intervention front-end.

The detected + annotated peaks land here as the authoritative peak list. Rows are
colour-coded by status so the analyst's attention goes to the *unassigned* and
*ambiguous* peaks; from here a peak can be assigned a candidate or a custom
formula, a missed peak can be added by m/z, and a spurious one deleted or flagged.
Every edit is routed (by the controller) to the :class:`PeakList` and persisted.
"""
from __future__ import annotations

import math

import numpy as np
from qtpy.QtCore import Qt, Signal
from qtpy.QtGui import QColor, QDoubleValidator
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.core.peaklist import peak_window_from_mapping
from tof_sims_studio.ui.i18n import Literal, normalize_language, translate
from tof_sims_studio.ui.spectrum_panel import SpectrumPanel

_PEAK_HEADERS = (
    "m/z", "Ion", "Formula", "Conf.", "ppm", "SNR", "FWHM", "Status", "Source",
)
_CANDIDATE_HEADERS = ("Formula", "Ion", "Exact m/z", "ppm", "Conf.")

# Species colors mirror the TOF-DR peak-list palette; the hex value is stored
# on the Peak so every view (table, ion image, volume) shares one identity.
_SPECIES_COLORS: tuple[tuple[str, str], ...] = (
    ("(none)", ""),
    ("Red", "#d62728"),
    ("Orange", "#e08a1e"),
    ("Green", "#2ca02c"),
    ("Cyan", "#17becf"),
    ("Blue", "#1f77b4"),
    ("Purple", "#9467bd"),
    ("Magenta", "#e377c2"),
    ("Gray", "#7f7f7f"),
)

# Status is shown as a compact cell accent rather than tinting every column.
# This keeps dense scientific tables readable while still surfacing review work.
_STATUS_COLORS = {
    "unassigned": QColor(255, 239, 241),
    "ambiguous": QColor(255, 247, 224),
    "flagged": QColor(255, 237, 211),
    "assigned": QColor(232, 246, 240),
}
_STATUS_TEXT_COLORS = {
    "unassigned": QColor(170, 43, 57),
    "ambiguous": QColor(143, 91, 0),
    "flagged": QColor(171, 82, 0),
    "assigned": QColor(22, 111, 77),
}


def _table(headers, object_name: str) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setObjectName(object_name)
    table.setHorizontalHeaderLabels(list(headers))
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(30)
    table.horizontalHeader().setMinimumHeight(34)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    return table


class PeaksView(QWidget):
    """Full peak table + Peak ID candidates + manual-curation controls."""

    peak_row_selected = Signal()
    peak_activated = Signal(int)
    assign_requested = Signal()                  # legacy: assign selected candidate
    assign_formula_requested = Signal(int, str)  # peak_id, formula (custom assign)
    add_peak_requested = Signal(float)           # m/z
    delete_requested = Signal(int)               # peak_id
    flag_requested = Signal(int)                 # peak_id
    undo_requested = Signal()
    redo_requested = Signal()
    mapping_requested = Signal()
    depth_requested = Signal()
    volume_requested = Signal()
    # peak_id + changed Peak fields (lo_mass/hi_mass/rsf/use_*/species_color)
    properties_edited = Signal(int, dict)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("PeaksView")
        self._language = "en"
        self._peak_list = None
        self._saturation_suspects: tuple[float, ...] = ()
        self._candidate_assignment_available = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        split = QSplitter(Qt.Horizontal)
        self._table_splitter = split
        split.setObjectName("PeaksTableSplitter")
        split.setHandleWidth(7)
        split.setChildrenCollapsible(False)
        self.peak_table = _table(_PEAK_HEADERS, "PeakTable")
        self.peak_table.itemSelectionChanged.connect(self._on_peak_selection_changed)
        self.peak_table.itemDoubleClicked.connect(
            lambda _item: self._emit_current_peak_activated()
        )
        self.candidate_table = _table(_CANDIDATE_HEADERS, "CandidateTable")
        self.candidate_table.itemSelectionChanged.connect(self._update_assign_state)
        peak_header = self.peak_table.horizontalHeader()
        peak_header.setMinimumSectionSize(45)
        peak_header.setSectionResizeMode(QHeaderView.Interactive)
        for column, width in enumerate((90, 82, 105, 62, 68, 68, 76, 92, 90)):
            peak_header.resizeSection(column, width)
        # Formula, not the one-word provenance tag, absorbs leftover width.
        peak_header.setSectionResizeMode(2, QHeaderView.Stretch)
        candidate_header = self.candidate_table.horizontalHeader()
        candidate_header.setMinimumSectionSize(45)
        # Content-sized columns: fixed (88,66,88,66) truncated real content
        # ("C2H3O+" in Ion, "-108.5" in ppm). Conf. absorbs leftover width.
        candidate_header.setSectionResizeMode(QHeaderView.ResizeToContents)
        candidate_header.setSectionResizeMode(
            len(_CANDIDATE_HEADERS) - 1, QHeaderView.Stretch
        )
        peak_pane = self._table_pane("Detected peaks", self.peak_table)
        candidate_pane = self._table_pane("Formula candidates", self.candidate_table)
        right_pane = QWidget()
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)
        right_layout.addWidget(self._build_properties_panel())
        right_layout.addWidget(candidate_pane, stretch=1)
        split.addWidget(peak_pane)
        split.addWidget(right_pane)
        split.setSizes([620, 340])

        # TOF-DR Peak Window: a zoomed view of the selected peak with its
        # integration-window boundaries sits above the list, so selecting a
        # row immediately shows what will be integrated.
        window_pane = QWidget()
        window_layout = QVBoxLayout(window_pane)
        window_layout.setContentsMargins(0, 0, 0, 0)
        window_layout.setSpacing(2)
        self._window_info = QLabel("")
        self._window_info.setObjectName("PeakWindowInfo")
        self.window_panel = SpectrumPanel(
            self,
            title_source="Peak window",
            empty_message_source=(
                "Select a peak to inspect its integration window; "
                "drag the red boundary lines to frame the target peak."
            ),
        )
        self.window_panel.setObjectName("PeakWindowPanel")
        self.window_panel.setMinimumHeight(140)
        window_layout.addWidget(self._window_info)
        window_layout.addWidget(self.window_panel, stretch=1)

        vertical_split = QSplitter(Qt.Vertical)
        vertical_split.setObjectName("PeaksVerticalSplitter")
        # A wider, non-collapsing handle makes the peak-window height freely
        # adjustable; a 5px handle was nearly impossible to grab reliably.
        vertical_split.setHandleWidth(8)
        vertical_split.setChildrenCollapsible(False)
        vertical_split.addWidget(window_pane)
        vertical_split.addWidget(split)
        vertical_split.setStretchFactor(0, 0)
        vertical_split.setStretchFactor(1, 1)
        vertical_split.setSizes([260, 620])
        layout.addWidget(vertical_split, stretch=1)

        # Two explicit rows replace the previous 11-control strip: curation of
        # the selected peak first, derived views/manual addition second.
        controls_frame = QFrame()
        controls_frame.setObjectName("PeakControlBar")
        controls = QGridLayout(controls_frame)
        controls.setContentsMargins(12, 10, 12, 10)
        controls.setHorizontalSpacing(8)
        controls.setVerticalSpacing(8)
        self._selected_label = QLabel("Selected peak")
        self._selected_label.setObjectName("ControlGroupLabel")
        self._assign_btn = QPushButton("Assign")
        self._assign_btn.setProperty("variant", "primary")
        self._assign_btn.clicked.connect(self._on_assign_clicked)
        self._assign_btn.setEnabled(False)
        self._formula_edit = QLineEdit()
        self._formula_edit.setPlaceholderText("Custom formula (e.g. C2H3O)")
        self._formula_edit.setMaximumWidth(220)
        self._formula_edit.setEnabled(False)
        self._formula_edit.textChanged.connect(self._update_assign_state)
        self._flag_btn = QPushButton("Flag")
        self._flag_btn.clicked.connect(self._on_flag_clicked)
        self._flag_btn.setEnabled(False)
        self._delete_btn = QPushButton("Delete")
        self._delete_btn.setProperty("variant", "danger")
        self._delete_btn.clicked.connect(self._on_delete_clicked)
        self._delete_btn.setEnabled(False)
        self._undo_btn = QPushButton("Undo")
        self._undo_btn.setEnabled(False)
        self._undo_btn.clicked.connect(self.undo_requested.emit)
        self._redo_btn = QPushButton("Redo")
        self._redo_btn.setEnabled(False)
        self._redo_btn.clicked.connect(self.redo_requested.emit)
        self._generate_label = QLabel("Generate")
        self._generate_label.setObjectName("ControlGroupLabel")
        self.map_button = QPushButton("Generate Mapping")
        self.map_button.setEnabled(False)
        self.map_button.clicked.connect(self.mapping_requested.emit)
        self.depth_button = QPushButton("Depth Curve")
        self.depth_button.setEnabled(False)
        self.depth_button.clicked.connect(self.depth_requested.emit)
        self.volume_button = QPushButton("3D Volume")
        self.volume_button.setEnabled(False)
        self.volume_button.clicked.connect(self.volume_requested.emit)
        self._add_label = QLabel("Add m/z")
        self._add_mz_edit = QLineEdit()
        self._add_mz_edit.setPlaceholderText("m/z")
        self._add_mz_edit.setMaximumWidth(90)
        self._add_mz_edit.setValidator(QDoubleValidator(0.0, 1.0e9, 6, self))
        self._add_mz_edit.textChanged.connect(self._update_add_state)
        self._add_btn = QPushButton("Add peak")
        self._add_btn.setEnabled(False)
        self._add_btn.clicked.connect(self._on_add_clicked)
        controls.addWidget(self._selected_label, 0, 0)
        controls.addWidget(self._formula_edit, 0, 1, 1, 2)
        controls.addWidget(self._assign_btn, 0, 3)
        controls.addWidget(self._flag_btn, 0, 4)
        controls.addWidget(self._delete_btn, 0, 5)
        controls.addWidget(self._undo_btn, 0, 7)
        controls.addWidget(self._redo_btn, 0, 8)
        controls.addWidget(self._generate_label, 1, 0)
        controls.addWidget(self.map_button, 1, 1)
        controls.addWidget(self.depth_button, 1, 2)
        controls.addWidget(self.volume_button, 1, 3)
        controls.setColumnStretch(6, 1)
        controls.addWidget(self._add_label, 1, 7)
        controls.addWidget(self._add_mz_edit, 1, 8)
        controls.addWidget(self._add_btn, 1, 9)
        layout.addWidget(controls_frame)

        self._button_tips = {
            self._assign_btn: "Assign the typed formula or selected candidate",
            self._flag_btn: "Flag the selected peak for review",
            self._delete_btn: "Delete the selected peak",
            self._undo_btn: "Undo the last peak-list edit",
            self._redo_btn: "Redo the last undone peak-list edit",
            self.map_button: "Generate an ion image for the selected peak",
            self.depth_button: "Generate a depth curve for the selected peak",
            self.volume_button: "Generate a 3D volume for the selected peak",
            self._add_btn: "Add a manual peak at the entered mass",
        }
        self._update_accessibility()

    def _table_pane(self, title: str, table: QTableWidget) -> QWidget:
        pane = QFrame()
        pane.setObjectName("PeakTablePane")
        pane_layout = QVBoxLayout(pane)
        pane_layout.setContentsMargins(0, 0, 0, 0)
        pane_layout.setSpacing(4)
        label = QLabel(title)
        label.setObjectName("SectionTitle")
        pane_layout.addWidget(label)
        pane_layout.addWidget(table, stretch=1)
        if not hasattr(self, "_table_titles"):
            self._table_titles: dict[QLabel, str] = {}
        self._table_titles[label] = title
        return pane

    # -- TOF-DR-style selected-peak window + properties ------------------------
    def _build_properties_panel(self) -> QWidget:
        """Editable properties of the selected peak (window/RSF/outputs/color)."""
        frame = QFrame()
        frame.setObjectName("PeakPropertiesPane")
        grid = QGridLayout(frame)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self._prop_title = QLabel("Peak properties")
        self._prop_title.setObjectName("SectionTitle")
        grid.addWidget(self._prop_title, 0, 0, 1, 4)

        self._prop_formula = QLabel("—")
        self._prop_formula.setObjectName("PeakPropertyFormula")
        self._prop_labels: list[tuple[QLabel, str]] = []

        def _label(source: str, row: int, col: int) -> QLabel:
            label = QLabel(source)
            label.setObjectName("ControlGroupLabel")
            grid.addWidget(label, row, col)
            self._prop_labels.append((label, source))
            return label

        _label("Formula", 1, 0)
        grid.addWidget(self._prop_formula, 1, 1, 1, 3)

        _label("Mass Low", 2, 0)
        self._prop_lo = QLineEdit()
        self._prop_lo.setValidator(QDoubleValidator(0.0, 1.0e9, 6, self))
        self._prop_lo.editingFinished.connect(
            lambda: self._emit_float_edit("lo_mass", self._prop_lo)
        )
        grid.addWidget(self._prop_lo, 2, 1)
        _label("Mass High", 2, 2)
        self._prop_hi = QLineEdit()
        self._prop_hi.setValidator(QDoubleValidator(0.0, 1.0e9, 6, self))
        self._prop_hi.editingFinished.connect(
            lambda: self._emit_float_edit("hi_mass", self._prop_hi)
        )
        grid.addWidget(self._prop_hi, 2, 3)

        _label("Centroid", 3, 0)
        self._prop_centroid = QLabel("—")
        grid.addWidget(self._prop_centroid, 3, 1)
        _label("RSF", 3, 2)
        self._prop_rsf = QLineEdit()
        self._prop_rsf.setValidator(QDoubleValidator(0.0, 1.0e9, 6, self))
        self._prop_rsf.editingFinished.connect(
            lambda: self._emit_float_edit("rsf", self._prop_rsf)
        )
        grid.addWidget(self._prop_rsf, 3, 3)

        self._prop_imaging = QCheckBox("Imaging")
        self._prop_volume = QCheckBox("3D-Imaging")
        self._prop_profiling = QCheckBox("Profiling")
        self._prop_imaging.toggled.connect(
            lambda on: self._emit_property_edit({"use_imaging": bool(on)})
        )
        self._prop_volume.toggled.connect(
            lambda on: self._emit_property_edit({"use_volume": bool(on)})
        )
        self._prop_profiling.toggled.connect(
            lambda on: self._emit_property_edit({"use_profiling": bool(on)})
        )
        grid.addWidget(self._prop_imaging, 4, 0)
        grid.addWidget(self._prop_volume, 4, 1)
        grid.addWidget(self._prop_profiling, 4, 2)

        _label("Species color", 5, 0)
        self._prop_color = QComboBox()
        for name, hex_value in _SPECIES_COLORS:
            self._prop_color.addItem(name, hex_value)
        self._prop_color.currentIndexChanged.connect(self._on_color_changed)
        grid.addWidget(self._prop_color, 5, 1, 1, 2)
        self._prop_checkbox_sources = (
            (self._prop_imaging, "Imaging"),
            (self._prop_volume, "3D-Imaging"),
            (self._prop_profiling, "Profiling"),
        )
        self.clear_peak_properties()
        return frame

    def _property_widgets(self) -> tuple:
        return (
            self._prop_lo, self._prop_hi, self._prop_rsf,
            self._prop_imaging, self._prop_volume, self._prop_profiling,
            self._prop_color,
        )

    def _emit_float_edit(self, field: str, edit: QLineEdit) -> None:
        try:
            value = float(edit.text().strip())
        except ValueError:
            return
        if not math.isfinite(value):
            return
        self._emit_property_edit({field: value})

    def _emit_property_edit(self, changes: dict) -> None:
        peak_id = self.current_peak_id()
        if peak_id is None or not changes:
            return
        self.properties_edited.emit(int(peak_id), changes)

    def _on_color_changed(self, index: int) -> None:
        self._emit_property_edit(
            {"species_color": str(self._prop_color.itemData(index) or "")}
        )

    def show_peak_properties(self, peak: dict) -> None:
        """Populate the properties editor from the selected peak payload."""
        widgets = self._property_widgets()
        for widget in widgets:
            widget.blockSignals(True)
        try:
            ion = str(peak.get("ion_label") or "")
            formula = str(peak.get("formula") or "")
            label = "  ".join(part for part in (ion, formula) if part)
            self._prop_formula.setText(label or "—")
            apex = float(peak.get("apex_mass") or peak.get("mass") or 0.0)
            window = peak_window_from_mapping(peak) or (apex, apex)
            lo, hi = float(window[0]), float(window[1])
            self._prop_lo.setText(f"{lo:.4f}")
            self._prop_hi.setText(f"{hi:.4f}")
            self._prop_centroid.setText(f"{apex:.4f}")
            self._prop_rsf.setText(f"{float(peak.get('rsf', 1.0)):.4g}")
            self._prop_imaging.setChecked(bool(peak.get("use_imaging", True)))
            self._prop_volume.setChecked(bool(peak.get("use_volume", True)))
            self._prop_profiling.setChecked(bool(peak.get("use_profiling", True)))
            color = str(peak.get("species_color") or "")
            index = self._prop_color.findData(color)
            self._prop_color.setCurrentIndex(index if index >= 0 else 0)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        for widget in widgets:
            widget.setEnabled(True)

    def clear_peak_properties(self) -> None:
        """Disable and blank the properties editor when nothing is selected."""
        widgets = self._property_widgets()
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self._prop_formula.setText("—")
            self._prop_lo.clear()
            self._prop_hi.clear()
            self._prop_centroid.setText("—")
            self._prop_rsf.clear()
            self._prop_imaging.setChecked(False)
            self._prop_volume.setChecked(False)
            self._prop_profiling.setChecked(False)
            self._prop_color.setCurrentIndex(0)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        for widget in widgets:
            widget.setEnabled(False)

    def show_peak_window(self, mass_axis, intensity, peak: dict) -> None:
        """Plot the selected peak's neighborhood with its integration window."""
        axis = np.asarray(mass_axis, dtype=float)
        spectrum = np.asarray(intensity, dtype=float)
        apex = float(peak.get("apex_mass") or peak.get("mass") or 0.0)
        window = peak_window_from_mapping(peak)
        if axis.size == 0 or spectrum.size == 0 or apex <= 0.0:
            self.clear_peak_window()
            return
        if window is None:
            window = (apex - 0.05, apex + 0.05)
        lo, hi = float(window[0]), float(window[1])
        half = max((hi - lo) / 2.0, 0.005)
        pad = max(half * 5.0, 0.3)
        mask = (axis >= apex - pad) & (axis <= apex + pad)
        if not bool(mask.any()):
            self.clear_peak_window()
            return
        label = str(peak.get("ion_label") or peak.get("formula") or "")
        detail = f"{label}  m/z {apex:.4f}" if label else f"m/z {apex:.4f}"
        self.window_panel.plot_spectrum(
            axis[mask], spectrum[mask],
            title=["Peak window", Literal(f" — {detail}")],
        )
        self.window_panel.set_window_bounds(lo, hi, editable=True)
        in_window = (axis >= lo) & (axis <= hi)
        weights = spectrum[in_window]
        integral = float(weights.sum())
        centroid = (
            float((axis[in_window] * weights).sum() / weights.sum())
            if weights.sum() > 0
            else apex
        )
        fwhm = float(peak.get("fwhm_da") or 0.0)
        resolution = apex / fwhm if fwhm > 0 else 0.0
        self._window_info.setText(
            f"{translate('Integral', self._language)} {integral:,.0f}     "
            f"{translate('Centroid', self._language)} {centroid:.4f}     "
            f"{translate('Mass Res', self._language)} {resolution:,.0f}     "
            f"{translate('Window', self._language)} {lo:.4f} – {hi:.4f}"
        )
        self.window_panel.figure.canvas.draw_idle()

    def clear_peak_window(self) -> None:
        self.window_panel.clear_spectrum()
        self._window_info.setText("")

    # -- population -----------------------------------------------------------
    def set_saturation_suspects(self, exact_masses) -> None:
        """Reference masses whose dominant peak was excluded from the lock-mass
        fit as a detector-saturation suspect (residual deliberately preserved).
        Rows near these masses get an amber ppm cell plus an explaining tooltip
        (a ⚠ glyph was tried first but renders as tofu in the table font)."""
        self._saturation_suspects = tuple(float(m) for m in (exact_masses or ()))

    def _is_saturation_suspect(self, mass: float) -> bool:
        return any(
            abs(float(mass) - suspect) <= 0.02
            for suspect in getattr(self, "_saturation_suspects", ())
        )

    def load_peak_list(self, peak_list) -> None:
        """Fill the table from a PeakList, colour-coded by status."""
        selected_peak_id = self.current_peak_id()
        scroll_value = self.peak_table.verticalScrollBar().value()
        self._peak_list = peak_list
        self._update_add_state()
        peaks = list(getattr(peak_list, "peaks", []) or [])
        self.peak_table.setRowCount(0)
        for peak in peaks:
            row = self.peak_table.rowCount()
            self.peak_table.insertRow(row)
            ppm = peak.mass_error_ppm
            ppm_text = "" if ppm != ppm else f"{ppm:+.1f}"   # NaN-safe
            saturation_suspect = self._is_saturation_suspect(peak.mass)
            cells = [
                f"{peak.mass:.4f}",
                peak.ion_label or "",
                peak.formula or "",
                peak.confidence or "",
                ppm_text,
                f"{peak.snr:.0f}",
                f"{peak.fwhm_da * 1000:.1f}",            # mDa
                translate(peak.status, self._language),
                peak.provenance,
            ]
            color = _STATUS_COLORS.get(peak.status)
            text_color = _STATUS_TEXT_COLORS.get(peak.status)
            species_color = getattr(peak, "species_color", "") or ""
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.UserRole, int(peak.peak_id))
                if col in {0, 4, 5, 6}:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 7 and color is not None:
                    item.setBackground(color)
                    if text_color is not None:
                        item.setForeground(text_color)
                if col == 2 and species_color:
                    # The formula carries the analyst-chosen species color,
                    # mirroring the TOF-DR peak list and every derived view.
                    item.setForeground(QColor(species_color))
                if col == 4 and saturation_suspect and ppm_text:
                    item.setBackground(QColor("#fff3cd"))
                    item.setToolTip(
                        translate(
                            "Intense peak: detector saturation distorts its "
                            "centroid, so it was excluded from the calibration "
                            "anchors and its mass error is preserved, not "
                            "forced to zero.",
                            self._language,
                        )
                    )
                self.peak_table.setItem(row, col, item)
        restored = False
        if selected_peak_id is not None:
            for row in range(self.peak_table.rowCount()):
                item = self.peak_table.item(row, 0)
                if item is not None and item.data(Qt.UserRole) == selected_peak_id:
                    self.peak_table.setCurrentCell(row, 0)
                    self.peak_table.selectRow(row)
                    restored = True
                    break
        if not restored:
            self.peak_table.clearSelection()
        self.peak_table.verticalScrollBar().setValue(scroll_value)
        self._on_peak_selection_changed()

    def clear_peak_list(self) -> None:
        self._peak_list = None
        self._saturation_suspects = ()
        self.peak_table.setRowCount(0)
        self.candidate_table.setRowCount(0)
        self._formula_edit.clear()
        self._add_mz_edit.clear()
        self._add_btn.setEnabled(False)
        self.clear_peak_properties()
        self.clear_peak_window()
        self._on_peak_selection_changed()

    def current_peak_id(self) -> int | None:
        row = self.peak_table.currentRow()
        if row < 0:
            return None
        item = self.peak_table.item(row, 0)
        if item is None:
            return None
        value = item.data(Qt.UserRole)
        return int(value) if value is not None else None

    @property
    def assign_button(self) -> QPushButton:
        """Expose the canonical assignment button to the workbench coordinator."""
        return self._assign_btn

    def set_candidate_assignment_available(self, available: bool) -> None:
        """Allow candidate assignment when selection originated on the plot."""
        self._candidate_assignment_available = bool(available)
        self._update_assign_state()

    def set_history_available(self, *, undo: bool, redo: bool) -> None:
        """Reflect the authoritative edit history without owning that history."""
        self._undo_btn.setEnabled(bool(undo))
        self._redo_btn.setEnabled(bool(redo))

    # -- control handlers -----------------------------------------------------
    def _on_assign_clicked(self) -> None:
        text = self._formula_edit.text().strip()
        peak_id = self.current_peak_id()
        if text and peak_id is not None:
            self.assign_formula_requested.emit(peak_id, text)
            self._formula_edit.clear()
        else:
            # No custom formula typed -> legacy "assign selected candidate" path.
            self.assign_requested.emit()

    def _on_peak_selection_changed(self) -> None:
        selected = self.current_peak_id() is not None
        for widget in (self._formula_edit, self._flag_btn, self._delete_btn):
            widget.setEnabled(selected)
        self._update_assign_state()
        self.peak_row_selected.emit()

    def _update_assign_state(self) -> None:
        selected = self.current_peak_id() is not None
        has_formula = bool(self._formula_edit.text().strip())
        has_candidate = self.candidate_table.currentRow() >= 0
        self._assign_btn.setEnabled(
            (selected and (has_formula or has_candidate))
            or self._candidate_assignment_available
        )

    def _update_add_state(self) -> None:
        text = self._add_mz_edit.text().strip()
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        self._add_btn.setEnabled(
            self._peak_list is not None and math.isfinite(value) and value >= 0.0
        )

    def _on_flag_clicked(self) -> None:
        peak_id = self.current_peak_id()
        if peak_id is not None:
            self.flag_requested.emit(peak_id)

    def _emit_current_peak_activated(self) -> None:
        peak_id = self.current_peak_id()
        if peak_id is not None:
            self.peak_activated.emit(peak_id)

    def _on_delete_clicked(self) -> None:
        peak_id = self.current_peak_id()
        if peak_id is not None:
            self.delete_requested.emit(peak_id)

    def _on_add_clicked(self) -> None:
        try:
            mz = float(self._add_mz_edit.text().strip())
        except ValueError:
            return
        if not math.isfinite(mz) or mz < 0.0:
            self._add_mz_edit.setToolTip(
                translate("Enter a finite, non-negative m/z", self._language)
            )
            return
        self.add_peak_requested.emit(mz)
        self._add_mz_edit.clear()

    def resizeEvent(self, event) -> None:
        """Stack the candidate table below peaks on compact workspaces."""
        orientation = Qt.Vertical if event.size().width() < 1150 else Qt.Horizontal
        if self._table_splitter.orientation() != orientation:
            self._table_splitter.setOrientation(orientation)
            self._table_splitter.setSizes([620, 300])
        super().resizeEvent(event)

    # -- i18n -----------------------------------------------------------------
    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self.peak_table.setHorizontalHeaderLabels(
            [translate(h, self._language) for h in _PEAK_HEADERS]
        )
        self.candidate_table.setHorizontalHeaderLabels(
            [translate(h, self._language) for h in _CANDIDATE_HEADERS]
        )
        self._assign_btn.setText(translate("Assign", self._language))
        self._flag_btn.setText(translate("Flag", self._language))
        self._delete_btn.setText(translate("Delete", self._language))
        self._undo_btn.setText(translate("Undo", self._language))
        self._redo_btn.setText(translate("Redo", self._language))
        self._add_label.setText(translate("Add m/z", self._language))
        self._add_btn.setText(translate("Add peak", self._language))
        self.map_button.setText(translate("Generate Mapping", self._language))
        self.depth_button.setText(translate("Depth Curve", self._language))
        self.volume_button.setText(translate("3D Volume", self._language))
        self._selected_label.setText(translate("Selected peak", self._language))
        self._generate_label.setText(translate("Generate", self._language))
        for label, source in self._table_titles.items():
            label.setText(translate(source, self._language))
        self._prop_title.setText(translate("Peak properties", self._language))
        for label, source in self._prop_labels:
            label.setText(translate(source, self._language))
        for checkbox, source in self._prop_checkbox_sources:
            checkbox.setText(translate(source, self._language))
        current_color = self._prop_color.currentData()
        self._prop_color.blockSignals(True)
        try:
            self._prop_color.clear()
            for name, hex_value in _SPECIES_COLORS:
                self._prop_color.addItem(translate(name, self._language), hex_value)
            color_index = self._prop_color.findData(current_color)
            self._prop_color.setCurrentIndex(color_index if color_index >= 0 else 0)
        finally:
            self._prop_color.blockSignals(False)
        self.window_panel.set_language(self._language)
        self._formula_edit.setPlaceholderText(
            translate("Custom formula (e.g. C2H3O)", self._language)
        )
        if self._peak_list is not None:
            self.load_peak_list(self._peak_list)
        self._update_accessibility()

    def _update_accessibility(self) -> None:
        formula_name = translate("Custom formula", self._language)
        formula_tip = translate(
            "Enter a formula for the selected peak", self._language
        )
        self._formula_edit.setAccessibleName(formula_name)
        self._formula_edit.setAccessibleDescription(formula_tip)
        self._formula_edit.setToolTip(formula_tip)
        mass_name = translate("Add m/z", self._language)
        mass_tip = translate("Enter the mass of a manual peak", self._language)
        self._add_mz_edit.setAccessibleName(mass_name)
        self._add_mz_edit.setAccessibleDescription(mass_tip)
        self._add_mz_edit.setToolTip(mass_tip)
        for button, tip_source in self._button_tips.items():
            tip = translate(tip_source, self._language)
            button.setToolTip(tip)
            button.setAccessibleName(button.text())
            button.setAccessibleDescription(tip)
