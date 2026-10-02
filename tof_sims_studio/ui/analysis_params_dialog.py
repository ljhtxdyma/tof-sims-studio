"""Parameter dialog for PCA / K-Means / MCR-ALS analysis entry points."""
from __future__ import annotations

from qtpy.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QSpinBox,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


class AnalysisParamsDialog(QDialog):
    """Simple dialog for analysis parameters."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        n_components: int = 5,
        language: str = "en",
    ):
        super().__init__(parent)
        self._language = normalize_language(language)
        self.setWindowTitle(title)
        layout = QFormLayout(self)

        self._spin = QSpinBox()
        self._spin.setRange(2, 50)
        self._spin.setValue(n_components)
        self._spin.setPrefix("")

        if "K-Means" in title:
            layout.addRow(self._tr("Number of clusters:"), self._spin)
        elif "MCR" in title:
            layout.addRow(self._tr("Number of components:"), self._spin)
        else:
            layout.addRow(self._tr("Number of components:"), self._spin)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    @property
    def n_components(self) -> int:
        return self._spin.value()

    def _tr(self, text: str) -> str:
        return translate(text, self._language)
