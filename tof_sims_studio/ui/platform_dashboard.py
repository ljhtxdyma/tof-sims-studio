"""Platform / plugin dashboard widget.

A pure-presentation widget that shows the platform capability matrix and
plugin health. It performs no IO and no plugin probing; all data arrives via
``set_capabilities`` / ``set_plugin_report``, and the only outbound channel is
``refresh_requested`` (connected by ``MainWindow`` to ``PluginHealthWorker``).
"""
from __future__ import annotations

from qtpy.QtCore import Qt, Signal
from qtpy.QtGui import QBrush, QColor
from qtpy.QtWidgets import (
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

from tof_sims_studio.platform.capabilities import PlatformCapability
from tof_sims_studio.ui import i18n

# Status -> English source text. The actual displayed text is produced by
# _status_text(), which translates via i18n at render time.
_STATUS_TEXT: dict[str, str] = {
    "verified": "Verified",
    "candidate": "Candidate",
    "planned": "Planned",
}


def _status_text(status: str, language: str) -> str:
    """Return the translated display text for a capability status."""
    return i18n.translate(_STATUS_TEXT.get(status, status), language)

# Status -> reinforcement color. The status word is always shown as the cell
# text; color is reinforcement only (CLAUDE.md: never hide status/provenance,
# and never make it color-only).
_STATUS_COLOR: dict[str, QColor] = {
    "verified": QColor("#2e7d32"),   # green
    "candidate": QColor("#b26a00"),  # amber
    "planned": QColor("#6b7280"),    # gray
}


class PlatformDashboardWidget(QWidget):
    """Dashboard showing the capability matrix and plugin health."""

    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._capabilities: tuple[PlatformCapability, ...] = ()
        self._plugin_summary: tuple[int, int] | None = None
        self._last_report: list[dict] | None = None
        self._language: str = "en"
        self._status_label_source: str = ""
        self._build_ui()
        self.retranslate_ui(self._language)

    # --- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        # Header row: title + spacer + refresh button + status label.
        header = QHBoxLayout()
        self._title_label = QLabel("Capability Matrix")
        self._title_label.setObjectName("DashboardPageTitle")
        self._status_label = QLabel("")
        self._status_label.setObjectName("DashboardStatus")
        self._refresh_button = QPushButton("Refresh")
        self._refresh_button.setObjectName("PlatformRefreshButton")
        self._refresh_button.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self._title_label)
        header.addStretch(1)
        header.addWidget(self._status_label)
        header.addWidget(self._refresh_button)
        outer.addLayout(header)

        # Vertical splitter: matrix + evidence on top, plugin health below.
        splitter = QSplitter(Qt.Vertical)
        splitter.setObjectName("DashboardSplitter")
        splitter.setHandleWidth(5)
        splitter.setChildrenCollapsible(False)

        top_half = QWidget()
        top_layout = QVBoxLayout(top_half)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(4)
        self._capability_table = self._build_capability_table()
        top_layout.addWidget(self._capability_table)
        self._evidence_label = QLabel("")
        self._evidence_label.setWordWrap(True)
        self._evidence_label.setObjectName("EvidenceLabel")
        top_layout.addWidget(self._evidence_label)
        splitter.addWidget(top_half)
        self._plugin_table = self._build_plugin_table()
        splitter.addWidget(self._plugin_table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([420, 260])
        outer.addWidget(splitter, stretch=1)

        # Selection -> evidence.
        self._capability_table.itemSelectionChanged.connect(self._on_capability_selected)
        self._show_plugin_placeholder_translated(self._language)

    def _build_capability_table(self) -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setObjectName("CapabilityMatrix")
        table.setHorizontalHeaderLabels(
            ["Stage", "Title", "Status", "Owner Module", "UI Surface"]
        )
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(30)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.horizontalHeader().setMinimumHeight(34)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    # --- public setters ----------------------------------------------------

    def set_capabilities(self, capabilities: tuple[PlatformCapability, ...]) -> None:
        self._capabilities = tuple(capabilities)
        self._rebuild_capability_rows()

    def _rebuild_capability_rows(self) -> None:
        self._rebuild_capability_rows_translated(self._language)

    def _rebuild_capability_rows_translated(self, language: str) -> None:
        table = self._capability_table
        # Preserve selection across retranslation.
        selected_rows = {idx.row() for idx in table.selectedIndexes()}
        table.setRowCount(0)
        for cap in self._capabilities:
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(cap.stage))
            table.setItem(row, 1, QTableWidgetItem(cap.title))
            status_text = _status_text(cap.status, language)
            status_item = QTableWidgetItem(status_text)
            color = _STATUS_COLOR.get(cap.status)
            if color is not None:
                status_item.setForeground(QBrush(color))
            status_item.setToolTip(status_text)
            table.setItem(row, 2, status_item)
            table.setItem(row, 3, QTableWidgetItem(cap.owner_module))
            table.setItem(row, 4, QTableWidgetItem(cap.ui_surface))
        for r in selected_rows:
            if 0 <= r < table.rowCount():
                table.selectRow(r)
        # If a row was selected, refresh the evidence label language too.
        if selected_rows:
            self._on_capability_selected()

    def _on_capability_selected(self) -> None:
        rows = {idx.row() for idx in self._capability_table.selectedIndexes()}
        if not rows:
            self._evidence_label.setText("")
            return
        row = min(rows)
        caps = self._capabilities
        if not (0 <= row < len(caps)):
            self._evidence_label.setText("")
            return
        cap = caps[row]
        ext = ", ".join(cap.extension_points) or "—"
        refs = ", ".join(cap.validation_refs) or "—"
        ext_label = i18n.translate("Extension Points", self._language)
        refs_label = i18n.translate("Validation Evidence", self._language)
        self._evidence_label.setText(
            f"{ext_label}: {ext}\n{refs_label}: {refs}"
        )

    def _build_plugin_table(self) -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setObjectName("PluginHealth")
        table.setHorizontalHeaderLabels(
            ["Plugin", "Package", "Adapter", "Default", "Capabilities"]
        )
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(30)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.horizontalHeader().setMinimumHeight(34)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    def set_plugin_report(self, report: list[dict]) -> None:
        self._last_report = list(report)
        self._rebuild_plugin_rows_translated(self._language)
        available = sum(1 for entry in report if entry.get("available"))
        self._plugin_summary = (available, len(report))

    def plugin_summary(self) -> tuple[int, int]:
        # Cached on set_plugin_report; returns (available, total).
        if self._plugin_summary is None:
            return (0, 0)
        return self._plugin_summary

    def plugin_table_is_empty(self) -> bool:
        """True if no real plugin report has been loaded yet."""
        return self._plugin_summary is None

    def set_status_message(self, message: str) -> None:
        """Show a transient status string (e.g. 'Checking...') in the header."""
        self._status_label_source = message
        self._status_label.setText(i18n.translate(message, self._language))

    # --- i18n --------------------------------------------------------------

    def retranslate_ui(self, language: str = "en") -> None:
        self._language = language
        self._title_label.setText(i18n.translate("Capability Matrix", language))
        refresh_text = i18n.translate("Refresh", language)
        refresh_tip = i18n.translate(
            "Refresh runtime and plugin status", language
        )
        self._refresh_button.setText(refresh_text)
        self._refresh_button.setToolTip(refresh_tip)
        self._refresh_button.setAccessibleName(refresh_text)
        self._refresh_button.setAccessibleDescription(refresh_tip)
        self._status_label.setText(i18n.translate(self._status_label_source, language))
        cap_headers = ["Stage", "Title", "Status", "Owner Module", "UI Surface"]
        self._capability_table.setHorizontalHeaderLabels(
            [i18n.translate(h, language) for h in cap_headers]
        )
        plugin_headers = ["Plugin", "Package", "Adapter", "Default", "Capabilities"]
        self._plugin_table.setHorizontalHeaderLabels(
            [i18n.translate(h, language) for h in plugin_headers]
        )
        # Re-render rows so status text + placeholder follow the new language.
        self._rebuild_capability_rows_translated(language)
        if self._plugin_summary is None:
            self._show_plugin_placeholder_translated(language)
        else:
            self._rebuild_plugin_rows_translated(language)

    def _show_plugin_placeholder_translated(self, language: str) -> None:
        table = self._plugin_table
        table.setRowCount(0)
        table.insertRow(0)
        table.setItem(0, 0, QTableWidgetItem(
            i18n.translate("Click Refresh to probe plugin runtimes.", language)))
        table.setSpan(0, 0, 1, 5)

    def _rebuild_plugin_rows_translated(self, language: str) -> None:
        # Re-render from the last report (header labels already changed).
        if self._last_report is None:
            return
        report = self._last_report
        table = self._plugin_table
        table.setRowCount(0)
        for entry in report:
            row = table.rowCount()
            table.insertRow(row)
            state_src = "available" if entry.get("available") else "missing"
            state = i18n.translate(state_src, language)
            values = [
                str(entry.get("plugin_id", "")),
                f"{state} ({entry.get('version', '')})",
                str(entry.get("adapter", "") or ""),
                i18n.translate("off", language),
                ", ".join(str(c) for c in entry.get("capabilities", [])),
            ]
            for col, value in enumerate(values):
                table.setItem(row, col, QTableWidgetItem(value))
