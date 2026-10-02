"""Container that hosts the shared NapariCanvas for the Images / 3D views."""
from __future__ import annotations

from qtpy.QtCore import Qt
from qtpy.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from tof_sims_studio.ui.i18n import normalize_language, translate


class CanvasHostView(QWidget):
    """Empty container; the shell reparents the shared napari canvas in on activate."""

    def __init__(self, *, title: str, ndisplay: int, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("CanvasHostView")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._ndisplay = int(ndisplay)
        self._language = "en"
        self._title_source = title
        if ndisplay == 2:
            self._placeholder_source = (
                "No image layers yet.\n\n"
                "Load a RAW file (the TIC image appears automatically), or select "
                "a peak and use Analyze > Ion Image for Selected Peak (Ctrl+M)."
            )
        else:
            self._placeholder_source = (
                "No 3D layers yet.\n\n"
                "Open a 3D volume file (File > Open 3D Volume), or select a peak "
                "in a depth-profile dataset and use Analyze > 3D Volume for "
                "Selected Peak (Ctrl+Shift+3)."
            )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self._title = QLabel(title)
        self._title.setObjectName("ViewStripTitle")
        self._title.setContentsMargins(8, 3, 8, 3)
        header.addWidget(self._title)
        # TOF-DR annotates every ion image with Cts/Max/Scale; the info strip
        # mirrors that for whichever layer is active in the shared canvas.
        self._info = QLabel("")
        self._info.setObjectName("CanvasLayerInfo")
        self._info.setContentsMargins(0, 3, 8, 3)
        header.addWidget(self._info, 1)
        layout.addLayout(header)
        holder = QWidget()
        holder.setObjectName("CanvasBody")
        holder.setAttribute(Qt.WA_StyledBackground, True)
        self._body = QVBoxLayout(holder)
        self._body.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(holder, stretch=1)
        self._placeholder = QLabel(self._placeholder_source)
        self._placeholder.setObjectName("CanvasEmptyState")
        self._placeholder.setAlignment(Qt.AlignCenter)
        self._placeholder.setWordWrap(True)
        self._body.addWidget(self._placeholder)

    def set_info(self, text: str) -> None:
        """Show active-layer statistics (Cts/Max/Scale) next to the title."""
        self._info.setText(str(text))

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self._title.setText(translate(self._title_source, self._language))
        self._placeholder.setText(translate(self._placeholder_source, self._language))

    @property
    def ndisplay(self) -> int:
        return self._ndisplay

    def take_canvas(self, canvas: QWidget) -> None:
        self._placeholder.setVisible(False)
        canvas.setParent(self)
        self._body.addWidget(canvas, stretch=1)
        canvas.setVisible(True)

    def show_unavailable(self, message: str) -> None:
        """Keep the view usable when napari/OpenGL cannot be initialized."""
        self.release_canvas()
        self._placeholder_source = message
        self._placeholder.setText(translate(message, self._language))
        self._placeholder.setVisible(True)

    def release_canvas(self) -> None:
        for i in reversed(range(self._body.count())):
            widget = self._body.itemAt(i).widget()
            if widget is not None and widget is not self._placeholder:
                self._body.removeWidget(widget)
                widget.setParent(None)
        self._placeholder.setVisible(True)
