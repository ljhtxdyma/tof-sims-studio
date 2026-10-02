from pathlib import Path

from tof_sims_studio.ui.file_list_panel import FileListPanel


class TestFileListPanel:
    def test_add_file_is_idempotent(self):
        panel = FileListPanel()
        panel.add_file(Path("a.raw"))
        panel.add_file(Path("a.raw"))
        assert panel._list.count() == 1

    def test_activating_item_emits_path(self):
        panel = FileListPanel()
        got = []
        panel.file_activated.connect(got.append)
        panel.add_file(Path("a.raw"))
        panel.add_file(Path("b.raw"))
        panel._list.setCurrentRow(1)
        assert got[-1] == Path("b.raw")

    def test_current_path(self):
        panel = FileListPanel()
        panel.add_file(Path("a.raw"))
        assert panel.current_path() == Path("a.raw")
