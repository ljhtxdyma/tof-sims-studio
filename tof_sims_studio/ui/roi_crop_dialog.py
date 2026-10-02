"""ROI Crop / RAW Cropper options dialog.

Pure presentation: collects crop mode, geometry and an optional cropped-RAW
export path. Mask computation lives in ``core.preprocessing.crop``.
"""
from __future__ import annotations

from pathlib import Path

from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QSpinBox,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


def prompt_roi_crop_options(
    parent: QWidget,
    image_shape: tuple[int, int],
    raw_path: Path | None,
    language: str = "en",
) -> dict[str, object] | None:
    """Prompt for ROI crop options; returns the option dict or None."""
    language = normalize_language(language)
    height, width = image_shape
    dialog = QDialog(parent)
    dialog.setWindowTitle(translate("ROI Crop / RAW Cropper", language))
    layout = QFormLayout(dialog)

    mode_combo = QComboBox(dialog)
    for label, key in (
        ("Rectangle", "rectangle"),
        ("Circle", "circle"),
        ("Central fraction", "central_fraction"),
    ):
        mode_combo.addItem(translate(label, language), key)
    layout.addRow(translate("Crop mode:", language), mode_combo)

    x0_spin = QSpinBox(dialog)
    x0_spin.setRange(0, max(0, width - 1))
    x0_spin.setValue(max(0, width // 4))
    x1_spin = QSpinBox(dialog)
    x1_spin.setRange(1, max(1, width))
    x1_spin.setValue(max(1, (width * 3) // 4))
    y0_spin = QSpinBox(dialog)
    y0_spin.setRange(0, max(0, height - 1))
    y0_spin.setValue(max(0, height // 4))
    y1_spin = QSpinBox(dialog)
    y1_spin.setRange(1, max(1, height))
    y1_spin.setValue(max(1, (height * 3) // 4))
    cx_spin = QSpinBox(dialog)
    cx_spin.setRange(0, max(0, width - 1))
    cx_spin.setValue(max(0, width // 2))
    cy_spin = QSpinBox(dialog)
    cy_spin.setRange(0, max(0, height - 1))
    cy_spin.setValue(max(0, height // 2))
    radius_spin = QSpinBox(dialog)
    radius_spin.setRange(1, max(1, min(width, height)))
    radius_spin.setValue(max(1, min(width, height) // 4))
    fraction_spin = QDoubleSpinBox(dialog)
    fraction_spin.setRange(0.01, 1.0)
    fraction_spin.setDecimals(3)
    fraction_spin.setSingleStep(0.05)
    fraction_spin.setValue(0.8)

    layout.addRow(translate("X start (px):", language), x0_spin)
    layout.addRow(translate("X end (px):", language), x1_spin)
    layout.addRow(translate("Y start (px):", language), y0_spin)
    layout.addRow(translate("Y end (px):", language), y1_spin)
    layout.addRow(translate("Center X (px):", language), cx_spin)
    layout.addRow(translate("Center Y (px):", language), cy_spin)
    layout.addRow(translate("Radius (px):", language), radius_spin)
    layout.addRow(translate("Central fraction:", language), fraction_spin)

    export_check = QCheckBox(translate("Also export cropped RAW copy", language), dialog)
    export_check.setEnabled(raw_path is not None)
    export_check.setChecked(False)
    layout.addRow(export_check)

    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    if dialog.exec() != QDialog.Accepted:
        return None

    options: dict[str, object] = {
        "mode": str(mode_combo.currentData()),
        "x0": int(x0_spin.value()),
        "x1": int(x1_spin.value()),
        "y0": int(y0_spin.value()),
        "y1": int(y1_spin.value()),
        "cx": int(cx_spin.value()),
        "cy": int(cy_spin.value()),
        "radius": int(radius_spin.value()),
        "fraction": float(fraction_spin.value()),
    }
    if export_check.isChecked() and raw_path is not None:
        default_name = raw_path.with_name(f"{raw_path.stem}_cropped.raw")
        output_path, _ = QFileDialog.getSaveFileName(
            parent,
            translate("Save Cropped RAW", language),
            str(default_name),
            translate("Cropped RAW (*.raw);;All Files (*)", language),
        )
        if not output_path:
            return None
        options["output_path"] = str(output_path)
    return options
