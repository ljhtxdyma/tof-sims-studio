"""Result table dialogs for spectrum and cross-file tools.

Pure presentation: build and show read-only result tables. Operation
records and status messages stay on the caller (single evidence source).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from qtpy.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


def show_compound_id_results_dialog(
    parent: QWidget,
    matches,
    language: str = "en",
) -> None:
    """Show the Compound ID match table; returns after the dialog closes."""
    language = normalize_language(language)
    dialog = QDialog(parent)
    dialog.setWindowTitle(translate("Compound ID", language))
    layout = QVBoxLayout(dialog)
    if not matches:
        layout.addWidget(QLabel(translate("No reference matches found.", language)))
    else:
        layout.addWidget(
            QLabel(
                translate("{n} reference spectra matched (ranked by score):", language).format(
                    n=len(matches)
                )
            )
        )
        table = QTableWidget(len(matches), 5, dialog)
        table.setHorizontalHeaderLabels(
            [
                translate("Rank", language),
                translate("Identifier", language),
                translate("Score", language),
                translate("Matched peaks", language),
                translate("Description", language),
            ]
        )
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for row, match in enumerate(matches):
            values = [
                str(row + 1),
                str(match.identifier),
                f"{match.score:.4f}",
                str(match.matched_peak_count),
                str(match.comment),
            ]
            for col, value in enumerate(values):
                table.setItem(row, col, QTableWidgetItem(value))
        layout.addWidget(table)
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(820, 360)
    dialog.exec()


def show_integration_table_dialog(
    parent: QWidget,
    table,
    *,
    title: str = "Batch Peak Integration",
    value_fmt: Callable[[float], str] | None = None,
    language: str = "en",
    on_exported: Callable[[str], None] | None = None,
) -> None:
    """Show a per-file peak integration matrix with a CSV export action."""
    language = normalize_language(language)
    if value_fmt is None:
        value_fmt = lambda v: f"{v:.0f}"  # noqa: E731 - integer counts by default
    dialog = QDialog(parent)
    dialog.setWindowTitle(translate(title, language))
    layout = QVBoxLayout(dialog)
    columns = ["file", *table.peak_labels]
    widget = QTableWidget(len(table.rows), len(columns), dialog)
    widget.setHorizontalHeaderLabels(columns)
    widget.verticalHeader().setVisible(False)
    widget.setEditTriggers(QTableWidget.NoEditTriggers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    for row_idx, row in enumerate(table.rows):
        for col_idx, key in enumerate(columns):
            value = row.get(key, "")
            text = (
                Path(str(value)).name
                if key == "file"
                else (value_fmt(float(value)) if value != "" else "")
            )
            widget.setItem(row_idx, col_idx, QTableWidgetItem(text))
    layout.addWidget(widget)

    def export_csv() -> None:
        out_path, _ = QFileDialog.getSaveFileName(
            parent, translate("Export integration table", language), "peak_integration.csv",
            "CSV (*.csv)",
        )
        if out_path:
            try:
                table.to_csv(out_path)
            except Exception as exc:
                QMessageBox.warning(
                    dialog,
                    translate("Export failed", language),
                    translate("Integration table export failed: {msg}", language).format(
                        msg=str(exc)
                    ),
                )
                return
            if on_exported is not None:
                on_exported(out_path)

    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    export_btn = QPushButton(translate("Export CSV...", language))
    export_btn.clicked.connect(export_csv)
    buttons.addButton(export_btn, QDialogButtonBox.ActionRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(760, 360)
    dialog.exec()
