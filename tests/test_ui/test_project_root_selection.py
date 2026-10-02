"""Project root changes cannot retain hidden commands from the old folder."""
from __future__ import annotations

from pathlib import Path

import pytest
from qtpy.QtCore import Qt
from qtpy.QtTest import QTest

from tof_sims_studio.ui.project_explorer import ProjectExplorer


def _projects(tmp_path: Path, second_name: str = "fresh.raw"):
    first = tmp_path / "project_a"
    second = tmp_path / "project_b"
    original = first / "original.raw"
    fresh = second / second_name
    original.parent.mkdir(parents=True)
    fresh.parent.mkdir(parents=True)
    original.write_bytes(b"")
    fresh.write_bytes(b"")
    return first, second, original, fresh


def _selected_first_project(qapp, tmp_path, second_name="fresh.raw"):
    first, second, original, fresh = _projects(tmp_path, second_name)
    explorer = ProjectExplorer()
    explorer.set_root_path(first)
    explorer.show()
    explorer.tree_view.setCurrentIndex(explorer.model().index(str(original)))
    qapp.processEvents()
    assert explorer._open_btn.isEnabled()
    return explorer, second, original, fresh


def test_root_change_clears_current_selection_and_disables_open(qapp, tmp_path):
    explorer, second, _original, _fresh = _selected_first_project(qapp, tmp_path)
    opened = []
    explorer.file_selected.connect(opened.append)

    explorer.set_root_path(second)
    qapp.processEvents()
    QTest.mouseClick(explorer._open_btn, Qt.LeftButton)

    assert Path(explorer.model().rootPath()) == second
    assert not explorer.tree_view.currentIndex().isValid()
    assert explorer.tree_view.selectionModel().selectedIndexes() == []
    assert not explorer._open_btn.isEnabled()
    assert opened == []
    explorer.close()


@pytest.mark.parametrize("second_name", ["fresh.raw", "nested/fresh.imzML"])
def test_new_project_file_selection_enables_and_opens_that_file(
    qapp, tmp_path, second_name
):
    explorer, second, _original, fresh = _selected_first_project(
        qapp, tmp_path, second_name
    )
    opened = []
    explorer.file_selected.connect(opened.append)
    explorer.set_root_path(second)
    assert not explorer._open_btn.isEnabled()

    explorer.tree_view.setCurrentIndex(explorer.model().index(str(fresh)))
    qapp.processEvents()
    QTest.mouseClick(explorer._open_btn, Qt.LeftButton)

    assert explorer._open_btn.isEnabled()
    assert opened == [fresh]
    explorer.close()


def test_stale_old_project_indexes_cannot_open_hidden_files(qapp, tmp_path):
    explorer, second, original, _fresh = _selected_first_project(qapp, tmp_path)
    old_index = explorer.tree_view.currentIndex()
    opened = []
    explorer.file_selected.connect(opened.append)
    explorer.set_root_path(second)

    # A delayed activation or stale model selection must respect the new root,
    # even when QFileSystemModel still knows the old file's valid index.
    assert Path(explorer.model().filePath(old_index)) == original
    explorer._on_double_click(old_index)
    explorer.tree_view.setCurrentIndex(old_index)
    explorer._on_open_clicked()
    qapp.processEvents()

    assert not explorer._open_btn.isEnabled()
    assert opened == []
    explorer.close()


def test_refresh_after_root_change_does_not_restore_previous_selection(qapp, tmp_path):
    explorer, second, _original, fresh = _selected_first_project(qapp, tmp_path)
    opened = []
    explorer.file_selected.connect(opened.append)
    explorer.set_root_path(second)
    QTest.mouseClick(explorer._refresh_btn, Qt.LeftButton)
    qapp.processEvents()
    QTest.mouseClick(explorer._open_btn, Qt.LeftButton)

    assert not explorer.tree_view.currentIndex().isValid()
    assert not explorer._open_btn.isEnabled()
    assert opened == []

    explorer.tree_view.setCurrentIndex(explorer.model().index(str(fresh)))
    QTest.mouseClick(explorer._open_btn, Qt.LeftButton)
    assert opened == [fresh]
    explorer.close()


def test_refresh_preserves_valid_new_project_selection(qapp, tmp_path):
    explorer, second, _original, fresh = _selected_first_project(qapp, tmp_path)
    opened = []
    explorer.file_selected.connect(opened.append)
    explorer.set_root_path(second)
    explorer.tree_view.setCurrentIndex(explorer.model().index(str(fresh)))
    old_model = explorer.model()

    QTest.mouseClick(explorer._refresh_btn, Qt.LeftButton)
    qapp.processEvents()
    QTest.mouseClick(explorer._open_btn, Qt.LeftButton)

    assert explorer.model() is not old_model
    assert Path(explorer.model().rootPath()) == second
    assert Path(explorer.model().filePath(explorer.tree_view.currentIndex())) == fresh
    assert explorer._open_btn.isEnabled()
    assert opened == [fresh]
    explorer.close()
