"""Integration-table export failures stay visible and can be retried."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest
from qtpy.QtTest import QTest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QDialog, QFileDialog, QMessageBox, QPushButton

from tof_sims_studio.core.analysis.peak_integration import BatchIntegrationTable
from tof_sims_studio.ui.i18n import translate
from tof_sims_studio.ui.results_dialogs import show_integration_table_dialog


@pytest.mark.parametrize("language", ["en", "zh_CN"])
@pytest.mark.parametrize("error", [PermissionError("Access denied"), OSError("Disk full"),
                                  csv.Error("Invalid CSV output")])
def test_export_button_failure_is_visible_without_success_callback(
    qapp, monkeypatch, tmp_path, language, error,
):
    target = tmp_path / "integration.csv"
    table = BatchIntegrationTable(("Al",), ({"file": "sample.raw", "Al": 26},))
    exported, warnings = [], []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), "CSV"))

    def fail_write(*_args):
        raise error

    monkeypatch.setattr(BatchIntegrationTable, "to_csv", fail_write)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))

    def click_export(dialog):
        dialog.show()
        button = next(button for button in dialog.findChildren(QPushButton)
                      if button.text() == translate("Export CSV...", language))
        QTest.mouseClick(button, Qt.LeftButton)
        qapp.processEvents()
        assert dialog.isVisible(), "A failed export must leave the result available for retry"
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", click_export)
    show_integration_table_dialog(None, table, language=language, on_exported=exported.append)

    assert exported == []
    assert not target.exists()
    assert len(warnings) == 1
    assert warnings[0][1] == translate("Export failed", language)
    assert warnings[0][2] == translate("Integration table export failed: {msg}", language).format(
        msg=str(error)
    )


def test_export_can_retry_after_io_failure_and_retains_exact_table(qapp, monkeypatch, tmp_path):
    target = tmp_path / "integration.csv"
    table = BatchIntegrationTable(("Al",), ({"file": "sample.raw", "Al": 26},))
    write = BatchIntegrationTable.to_csv
    attempts, exported, warnings = [], [], []

    def retry_write(self, path):
        attempts.append(path)
        if len(attempts) == 1:
            raise PermissionError("Access denied")
        return write(self, path)

    monkeypatch.setattr(BatchIntegrationTable, "to_csv", retry_write)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), "CSV"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))

    def retry(dialog):
        dialog.show()
        button = next(button for button in dialog.findChildren(QPushButton)
                      if button.text() == "Export CSV...")
        QTest.mouseClick(button, Qt.LeftButton)
        QTest.mouseClick(button, Qt.LeftButton)
        qapp.processEvents()
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", retry)
    show_integration_table_dialog(None, table, on_exported=exported.append)

    assert attempts == [str(target), str(target)]
    assert len(warnings) == 1
    assert exported == [str(target)]
    with Path(target).open(encoding="utf-8", newline="") as handle:
        assert list(csv.DictReader(handle)) == [{"file": "sample.raw", "Al": "26"}]


def test_cancelled_export_does_not_write_or_report_success(qapp, monkeypatch):
    table = BatchIntegrationTable(("Al",), ({"file": "sample.raw", "Al": 26},))
    calls = []
    monkeypatch.setattr(BatchIntegrationTable, "to_csv", lambda *_a: calls.append("write"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: ("", ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a: calls.append("warning"))

    def cancel(dialog):
        next(button for button in dialog.findChildren(QPushButton)
             if button.text() == "Export CSV...").click()
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", cancel)
    show_integration_table_dialog(None, table, on_exported=lambda *_a: calls.append("success"))
    assert calls == []
