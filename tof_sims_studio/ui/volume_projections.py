"""Orthogonal max-projection panel for the 3D volume view.

Mirrors the official TOF-DR 3D window, which always shows XY / XZ / YZ
projections next to the rendered volume so the user can judge the model
without rotating the camera. Pure presentation: the panel never owns data,
``MainWindow`` pushes the currently rendered volume in via ``set_volume``.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.font_manager import FontProperties
from qtpy.QtWidgets import QVBoxLayout, QWidget

_PROJECTION_TITLES = ("XY (top)", "XZ (side)", "YZ (side)")


class VolumeProjectionPanel(QWidget):
    """Three stacked max projections (XY / XZ / YZ) of the current volume."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("VolumeProjectionPanel")
        self._tr = lambda text: text
        self._font = self._find_ui_font()
        self._volume: np.ndarray | None = None
        self._label = ""
        self._figure = Figure(figsize=(2.6, 6.4), dpi=100)
        self._figure.patch.set_facecolor("#ffffff")
        self._axes = [
            self._figure.add_subplot(3, 1, index + 1) for index in range(3)
        ]
        self._canvas = FigureCanvasQTAgg(self._figure)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(0)
        layout.addWidget(self._canvas)
        self._draw()

    def set_volume(
        self,
        volume: np.ndarray | None,
        *,
        label: str = "",
        tr=None,
    ) -> None:
        """Render projections of ``volume`` (z, y, x); ``None`` clears the panel."""
        if tr is not None:
            self._tr = tr
        self._volume = None if volume is None else np.asarray(volume)
        self._label = str(label)
        self._draw()

    def retranslate(self, tr) -> None:
        """Redraw with translated titles after a language switch."""
        self._tr = tr
        self._draw()

    def _draw(self) -> None:
        volume = self._volume
        for ax in self._axes:
            ax.clear()
            ax.set_xticks([])
            ax.set_yticks([])
        if volume is None or volume.size == 0 or volume.ndim < 3:
            for ax in self._axes:
                ax.axis("off")
            self._axes[1].text(
                0.5,
                0.5,
                self._tr("No volume rendered."),
                transform=self._axes[1].transAxes,
                ha="center",
                va="center",
                fontsize=9,
                color="#666666",
                fontproperties=self._font,
            )
        else:
            projections = (
                volume.max(axis=0),  # XY: looking down the cycle/z axis
                volume.max(axis=1),  # XZ: side view
                volume.max(axis=2),  # YZ: side view
            )
            finite = np.isfinite(volume)
            vmax = float(volume[finite].max()) if finite.any() else 1.0
            for ax, image, title in zip(self._axes, projections, _PROJECTION_TITLES):
                ax.imshow(image, cmap="hot", aspect="auto", vmin=0.0, vmax=vmax)
                ax.set_title(
                    self._tr(title), fontsize=9, pad=2, fontproperties=self._font
                )
                if self._label and ax is self._axes[0]:
                    ax.set_xlabel(self._label, fontsize=8, fontproperties=self._font)
        self._figure.tight_layout(pad=0.6)
        self._canvas.draw_idle()

    @staticmethod
    def _find_ui_font() -> FontProperties | None:
        for font_path in (
            Path(r"C:\Windows\Fonts\msyh.ttc"),
            Path(r"C:\Windows\Fonts\simhei.ttf"),
            Path(r"C:\Windows\Fonts\simsun.ttc"),
            Path(r"C:\Windows\Fonts\segoeui.ttf"),
        ):
            if font_path.exists():
                return FontProperties(fname=str(font_path))
        return None
