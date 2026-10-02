"""Independent sub-spectrum window spawned from a box-selected mass range.

Mirrors the official TOF-DR "Spawn" command: the user rubber-bands a region
of the total spectrum and opens it as a standalone, freely resizable window
for close inspection while the main spectrum stays put. The dialog is
non-modal and owns a plain ``SpectrumPanel`` with peak selection disabled —
identification stays in the main window, this window is for reading.
"""
from __future__ import annotations

import numpy as np
from qtpy.QtWidgets import QDialog, QVBoxLayout, QWidget

from tof_sims_studio.ui.i18n import normalize_language, translate
from tof_sims_studio.ui.spectrum_panel import SpectrumPanel


class SubSpectrumDialog(QDialog):
    """Non-modal window showing one sliced mass range of a spectrum."""

    def __init__(
        self,
        mass_axis: np.ndarray,
        intensity: np.ndarray,
        *,
        language: str = "en",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("SubSpectrumDialog")
        self._language = normalize_language(language)
        axis = np.asarray(mass_axis, dtype=float)
        values = np.asarray(intensity, dtype=float)
        lo = float(axis.min()) if axis.size else 0.0
        hi = float(axis.max()) if axis.size else 0.0
        self.mass_range = (lo, hi)
        self.setWindowTitle(
            f"{translate('Sub-Spectrum', self._language)} — "
            f"m/z {lo:.4f} – {hi:.4f}"
        )
        self.panel = SpectrumPanel(
            self,
            peak_selection_enabled=False,
            title_source="Sub-Spectrum",
        )
        self.panel.set_language(self._language)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panel)
        self.panel.plot_spectrum(axis, values)
        self.resize(720, 420)
