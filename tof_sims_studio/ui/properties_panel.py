"""Structured operation results, history, and the low-level activity log."""
from __future__ import annotations

from datetime import datetime
import math

from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.ui.i18n import normalize_language, translate
from tof_sims_studio.ui.peak_review_panel import PeakReviewPanel


class PropertiesPanel(QWidget):
    """Persistent, inspectable evidence for scientific operations."""

    operation_published = Signal(object)
    evidence_mass_selected = Signal(float)
    peak_selected = Signal(int)
    peak_activated = Signal(int)
    peak_candidate_assign_requested = Signal(int, object)

    _MASS_COLUMN_PRIORITY = (
        "Calibrated m/z",
        "Centroid m/z",
        "Dominant m/z",
        "Mass (m/z)",
        "Observed m/z",
        "Exact m/z",
        "Mass",
        "m/z",
    )

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._language = "en"
        self._tabs = QTabWidget()
        self._tabs.setObjectName("InspectorTabs")
        self._records: list[OperationRecord] = []
        self._current_record: OperationRecord | None = None
        self._evidence_mass_column: int | None = None

        self._selection_page = PeakReviewPanel(language=self._language)
        self._selection_page.peak_selected.connect(self.peak_selected.emit)
        self._selection_page.peak_activated.connect(self.peak_activated.emit)
        self._selection_page.assign_requested.connect(
            self.peak_candidate_assign_requested.emit
        )

        self._operation_header = QWidget()
        operation_header_layout = QVBoxLayout(self._operation_header)
        operation_header_layout.setContentsMargins(4, 2, 4, 2)
        operation_header_layout.setSpacing(2)
        result_header = QHBoxLayout()
        self._result_title = QLabel()
        self._result_title.setObjectName("OperationResultTitle")
        self._result_status = QLabel()
        self._result_status.setProperty("role", "statusChip")
        self._result_status.setAlignment(Qt.AlignCenter)
        result_header.addWidget(self._result_title, 1)
        result_header.addWidget(self._result_status)
        operation_header_layout.addLayout(result_header)
        self._result_meta = QLabel()
        self._result_meta.setObjectName("OperationResultMeta")
        self._result_summary = QLabel()
        self._result_summary.setWordWrap(True)
        self._result_summary.setObjectName("OperationResultSummary")
        operation_header_layout.addWidget(self._result_meta)
        operation_header_layout.addWidget(self._result_summary)

        self._result_page = QWidget()
        result_layout = QVBoxLayout(self._result_page)
        result_layout.setContentsMargins(4, 4, 4, 4)
        result_layout.setSpacing(5)

        self._result_values = self._make_table(2)
        self._result_values.setObjectName("OperationResultValues")
        result_layout.addWidget(self._result_values, 1)
        self._result_notes = QLabel()
        self._result_notes.setWordWrap(True)
        self._result_notes.setObjectName("OperationResultNotes")
        result_layout.addWidget(self._result_notes)

        self._evidence_page = QWidget()
        evidence_layout = QVBoxLayout(self._evidence_page)
        evidence_layout.setContentsMargins(4, 4, 4, 4)
        self._evidence_hint = QLabel()
        self._evidence_hint.setObjectName("EvidenceInteractionHint")
        self._evidence_hint.setWordWrap(True)
        self._evidence_hint.hide()
        evidence_layout.addWidget(self._evidence_hint)
        self._evidence_table = self._make_table(0)
        self._evidence_table.setObjectName("OperationEvidenceTable")
        self._evidence_table.setWordWrap(False)
        self._evidence_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._evidence_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._evidence_table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self._evidence_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeToContents
        )
        self._evidence_table.horizontalHeader().setStretchLastSection(False)
        self._evidence_table.cellClicked.connect(self._on_evidence_cell_clicked)
        evidence_layout.addWidget(self._evidence_table)

        self._history = QListWidget()
        self._history.setObjectName("OperationHistory")
        self._history.setSelectionMode(QAbstractItemView.SingleSelection)
        self._history.currentRowChanged.connect(self._show_history_row)

        self._text = QTextEdit()
        self._text.setObjectName("RunConsole")
        self._text.setReadOnly(True)
        self._text.setMinimumHeight(48)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 5)
        layout.setSpacing(3)
        self._tabs.addTab(self._selection_page, "")
        self._tabs.addTab(self._result_page, "")
        self._tabs.addTab(self._evidence_page, "")
        self._tabs.addTab(self._history, "")
        self._tabs.addTab(self._text, "")
        self._tabs.setTabEnabled(self._tabs.indexOf(self._evidence_page), False)
        layout.addWidget(self._operation_header)
        layout.addWidget(self._tabs)
        self._operation_header.hide()
        self.setLayout(layout)
        self.retranslate_ui()

    @staticmethod
    def _make_table(columns: int) -> QTableWidget:
        table = QTableWidget(0, columns)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(28)
        table.horizontalHeader().setMinimumHeight(30)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    @property
    def text_area(self) -> QTextEdit:
        return self._text

    def display_metadata(self, metadata: dict) -> None:
        """Append metadata info to log (does not overwrite history)."""
        lines = []
        for key, value in metadata.items():
            lines.append(f"{key}: {value}")
        joined = "\n".join(lines)
        self._text.append(f"[{datetime.now().strftime('%H:%M:%S')}]\n{joined}")

    def log(self, message: str) -> None:
        """Append a message to the log (O(1) via QTextEdit.append)."""
        self._text.append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")

    def clear_log(self) -> None:
        self._text.clear()

    @property
    def records(self) -> tuple[OperationRecord, ...]:
        return tuple(self._records)

    @property
    def current_record(self) -> OperationRecord | None:
        return self._current_record

    @property
    def peak_review(self) -> PeakReviewPanel:
        return self._selection_page

    def show_peak_review(
        self,
        peak_list: object,
        *,
        selected_peak_id: int | None = None,
        candidates: object | None = None,
        measured_mass: float | None = None,
    ) -> None:
        """Reveal one compact peak/candidate inspector without changing the plot."""
        self._selection_page.load_peak_list(
            peak_list,
            selected_peak_id=selected_peak_id,
        )
        if candidates is not None:
            self._selection_page.set_candidates(
                candidates,
                peak_id=selected_peak_id,
                measured_mass=measured_mass,
            )
        self._tabs.setCurrentWidget(self._selection_page)

    def clear_peak_review(self) -> None:
        self._selection_page.clear()

    def replace_operations(self, records: tuple[OperationRecord, ...]) -> None:
        """Replace the visual history from a durable journal without re-emitting."""
        # Clearing a selected QListWidget can synchronously change its current
        # row. Do not let that slot display the new records while their items
        # are still being rebuilt; publish the completed selection below.
        signals_blocked = self._history.blockSignals(True)
        try:
            self._records = list(records)
            self._history.clear()
            for record in self._records:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, record.request_id)
                self._history.addItem(item)
            if self._records:
                self._history.setCurrentRow(len(self._records) - 1)
        finally:
            self._history.blockSignals(signals_blocked)
        if self._records:
            self._display_record(self._records[-1])
        else:
            self._current_record = None
            self._operation_header.hide()
        self._refresh_history_labels()

    def publish_operation(self, record: OperationRecord) -> None:
        """Append and immediately reveal a structured operation result."""
        if not isinstance(record, OperationRecord):
            raise TypeError("record must be an OperationRecord")
        existing_row = next(
            (
                index
                for index, existing in enumerate(self._records)
                if existing.request_id == record.request_id
                or existing.record_id == record.record_id
            ),
            None,
        )
        if existing_row is None:
            self._records.append(record)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, record.request_id)
            self._history.addItem(item)
            target_row = self._history.count() - 1
        else:
            self._records[existing_row] = record
            item = self._history.item(existing_row)
            item.setData(Qt.UserRole, record.request_id)
            target_row = existing_row
        self._history.setCurrentRow(target_row)
        self._display_record(record)
        target_page = (
            self._evidence_page
            if record.evidence_rows
            else self._result_page
        )
        self._tabs.setCurrentWidget(target_page)
        self.operation_published.emit(record)

    def _show_history_row(self, row: int) -> None:
        if 0 <= row < len(self._records):
            self._display_record(self._records[row])

    def _display_record(self, record: OperationRecord) -> None:
        self._current_record = record
        self._operation_header.show()
        self._result_title.setText(self._tr(record.title))
        self._result_status.setText(self._tr(record.status.title()))
        state = {
            "success": "active",
            "warning": "warning",
            "error": "danger",
            "info": "info",
        }[record.status]
        self._result_status.setProperty("state", state)
        self._result_status.style().unpolish(self._result_status)
        self._result_status.style().polish(self._result_status)
        timestamp = record.created_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        dataset = record.dataset or self._tr("No dataset")
        self._result_meta.setText(f"{dataset}  ·  {timestamp}")
        self._result_summary.setText(self._tr(record.summary))

        traceability = [
            (self._tr("Lifecycle"), self._tr(record.lifecycle.title())),
            (self._tr("Request ID"), record.request_id),
        ]
        for label, value in (
            ("Dataset ID", record.dataset_id),
            ("Dataset source", record.dataset_source),
            ("Input revision", record.input_revision_id),
            ("Output revision", record.output_revision_id),
            ("Parent operations", ", ".join(record.parent_record_ids)),
        ):
            if value:
                traceability.append((self._tr(label), value))
        values = [
            (self._tr("Parameters"), ""),
            *((self._tr(key), self._format_value(value)) for key, value in record.parameters),
            (self._tr("Results"), ""),
            *((self._tr(key), self._format_value(value)) for key, value in record.results),
            (self._tr("Traceability"), ""),
            *((key, self._format_value(value)) for key, value in traceability),
            (self._tr("Provenance"), ""),
            *((self._tr(key), self._format_value(value)) for key, value in record.provenance),
        ]
        self._result_values.setRowCount(len(values))
        self._result_values.setHorizontalHeaderLabels(
            [self._tr("Field"), self._tr("Value")]
        )
        for row, (key, value) in enumerate(values):
            key_item = QTableWidgetItem(key)
            value_item = QTableWidgetItem(value)
            if not value:
                key_item.setData(Qt.UserRole, "section")
                key_item.setFlags(key_item.flags() & ~Qt.ItemIsSelectable)
                value_item.setFlags(value_item.flags() & ~Qt.ItemIsSelectable)
            self._result_values.setItem(row, 0, key_item)
            self._result_values.setItem(row, 1, value_item)
        self._result_values.setVisible(bool(values))

        self._evidence_table.setColumnCount(len(record.evidence_columns))
        self._evidence_table.setHorizontalHeaderLabels(
            [self._tr(column) for column in record.evidence_columns]
        )
        self._evidence_table.setRowCount(len(record.evidence_rows))
        self._evidence_mass_column = self._find_mass_column(record.evidence_columns)
        for row, evidence in enumerate(record.evidence_rows):
            for column, value in enumerate(evidence):
                item = QTableWidgetItem(self._format_value(value))
                if column == self._evidence_mass_column:
                    item.setToolTip(
                        self._tr("Select this row to locate its m/z in the spectrum.")
                    )
                    item.setData(Qt.UserRole, "spectrum-mass")
                self._evidence_table.setItem(row, column, item)
        self._evidence_table.setVisible(bool(record.evidence_columns))
        self._tabs.setTabEnabled(
            self._tabs.indexOf(self._evidence_page),
            bool(record.evidence_columns),
        )
        self._evidence_hint.setText(
            self._tr("Select a row to locate its m/z in the spectrum.")
        )
        self._evidence_hint.setVisible(
            bool(record.evidence_rows) and self._evidence_mass_column is not None
        )
        note_lines = [f"• {self._tr(note)}" for note in record.notes]
        note_lines.extend(
            f"• [{self._tr(issue.severity.upper())}] {issue.code}: {self._tr(issue.message)}"
            for issue in record.issues
        )
        self._result_notes.setText("\n".join(note_lines))
        self._result_notes.setVisible(bool(note_lines))
        self._refresh_history_labels()

    @classmethod
    def _find_mass_column(cls, columns: tuple[str, ...]) -> int | None:
        normalized = [str(column).strip().casefold() for column in columns]
        for label in cls._MASS_COLUMN_PRIORITY:
            try:
                return normalized.index(label.casefold())
            except ValueError:
                continue
        return None

    def _on_evidence_cell_clicked(self, row: int, _column: int) -> None:
        record = self._current_record
        column = self._evidence_mass_column
        if (
            record is None
            or column is None
            or not 0 <= row < len(record.evidence_rows)
        ):
            return
        try:
            mass = float(record.evidence_rows[row][column])
        except (TypeError, ValueError, IndexError):
            return
        if math.isfinite(mass) and mass >= 0.0:
            self.evidence_mass_selected.emit(mass)

    def _format_value(self, value: object) -> str:
        if value is None:
            return "—"
        if isinstance(value, float):
            return f"{value:.6g}"
        if isinstance(value, str):
            return self._tr(value)
        return str(value)

    def _refresh_history_labels(self) -> None:
        for row, record in enumerate(self._records):
            item = self._history.item(row)
            stamp = record.created_at.astimezone().strftime("%H:%M:%S")
            dataset = f"  ·  {record.dataset}" if record.dataset else ""
            lifecycle = (
                f"/{self._tr(record.lifecycle.title())}"
                if record.lifecycle not in {"completed", "failed"}
                else ""
            )
            item.setText(
                f"{stamp}  {self._tr(record.title)}{dataset}  ·  "
                f"{self._tr(record.status.title())}{lifecycle}"
            )

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self._selection_page.set_language(self._language)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._tabs.setTabText(
            self._tabs.indexOf(self._selection_page), self._tr("Selection")
        )
        self._tabs.setTabText(
            self._tabs.indexOf(self._result_page), self._tr("Result")
        )
        self._tabs.setTabText(
            self._tabs.indexOf(self._evidence_page), self._tr("Evidence")
        )
        self._tabs.setTabText(
            self._tabs.indexOf(self._history), self._tr("History")
        )
        self._tabs.setTabText(
            self._tabs.indexOf(self._text), self._tr("Activity")
        )
        self._evidence_hint.setText(
            self._tr("Select a row to locate its m/z in the spectrum.")
        )
        self._refresh_history_labels()
        if self._current_record is not None:
            self._display_record(self._current_record)

    def _tr(self, text: str) -> str:
        return translate(text, self._language)
