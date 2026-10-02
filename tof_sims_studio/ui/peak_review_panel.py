"""Compact peak and formula-candidate review for a right-side inspector."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import math

from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


_PEAK_HEADERS = ("m/z", "Ion", "Status")
_CANDIDATE_HEADERS = (
    "Formula",
    "Exact m/z",
    "Δppm",
    "Confidence",
    "Evidence",
)
_DETAIL_FIELDS = (
    ("Mass", "mass"),
    ("Ion", "ion"),
    ("Status", "status"),
    ("Intensity", "intensity"),
    ("Area", "area"),
    ("SNR", "snr"),
    ("FWHM", "fwhm"),
    ("Resolution", "resolution"),
    ("Source", "source"),
)


def _record_value(record: object, *names: str, default: object = None) -> object:
    """Read the first available field from a mapping or attribute object."""
    if isinstance(record, Mapping):
        for name in names:
            if name in record:
                return record[name]
        return default
    for name in names:
        if hasattr(record, name):
            return getattr(record, name)
    return default


def _as_records(source: object, *, collection_name: str, marker: str) -> list[object]:
    """Normalize a collection, collection owner, or one mapping into records."""
    if source is None:
        return []
    if isinstance(source, Mapping):
        if collection_name in source:
            source = source[collection_name]
        elif marker in source:
            return [source]
        else:
            return []
    elif hasattr(source, collection_name):
        source = getattr(source, collection_name)
    if isinstance(source, (str, bytes)):
        return []
    try:
        return list(source)  # type: ignore[arg-type]
    except TypeError:
        return [source]


def _finite_number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _format_number(
    value: object,
    *,
    decimals: int | None = None,
    signed: bool = False,
) -> str:
    number = _finite_number(value)
    if number is None:
        return "—"
    if decimals is None:
        return f"{number:.6g}"
    sign = "+" if signed else ""
    return f"{number:{sign}.{decimals}f}"


def _format_evidence(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, Mapping):
        return "; ".join(f"{key}: {item}" for key, item in value.items()) or "—"
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return "; ".join(str(item) for item in value) or "—"
    text = str(value).strip()
    return text or "—"


def _table(headers: tuple[str, ...], object_name: str) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setObjectName(object_name)
    table.setHorizontalHeaderLabels(list(headers))
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(27)
    table.horizontalHeader().setMinimumHeight(30)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    return table


class PeakReviewPanel(QWidget):
    """Compact, model-tolerant peak review intended for a 360--520 px dock.

    ``peak_id`` is the sole public selection key. Programmatic synchronization
    uses :meth:`select_peak`, whose default ``emit=False`` prevents feedback
    loops when a spectrum, a full peak workbench, and this panel share state.
    """

    peak_selected = Signal(int)
    peak_activated = Signal(int)
    assign_requested = Signal(int, object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        language: str = "en",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PeakReviewPanel")
        self.setMinimumWidth(300)
        self._language = normalize_language(language)
        self._peak_records: dict[int, object] = {}
        self._candidate_payloads: list[object] = []
        self._candidate_peak_id: int | None = None
        self._measured_mass: float | None = None
        self._syncing_selection = False
        self._last_emitted_peak_id: int | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self._title = QLabel()
        self._title.setObjectName("PeakReviewTitle")
        root.addWidget(self._title)

        self.peak_table = _table(_PEAK_HEADERS, "PeakReviewPeakTable")
        peak_header = self.peak_table.horizontalHeader()
        peak_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        peak_header.setSectionResizeMode(1, QHeaderView.Stretch)
        peak_header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.peak_table.setMinimumHeight(118)
        self.peak_table.itemSelectionChanged.connect(self._on_peak_selection_changed)
        self.peak_table.itemDoubleClicked.connect(lambda _item: self._emit_current_peak_activated())
        root.addWidget(self.peak_table, 2)

        self._peak_empty = QLabel()
        self._peak_empty.setObjectName("PeakReviewEmptyState")
        self._peak_empty.setAlignment(Qt.AlignCenter)
        self._peak_empty.setWordWrap(True)
        root.addWidget(self._peak_empty)

        details = QFrame()
        details.setObjectName("PeakReviewDetails")
        details_layout = QGridLayout(details)
        details_layout.setContentsMargins(8, 6, 8, 6)
        details_layout.setHorizontalSpacing(7)
        details_layout.setVerticalSpacing(3)
        self._detail_labels: dict[str, QLabel] = {}
        self._detail_values: dict[str, QLabel] = {}
        for index, (label_source, key) in enumerate(_DETAIL_FIELDS):
            row, group = divmod(index, 3)
            label = QLabel()
            label.setObjectName("PeakReviewDetailLabel")
            value = QLabel("—")
            value.setObjectName("PeakReviewDetailValue")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            details_layout.addWidget(label, row, group * 2)
            details_layout.addWidget(value, row, group * 2 + 1)
            details_layout.setColumnStretch(group * 2 + 1, 1)
            self._detail_labels[key] = label
            self._detail_values[key] = value
        root.addWidget(details)

        candidate_header = QHBoxLayout()
        self._candidate_title = QLabel()
        self._candidate_title.setObjectName("PeakReviewCandidateTitle")
        self._candidate_context = QLabel()
        self._candidate_context.setObjectName("PeakReviewCandidateContext")
        self._candidate_context.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        candidate_header.addWidget(self._candidate_title)
        candidate_header.addStretch(1)
        candidate_header.addWidget(self._candidate_context)
        root.addLayout(candidate_header)

        self.candidate_table = _table(
            _CANDIDATE_HEADERS,
            "PeakReviewCandidateTable",
        )
        candidate_table_header = self.candidate_table.horizontalHeader()
        for column in range(4):
            candidate_table_header.setSectionResizeMode(
                column,
                QHeaderView.ResizeToContents,
            )
        candidate_table_header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.candidate_table.setMinimumHeight(118)
        self.candidate_table.itemSelectionChanged.connect(self._update_assign_state)
        root.addWidget(self.candidate_table, 2)

        self._candidate_empty = QLabel()
        self._candidate_empty.setObjectName("PeakReviewEmptyState")
        self._candidate_empty.setAlignment(Qt.AlignCenter)
        self._candidate_empty.setWordWrap(True)
        root.addWidget(self._candidate_empty)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.assign_button = QPushButton()
        self.assign_button.setObjectName("PeakReviewAssignButton")
        self.assign_button.setProperty("variant", "primary")
        self.assign_button.setEnabled(False)
        self.assign_button.clicked.connect(self._emit_assign_requested)
        actions.addWidget(self.assign_button)
        root.addLayout(actions)

        self._update_empty_states()
        self.set_language(self._language)

    @property
    def peak_count(self) -> int:
        return self.peak_table.rowCount()

    @property
    def candidate_count(self) -> int:
        return self.candidate_table.rowCount()

    def current_peak_id(self) -> int | None:
        row = self.peak_table.currentRow()
        if row < 0:
            return None
        item = self.peak_table.item(row, 0)
        if item is None:
            return None
        value = item.data(Qt.UserRole)
        try:
            peak_id = int(value)
        except (TypeError, ValueError):
            return None
        return peak_id if peak_id in self._peak_records else None

    def current_candidate(self) -> object | None:
        row = self.candidate_table.currentRow()
        if not 0 <= row < len(self._candidate_payloads):
            return None
        return self._candidate_payloads[row]

    def load_peak_list(
        self,
        peak_list: object,
        *,
        selected_peak_id: int | None = None,
    ) -> None:
        """Load a ``PeakList``, ``{"peaks": ...}``, or iterable of peak records."""
        previous_id = self.current_peak_id()
        requested_id = previous_id if selected_peak_id is None else int(selected_peak_id)
        records = _as_records(peak_list, collection_name="peaks", marker="peak_id")

        blocked = self.peak_table.blockSignals(True)
        try:
            self.peak_table.setRowCount(0)
            self._peak_records = {}
            for record in records:
                raw_id = _record_value(record, "peak_id", "id")
                try:
                    peak_id = int(raw_id)
                except (TypeError, ValueError):
                    continue
                if peak_id in self._peak_records:
                    continue
                mass = _finite_number(_record_value(record, "mass", "centroid_mass", "mz"))
                if mass is None or mass < 0.0:
                    continue
                ion = str(_record_value(record, "ion_label", "ion", "formula", default="") or "")
                status = str(_record_value(record, "status", default="unassigned") or "")
                row = self.peak_table.rowCount()
                self.peak_table.insertRow(row)
                mass_item = QTableWidgetItem(f"{mass:.4f}")
                mass_item.setData(Qt.UserRole, peak_id)
                mass_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.peak_table.setItem(row, 0, mass_item)
                self.peak_table.setItem(row, 1, QTableWidgetItem(ion))
                self.peak_table.setItem(
                    row,
                    2,
                    QTableWidgetItem(self._tr(status)),
                )
                self._peak_records[peak_id] = record
        finally:
            self.peak_table.blockSignals(blocked)

        self._last_emitted_peak_id = None
        self.clear_candidates()
        if requested_id is not None and requested_id in self._peak_records:
            self.select_peak(requested_id)
        else:
            self._clear_peak_selection()
        self._update_empty_states()

    def select_peak(self, peak_id: int, *, emit: bool = False) -> bool:
        """Select by stable ID; programmatic synchronization is silent by default."""
        try:
            requested = int(peak_id)
        except (TypeError, ValueError):
            return False
        target_row = -1
        for row in range(self.peak_table.rowCount()):
            item = self.peak_table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == requested:
                target_row = row
                break
        if target_row < 0:
            return False

        changed = self.current_peak_id() != requested
        self._syncing_selection = True
        blocked = self.peak_table.blockSignals(True)
        try:
            self.peak_table.setCurrentCell(target_row, 0)
            self.peak_table.selectRow(target_row)
        finally:
            self.peak_table.blockSignals(blocked)
            self._syncing_selection = False
        self._display_peak(requested)
        if self._candidate_peak_id not in (None, requested):
            self.clear_candidates()
        self._update_assign_state()
        self._last_emitted_peak_id = requested
        if emit and changed:
            self.peak_selected.emit(requested)
        return True

    def set_candidates(
        self,
        candidates: object,
        *,
        peak_id: int | None = None,
        measured_mass: float | None = None,
    ) -> None:
        """Show object or mapping candidates without changing their payload type."""
        if peak_id is not None:
            peak_id = int(peak_id)
            self.select_peak(peak_id)
        else:
            peak_id = self.current_peak_id()
        self._candidate_peak_id = peak_id
        self._measured_mass = _finite_number(measured_mass)
        records = _as_records(candidates, collection_name="candidates", marker="formula")

        blocked = self.candidate_table.blockSignals(True)
        try:
            self.candidate_table.setRowCount(0)
            self._candidate_payloads = []
            for candidate in records:
                formula = str(_record_value(candidate, "formula", default="") or "").strip()
                if not formula:
                    continue
                exact_mass = _record_value(
                    candidate,
                    "exact_mass",
                    "exact_mz",
                    "reference_mass",
                )
                ppm = _record_value(
                    candidate,
                    "mass_error_ppm",
                    "delta_ppm",
                    "ppm",
                    "deviation_ppm",
                )
                confidence = _record_value(
                    candidate,
                    "confidence",
                    "score_label",
                    default="—",
                )
                evidence = _record_value(
                    candidate,
                    "evidence",
                    "source",
                    "provenance",
                    "reason",
                )
                row = self.candidate_table.rowCount()
                self.candidate_table.insertRow(row)
                values = (
                    formula,
                    _format_number(exact_mass, decimals=6),
                    _format_number(ppm, decimals=2, signed=True),
                    str(confidence or "—"),
                    _format_evidence(evidence),
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column in (1, 2):
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.candidate_table.setItem(row, column, item)
                self._candidate_payloads.append(candidate)
            if self._candidate_payloads:
                self.candidate_table.setCurrentCell(0, 0)
                self.candidate_table.selectRow(0)
        finally:
            self.candidate_table.blockSignals(blocked)
        self._update_candidate_context()
        self._update_empty_states()
        self._update_assign_state()

    def clear_candidates(self) -> None:
        blocked = self.candidate_table.blockSignals(True)
        try:
            self.candidate_table.setRowCount(0)
            self._candidate_payloads = []
            self.candidate_table.clearSelection()
        finally:
            self.candidate_table.blockSignals(blocked)
        self._candidate_peak_id = None
        self._measured_mass = None
        self._update_candidate_context()
        self._update_empty_states()
        self._update_assign_state()

    def clear(self) -> None:
        self.load_peak_list(())

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self._title.setText(self._tr("Peak Review"))
        self._candidate_title.setText(self._tr("Formula Candidates"))
        self.assign_button.setText(self._tr("Assign Candidate"))
        self.assign_button.setToolTip(
            self._tr("Assign the selected formula candidate to the selected peak")
        )
        self.assign_button.setAccessibleName(self.assign_button.text())
        self.assign_button.setAccessibleDescription(self.assign_button.toolTip())
        self.peak_table.setHorizontalHeaderLabels([self._tr(header) for header in _PEAK_HEADERS])
        self.candidate_table.setHorizontalHeaderLabels(
            [self._tr(header) for header in _CANDIDATE_HEADERS]
        )
        self.peak_table.setAccessibleName(self._tr("Peak list"))
        self.peak_table.setAccessibleDescription(
            self._tr("Select a peak to inspect its measurements and candidates")
        )
        self.candidate_table.setAccessibleName(self._tr("Formula candidates"))
        self.candidate_table.setAccessibleDescription(
            self._tr("Ranked formula candidates for the selected peak")
        )
        for label_source, key in _DETAIL_FIELDS:
            self._detail_labels[key].setText(f"{self._tr(label_source)}:")
        self._peak_empty.setText(self._tr("No peaks available"))
        self._candidate_empty.setText(self._tr("No formula candidates available"))
        self._update_candidate_context()

    def _clear_peak_selection(self) -> None:
        blocked = self.peak_table.blockSignals(True)
        try:
            self.peak_table.clearSelection()
            self.peak_table.setCurrentCell(-1, -1)
        finally:
            self.peak_table.blockSignals(blocked)
        self._display_peak(None)
        self._update_assign_state()

    def _on_peak_selection_changed(self) -> None:
        if self._syncing_selection:
            return
        peak_id = self.current_peak_id()
        self._display_peak(peak_id)
        if peak_id is None:
            self._update_assign_state()
            return
        if self._candidate_peak_id not in (None, peak_id):
            self.clear_candidates()
        self._update_assign_state()
        if peak_id != self._last_emitted_peak_id:
            self._last_emitted_peak_id = peak_id
            self.peak_selected.emit(peak_id)

    def _emit_current_peak_activated(self) -> None:
        peak_id = self.current_peak_id()
        if peak_id is not None:
            self.peak_activated.emit(peak_id)

    def _emit_assign_requested(self) -> None:
        peak_id = self.current_peak_id()
        candidate = self.current_candidate()
        if peak_id is not None and candidate is not None and self._candidate_peak_id == peak_id:
            self.assign_requested.emit(peak_id, candidate)

    def _display_peak(self, peak_id: int | None) -> None:
        record = self._peak_records.get(peak_id) if peak_id is not None else None
        if record is None:
            values = {key: "—" for _source, key in _DETAIL_FIELDS}
        else:
            mass = _record_value(record, "mass", "centroid_mass", "mz")
            ion = _record_value(record, "ion_label", "ion", "formula", default="")
            status = _record_value(record, "status", default="unassigned")
            values = {
                "mass": _format_number(mass, decimals=6),
                "ion": str(ion or "—"),
                "status": self._tr(str(status or "—")),
                "intensity": _format_number(_record_value(record, "intensity")),
                "area": _format_number(_record_value(record, "area")),
                "snr": _format_number(_record_value(record, "snr")),
                "fwhm": _format_number(
                    _record_value(record, "fwhm_da", "fwhm"),
                    decimals=6,
                ),
                "resolution": _format_number(_record_value(record, "resolution")),
                "source": str(_record_value(record, "provenance", "source", default="—") or "—"),
            }
        for key, label in self._detail_values.items():
            label.setText(values[key])

    def _update_candidate_context(self) -> None:
        if self._measured_mass is not None:
            self._candidate_context.setText(f"m/z {self._measured_mass:.4f}")
        elif self._candidate_peak_id is not None:
            record = self._peak_records.get(self._candidate_peak_id)
            mass = _finite_number(
                _record_value(record, "mass", "centroid_mass", "mz") if record is not None else None
            )
            self._candidate_context.setText(f"m/z {mass:.4f}" if mass is not None else "")
        else:
            self._candidate_context.clear()

    def _update_empty_states(self) -> None:
        has_peaks = bool(self.peak_table.rowCount())
        has_candidates = bool(self.candidate_table.rowCount())
        self.peak_table.setVisible(has_peaks)
        self._peak_empty.setVisible(not has_peaks)
        self.candidate_table.setVisible(has_candidates)
        self._candidate_empty.setVisible(not has_candidates)

    def _update_assign_state(self) -> None:
        peak_id = self.current_peak_id()
        self.assign_button.setEnabled(
            peak_id is not None
            and self.current_candidate() is not None
            and self._candidate_peak_id == peak_id
        )

    def _tr(self, text: str) -> str:
        return translate(text, self._language)
