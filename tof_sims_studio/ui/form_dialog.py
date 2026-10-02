"""Generic modal form dialog used by spectrum/image tool commands.

Pure presentation: builds a small double/int/combo/peak form and returns
the entered values. Callers own whatever the values trigger.
"""
from __future__ import annotations

from qtpy.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QSpinBox,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


def prompt_form(
    parent: QWidget,
    title: str,
    specs: list[tuple],
    *,
    peak_items: list[tuple[str, float]] | None = None,
    language: str = "en",
) -> dict | None:
    """Build a small modal form of double/int/combo/peak fields.

    Each spec is ``(key, label, kind, default, extra)`` where kind is
    ``"double"`` ((min, max, decimals)), ``"int"`` ((min, max)),
    ``"combo"`` (list of option strings), or ``"peak"`` — a dropdown of the
    currently detected peaks (value = the peak m/z), falling back to a numeric
    entry when no peaks have been detected yet. Returns values or None.
    """
    language = normalize_language(language)
    peak_items = peak_items or []
    dialog = QDialog(parent)
    dialog.setWindowTitle(translate(title, language))
    form = QFormLayout(dialog)
    widgets: dict = {}
    extract: dict = {}
    for key, label, kind, default, extra in specs:
        if kind == "double":
            widget = QDoubleSpinBox()
            lo, hi, decimals = extra
            widget.setRange(lo, hi)
            widget.setDecimals(decimals)
            widget.setValue(default)
            extract[key] = "value"
        elif kind == "int":
            widget = QSpinBox()
            lo, hi = extra
            widget.setRange(lo, hi)
            widget.setValue(default)
            extract[key] = "value"
        elif kind == "peak" and peak_items:
            widget = QComboBox()
            for display, mass in peak_items:
                widget.addItem(display, mass)
            extract[key] = "combo_data"
        elif kind == "peak":  # no detected peaks -> manual numeric entry
            widget = QDoubleSpinBox()
            widget.setRange(0.0, 100000.0)
            widget.setDecimals(3)
            widget.setValue(float(default))
            extract[key] = "value"
        else:  # combo
            widget = QComboBox()
            for option in extra:
                widget.addItem(translate(str(option), language), option)
            if default:
                index = widget.findData(default)
                if index >= 0:
                    widget.setCurrentIndex(index)
            extract[key] = "combo_data"
        form.addRow(translate(label, language), widget)
        widgets[key] = widget
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() != QDialog.Accepted:
        return None
    values: dict = {}
    for key, widget in widgets.items():
        mode = extract[key]
        if mode == "combo_data":
            values[key] = widget.currentData()
        elif mode == "combo_text":
            values[key] = widget.currentText()
        else:
            values[key] = widget.value()
    return values
