"""Calibration dialog input and save failures keep stale fits unavailable."""
from __future__ import annotations

import numpy as np
import pytest
from qtpy.QtCore import Qt
from qtpy.QtTest import QTest
from qtpy.QtWidgets import QFileDialog

from tof_sims_studio.ui.mass_calibration_dialog import MassCalibrationDialog


def _dialog(language: str = "en") -> MassCalibrationDialog:
    dialog = MassCalibrationDialog(
        mass_axis=np.array([12.0, 28.0, 69.0]),
        intensity=np.array([10.0, 20.0, 30.0]),
        language=language,
    )
    dialog.reference_table.setRowCount(0)
    dialog.add_row(observed="12.0", formula="C")
    dialog.add_row(observed="28.0", formula="Si")
    return dialog


def _assert_no_fit_preview(dialog: MassCalibrationDialog) -> None:
    assert dialog.fit is None
    assert dialog.fit_row_indices == ()
    assert not dialog.apply_button.isEnabled()
    assert dialog.quality_label.property("state") == "danger"
    assert "RMS" not in dialog.result_label.text()
    for row in range(dialog.reference_table.rowCount()):
        for column in range(3, 7):
            assert dialog.reference_table.item(row, column).text() == ""


@pytest.mark.parametrize("language", ["en", "zh_CN"])
@pytest.mark.parametrize("error", [PermissionError("Access denied"), OSError("Disk full")])
def test_save_button_reports_io_error_and_clears_old_fit(
    qapp, monkeypatch, tmp_path, language, error
):
    dialog = _dialog(language)
    dialog.fit_calibration()
    assert dialog.fit is not None
    assert dialog.reference_table.item(0, 3).text()
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (str(tmp_path / "calibration.json"), ""),
    )

    def fail_save(_path):
        raise error

    monkeypatch.setattr(dialog, "save_list_to", fail_save)
    dialog.show()
    QTest.mouseClick(dialog.save_list_button, Qt.LeftButton)
    qapp.processEvents()

    _assert_no_fit_preview(dialog)
    assert dialog.result_label.text() == dialog._tr("Save failed: {msg}").format(
        msg=str(error)
    )
    assert not (tmp_path / "calibration.json").exists()
    dialog.close()


@pytest.mark.parametrize("language", ["en", "zh_CN"])
@pytest.mark.parametrize("observed,formula", [("69.0", ""), ("", "Ga")])
def test_checked_partial_reference_is_rejected_with_its_row_number(
    qapp, language, observed, formula
):
    dialog = _dialog(language)
    dialog.fit_calibration()
    assert dialog.fit is not None
    dialog.add_row(observed=observed, formula=formula)
    dialog.show()

    QTest.mouseClick(dialog.fit_button, Qt.LeftButton)
    qapp.processEvents()

    _assert_no_fit_preview(dialog)
    row_error = dialog._tr(
        "Row {row}: enter both observed m/z and formula, or leave both blank."
    ).format(row=3)
    assert dialog.result_label.text() == dialog._tr("Fit failed: {msg}").format(
        msg=row_error
    )
    if language == "zh_CN":
        assert "Row " not in row_error
        assert "3" in row_error
    dialog.close()


def test_fit_failure_clears_previously_displayed_row_results(qapp, monkeypatch):
    dialog = _dialog()
    dialog.fit_calibration()
    assert dialog.reference_table.item(0, 3).text()

    def fail_pairs():
        raise ValueError("Invalid reference")

    monkeypatch.setattr(dialog, "_collect_pairs", fail_pairs)
    QTest.mouseClick(dialog.fit_button, Qt.LeftButton)
    qapp.processEvents()

    _assert_no_fit_preview(dialog)
    assert dialog.result_label.text() == "Fit failed: Invalid reference"
    dialog.close()


def test_blank_placeholders_and_unchecked_partial_rows_preserve_valid_fit(qapp):
    dialog = _dialog()
    dialog.add_row(observed="  ", formula=" ")
    dialog.add_row(checked=False, observed="69.0", formula="")
    dialog.add_row(checked=False, observed="", formula="Ga")
    QTest.mouseClick(dialog.fit_button, Qt.LeftButton)
    qapp.processEvents()

    assert dialog.fit is not None
    assert dialog.fit.n_points == 2
    assert dialog.fit_row_indices == (0, 1)
    assert dialog.apply_button.isEnabled()
    assert dialog.reference_pairs() == [(12.0, "C"), (28.0, "Si")]
    for row in range(2, 5):
        assert dialog.reference_table.item(row, 3).text() == ""
    dialog.close()


def test_only_blank_checked_rows_report_missing_references(qapp):
    dialog = _dialog()
    dialog.reference_table.setRowCount(0)
    dialog.add_row()
    dialog.add_row(observed=" ", formula="  ")
    QTest.mouseClick(dialog.fit_button, Qt.LeftButton)
    qapp.processEvents()

    _assert_no_fit_preview(dialog)
    assert "enter both" not in dialog.result_label.text()
    assert dialog.result_label.text().startswith("Fit failed:")
    dialog.close()
