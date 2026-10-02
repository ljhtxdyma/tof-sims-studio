"""Project explorer sidebar for file/dataset browsing."""
from __future__ import annotations

from pathlib import Path
from qtpy.QtCore import QDir, QModelIndex, Signal
from qtpy.QtWidgets import (
    QFileSystemModel,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QSizePolicy,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from tof_sims_studio.ui.i18n import normalize_language, translate


class ProjectExplorer(QWidget):
    """Left sidebar panel for browsing files and datasets."""

    file_selected = Signal(Path)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._language = "en"
        self._fs_model = self._create_file_model()

        self._tree = QTreeView()
        self._tree.setObjectName("ProjectTree")
        self._tree.setModel(self._fs_model)
        self._tree.setHeaderHidden(True)
        self._tree.setColumnHidden(1, True)
        self._tree.setColumnHidden(2, True)
        self._tree.setColumnHidden(3, True)
        self._tree.setColumnWidth(0, 135)
        self._tree.doubleClicked.connect(self._on_double_click)
        self._tree.selectionModel().currentChanged.connect(
            lambda _current, _previous: self._update_open_state()
        )

        self._open_btn = QPushButton()
        self._open_btn.setObjectName("SecondaryCommandButton")
        self._open_btn.setMinimumHeight(30)
        self._open_btn.setMaximumWidth(112)
        self._open_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._open_btn.clicked.connect(self._on_open_clicked)
        self._open_btn.setEnabled(False)
        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("SecondaryCommandButton")
        self._refresh_btn.setMinimumHeight(30)
        self._refresh_btn.setMaximumWidth(84)
        self._refresh_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._refresh_btn.clicked.connect(self._on_refresh)

        self._header = QLabel()
        self._header.setObjectName("PanelEyebrow")
        self._subheader = QLabel()
        self._subheader.setObjectName("PanelSubtitle")
        self._subheader.setWordWrap(True)

        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(6)
        btn_layout.addWidget(self._open_btn)
        btn_layout.addWidget(self._refresh_btn)
        btn_layout.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(7)
        layout.addWidget(self._header)
        layout.addWidget(self._subheader)
        layout.addLayout(btn_layout)
        layout.addWidget(self._tree)
        self.setLayout(layout)

        self.setMinimumWidth(160)
        self.setMaximumWidth(190)
        self.retranslate_ui()

    def model(self) -> QFileSystemModel:
        return self._fs_model

    def _create_file_model(self) -> QFileSystemModel:
        model = QFileSystemModel(self)
        model.setFilter(QDir.Files | QDir.Dirs | QDir.NoDotAndDotDot)
        model.setNameFilters(["*.raw", "*.imzML", "*.h5", "*.hdf5", "*.npz"])
        model.setNameFilterDisables(False)
        return model

    @property
    def tree_view(self) -> QTreeView:
        return self._tree

    def set_root_path(self, path: Path) -> None:
        path = Path(path).resolve()
        self._fs_model.setRootPath(str(path))
        self._tree.setRootIndex(self._fs_model.index(str(path)))
        # Changing the visible root does not clear QFileSystemModel's current
        # index. An old, now-hidden selection must not remain an open command.
        self._tree.clearSelection()
        self._tree.setCurrentIndex(QModelIndex())
        self._update_open_state()

    def set_language(self, language: str) -> None:
        self._language = normalize_language(language)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._header.setText(self._tr("PROJECT"))
        self._subheader.setText(self._tr("Samples, RAW data, and result packages"))
        self._open_btn.setText(self._tr("Open selected"))
        open_tip = self._tr("Open the selected data file")
        self._open_btn.setToolTip(open_tip)
        self._open_btn.setAccessibleName(self._open_btn.text())
        self._open_btn.setAccessibleDescription(open_tip)
        self._refresh_btn.setText(self._tr("Refresh"))
        refresh_tip = self._tr("Refresh data browser")
        self._refresh_btn.setToolTip(refresh_tip)
        self._refresh_btn.setAccessibleName(self._refresh_btn.text())
        self._refresh_btn.setAccessibleDescription(refresh_tip)

    def _on_double_click(self, index: QModelIndex) -> None:
        file_path = self._path_in_current_root(index)
        if file_path is not None and file_path.is_file():
            self.file_selected.emit(file_path)

    def _on_open_clicked(self) -> None:
        path = self._path_in_current_root(self._tree.currentIndex())
        if path is not None and path.is_file():
            self.file_selected.emit(path)

    def _update_open_state(self) -> None:
        path = self._path_in_current_root(self._tree.currentIndex())
        self._open_btn.setEnabled(bool(path and path.is_file()))

    def _path_in_current_root(self, index: QModelIndex) -> Path | None:
        """Reject stale or hidden indexes belonging to a different project."""
        if not index.isValid() or index.model() is not self._fs_model:
            return None
        root_index = self._tree.rootIndex()
        ancestor = index
        while ancestor.isValid():
            if ancestor == root_index:
                return Path(self._fs_model.filePath(index))
            ancestor = ancestor.parent()
        return None

    def _on_refresh(self) -> None:
        # QFileSystemModel has no refresh() API. A new model drops its cached
        # directory listing while preserving the user's folder and selection.
        previous_model = self._fs_model
        previous_selection = self._tree.selectionModel()
        root_path = previous_model.rootPath()
        selected_path = self._path_in_current_root(self._tree.currentIndex())
        self._fs_model = self._create_file_model()
        self._tree.setModel(self._fs_model)
        for column in (1, 2, 3):
            self._tree.setColumnHidden(column, True)
        self._tree.setColumnWidth(0, 135)
        self._tree.selectionModel().currentChanged.connect(
            lambda _current, _previous: self._update_open_state()
        )
        self._tree.setRootIndex(self._fs_model.setRootPath(root_path))
        if selected_path:
            self._tree.setCurrentIndex(self._fs_model.index(str(selected_path)))
        self._update_open_state()
        previous_selection.deleteLater()
        previous_model.deleteLater()

    def _tr(self, text: str) -> str:
        return translate(text, self._language)
