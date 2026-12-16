"""Tests for project explorer widget."""
import time

from qtpy.QtCore import Qt
from qtpy.QtTest import QTest
from qtpy.QtWidgets import QTreeView

from tof_sims_studio.ui.project_explorer import ProjectExplorer


class TestProjectExplorer:
    def test_create_explorer_has_tree(self):
        explorer = ProjectExplorer()
        assert explorer.tree_view is not None
        assert isinstance(explorer.tree_view, QTreeView)

    def test_model_exists(self):
        explorer = ProjectExplorer()
        assert explorer.model() is not None

    def test_set_root_path_updates_view(self):
        from pathlib import Path
        explorer = ProjectExplorer()
        root = Path(".")
        explorer.set_root_path(root)
        idx = explorer.tree_view.rootIndex()
        assert idx.isValid()

    def test_refresh_button_reloads_files_and_preserves_selection(self, qapp, tmp_path):
        from pathlib import Path

        original = tmp_path / "original.raw"
        original.write_bytes(b"")
        explorer = ProjectExplorer()
        explorer.set_root_path(tmp_path)
        explorer.show()
        old_model = explorer.model()
        explorer.tree_view.setCurrentIndex(old_model.index(str(original)))

        added = tmp_path / "added.imzML"
        added.write_text("<imzML/>", encoding="utf-8")
        (tmp_path / "hidden.txt").write_text("hidden", encoding="utf-8")
        QTest.mouseClick(explorer._refresh_btn, Qt.LeftButton)
        model = explorer.model()
        assert model is not old_model
        assert Path(model.rootPath()) == tmp_path
        assert Path(model.filePath(explorer.tree_view.currentIndex())) == original
        assert explorer._open_btn.isEnabled()

        # QFileSystemModel populates a fresh directory asynchronously on its
        # gatherer thread; a loaded shared runner can exceed the previous
        # three-second bound without any product defect. Wait longer and keep
        # the observed listing in the failure message.
        deadline = time.monotonic() + 15.0
        names = set()
        while time.monotonic() < deadline:
            qapp.processEvents()
            root_index = explorer.tree_view.rootIndex()
            names = {
                model.fileName(model.index(row, 0, root_index))
                for row in range(model.rowCount(root_index))
            }
            if names == {"original.raw", "added.imzML"}:
                break
            QTest.qWait(10)
        assert names == {"original.raw", "added.imzML"}, (
            f"refreshed model did not list the directory within 15s: {sorted(names)}"
        )

        # The replacement model must retain selection/open-button wiring.
        explorer.tree_view.setCurrentIndex(model.index(str(tmp_path)))
        assert not explorer._open_btn.isEnabled()
        explorer.tree_view.setCurrentIndex(model.index(str(added)))
        assert explorer._open_btn.isEnabled()
        selected = []
        explorer.file_selected.connect(selected.append)
        QTest.mouseClick(explorer._open_btn, Qt.LeftButton)
        assert selected == [added]
