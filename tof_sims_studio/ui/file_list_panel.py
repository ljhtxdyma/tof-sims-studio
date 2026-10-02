"""Narrow list of recent datasets; selecting one reloads it."""
from __future__ import annotations

from pathlib import Path

from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from tof_sims_studio.ui.i18n import normalize_language, translate


class FileListPanel(QWidget):
    """Sidebar list of recent datasets. Emits a path to reload when selected."""

    file_activated = Signal(object)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("FileListPanel")
        self._language = "en"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._title = QLabel("Recent datasets")
        self._title.setObjectName("FileListTitle")
        self._title.setContentsMargins(8, 6, 8, 6)
        layout.addWidget(self._title)
        self._list = QListWidget()
        self._list.setObjectName("FileList")
        self._list.setTextElideMode(Qt.ElideMiddle)
        self._list.currentItemChanged.connect(self._on_current_changed)
        layout.addWidget(self._list, stretch=1)

    def add_file(self, path) -> None:
        path = Path(path)
        for i in range(self._list.count()):
            if self._list.item(i).data(Qt.UserRole) == path:
                self._list.setCurrentRow(i)
                return
        item = QListWidgetItem(path.name)
        item.setData(Qt.UserRole, path)
        item.setToolTip(str(path))
        self._list.addItem(item)
        self._list.setCurrentItem(item)

    def current_path(self):
        item = self._list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self._title.setText(translate("Recent datasets", self._language))

    def _on_current_changed(self, current, _previous):
        if current is not None:
            self.file_activated.emit(current.data(Qt.UserRole))
