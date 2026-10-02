import numpy as np
import pytest
from qtpy.QtWidgets import QDialog, QDialogButtonBox

from tof_sims_studio.core.annotation.formula import formula_mass
from tof_sims_studio.ui.mass_calibration_dialog import MassCalibrationDialog


def _dialog() -> MassCalibrationDialog:
    axis = np.linspace(0.0, 150.0, 3001)
    counts = np.ones_like(axis)
    counts[np.argmin(abs(axis - formula_mass("Si")))] = 1000.0
    counts[np.argmin(abs(axis - formula_mass("Ga")))] = 800.0
    return MassCalibrationDialog(
        mass_axis=axis,
        intensity=counts,
        annotated_peaks=(
            {"mass": formula_mass("Si"), "formula": "Si"},
            {"mass": formula_mass("Ga"), "formula": "Ga"},
        ),
    )


def test_fit_displays_coefficients_and_row_level_residuals(qapp):
    dialog = _dialog()

    dialog.fit_button.click()

    assert dialog.fit is not None
    assert dialog.apply_button.isEnabled()
    assert "RMS" in dialog.result_label.text()
    assert "slope" in dialog.result_label.text()
    assert dialog.reference_table.item(0, 3).text()
    assert dialog.reference_table.item(0, 6).text()
    assert dialog.quality_label.property("state") == "active"


def test_edit_after_fit_invalidates_stale_result(qapp):
    dialog = _dialog()
    dialog.fit_button.click()
    assert dialog.apply_button.isEnabled()

    dialog.reference_table.item(0, 1).setText("28.2")

    assert dialog.fit is None
    assert not dialog.apply_button.isEnabled()
    assert dialog.reference_table.item(0, 6).text() == ""


def test_selecting_reference_links_local_spectrum_view(qapp):
    dialog = _dialog()
    mass = formula_mass("Ga")

    dialog.reference_table.selectRow(1)
    qapp.processEvents()

    low, high = dialog.spectrum_panel.ax.get_xlim()
    assert low < mass < high
    assert high - low < 3.0
    assert dialog.spectrum_panel._peak_highlight is not None


def test_calibration_reference_spectrum_defaults_to_linear():
    dialog = _dialog()

    assert not dialog.spectrum_panel.log_scale
    assert dialog.spectrum_panel.ax.get_yscale() == "linear"


def test_apply_requires_current_fit(qapp):
    dialog = _dialog()
    apply_button = dialog.button_box.button(QDialogButtonBox.Apply)
    assert not apply_button.isEnabled()

    dialog.fit_button.click()
    apply_button.click()

    assert dialog.result() == QDialog.Accepted


def test_calibration_workspace_is_fully_localized_in_chinese(qapp):
    dialog = _dialog()
    dialog._language = "zh_CN"
    dialog.model_label.setText(
        dialog._tr("Model: sqrt(m_exact) = slope × sqrt(m_observed) + intercept")
    )
    dialog.fit_button.click()

    assert dialog.model_label.text().startswith("模型：")
    assert "个参考峰" in dialog.result_label.text()


# -- portable calibration lists (TOF-DR-style Save/Load) ----------------------


def test_fit_summary_shows_correlation(qapp):
    dialog = _dialog()

    dialog.fit_button.click()

    assert "Correl. 1.0" in dialog.result_label.text()


def test_save_then_load_list_relocks_observed_masses(qapp, tmp_path):
    dialog = _dialog()
    dialog.fit_button.click()
    path = tmp_path / "lock_list.json"

    count, saved = dialog.save_list_to(path)

    assert count == 2 and saved == path
    assert dialog.list_source == ""

    # A second sample where the same peaks sit ~0.05 amu higher.
    axis = np.linspace(0.0, 150.0, 30001)
    counts = np.ones_like(axis)
    counts[np.argmin(abs(axis - (formula_mass("Si") + 0.05)))] = 900.0
    counts[np.argmin(abs(axis - (formula_mass("Ga") + 0.05)))] = 700.0
    other = MassCalibrationDialog(
        mass_axis=axis, intensity=counts, annotated_peaks=(), parent=None
    )

    loaded = other.load_list_from(path)

    assert loaded == 2
    assert other.list_source == str(path)
    assert other.reference_table.rowCount() == 2
    assert other.reference_table.item(0, 2).text() == "Si"
    relocked = float(other.reference_table.item(0, 1).text())
    assert relocked == pytest.approx(formula_mass("Si") + 0.05, abs=0.002)
    # The loaded table is not fitted yet; applying stays disabled until Fit.
    assert not other.apply_button.isEnabled()
    other.fit_button.click()
    assert other.fit is not None
    assert other.fit.correlation > 0.999


def test_load_list_error_keeps_table_and_reports(qapp, tmp_path):
    dialog = _dialog()
    path = tmp_path / "broken.json"
    path.write_text('{"schema_version": 99, "references": []}', encoding="utf-8")

    with pytest.raises(ValueError, match="schema version"):
        dialog.load_list_from(path)

    assert dialog.reference_table.rowCount() == 2  # untouched


def test_formula_column_never_collapses_below_its_header(qapp):
    """Regression: Formula was the Stretch column and collapsed to ~21 px on
    real data, hiding both the header text and the formulas."""
    dialog = _dialog()
    dialog.resize(1000, 700)
    dialog.show()
    qapp.processEvents()

    header = dialog.reference_table.horizontalHeader()
    formula_header_width = dialog.reference_table.fontMetrics().horizontalAdvance(
        dialog.reference_table.horizontalHeaderItem(2).text()
    )
    assert header.sectionSize(2) >= max(55, formula_header_width)
    dialog.close()
    assert dialog.list_source == ""
