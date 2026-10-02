"""Tests for the Peaks curation workbench (manual intervention front-end)."""
from qtpy.QtCore import Qt

from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.views.peaks_view import PeaksView


def _sample_list():
    return PeakList([
        Peak(1, 69.0, 69.0, 9000, 9000, 0.02, 3450, 120, formula="Ga",
             ion_label="Ga+", confidence="A", mass_error_ppm=5.0, status="assigned"),
        Peak(2, 50.0, 50.0, 30, 30, 0.03, 1666, 4, status="unassigned"),
        Peak(3, 28.0, 28.0, 80, 80, 0.02, 1400, 6, status="ambiguous"),
    ])


class TestPeaksWorkbench:
    def test_full_columns(self):
        view = PeaksView()
        assert view.peak_table.columnCount() == 9

    def test_load_peak_list_fills_rows(self):
        view = PeaksView()
        view.load_peak_list(_sample_list())
        assert view.peak_table.rowCount() == 3
        # m/z column shows the masses
        cell = view.peak_table.item(0, 0).text()
        assert cell.startswith("69") or cell.startswith("28") or cell.startswith("50")

    def test_numeric_columns_are_right_aligned_and_status_is_compact(self):
        view = PeaksView()
        view.load_peak_list(_sample_list())

        for column in (0, 4, 5, 6):
            assert view.peak_table.item(0, column).textAlignment() & Qt.AlignRight
        assert view.peak_table.item(0, 7).background().style() != Qt.NoBrush
        assert view.peak_table.item(0, 0).background().style() == Qt.NoBrush

    def test_current_peak_id_tracks_selection(self):
        view = PeaksView()
        view.load_peak_list(_sample_list())
        view.peak_table.selectRow(0)
        assert view.current_peak_id() in (1, 2, 3)

    def test_assign_formula_signal_carries_id_and_text(self):
        view = PeaksView()
        view.load_peak_list(_sample_list())
        view.peak_table.selectRow(0)
        got = []
        view.assign_formula_requested.connect(lambda pid, f: got.append((pid, f)))
        view._formula_edit.setText("GaO")
        view._assign_btn.click()
        assert len(got) == 1 and got[0][1] == "GaO"

    def test_add_peak_signal(self):
        view = PeaksView()
        view.load_peak_list(_sample_list())
        got = []
        view.add_peak_requested.connect(lambda m: got.append(m))
        view._add_mz_edit.setText("115.0")
        view._add_btn.click()
        assert got == [115.0]

    def test_actions_are_disabled_until_their_prerequisites_exist(self):
        view = PeaksView()
        assert not view._add_btn.isEnabled()
        assert not view._assign_btn.isEnabled()

        view.load_peak_list(_sample_list())
        assert not view._add_btn.isEnabled()
        view._add_mz_edit.setText("115.0")
        assert view._add_btn.isEnabled()
        assert not view._assign_btn.isEnabled()

        view.peak_table.selectRow(0)
        assert not view._assign_btn.isEnabled()
        view._formula_edit.setText("C2H3O")
        assert view._assign_btn.isEnabled()

    def test_delete_and_flag_signals(self):
        view = PeaksView()
        view.load_peak_list(_sample_list())
        view.peak_table.selectRow(1)
        deleted, flagged = [], []
        view.delete_requested.connect(lambda pid: deleted.append(pid))
        view.flag_requested.connect(lambda pid: flagged.append(pid))
        view._delete_btn.click()
        view.peak_table.selectRow(0)
        view._flag_btn.click()
        assert len(deleted) == 1 and len(flagged) == 1

    def test_mapping_depth_and_volume_buttons_emit_actions(self):
        view = PeaksView()
        seen = []
        view.mapping_requested.connect(lambda: seen.append("map"))
        view.depth_requested.connect(lambda: seen.append("depth"))
        view.volume_requested.connect(lambda: seen.append("volume"))
        for button in (view.map_button, view.depth_button, view.volume_button):
            button.setEnabled(True)

        view.map_button.click()
        view.depth_button.click()
        view.volume_button.click()

        assert seen == ["map", "depth", "volume"]

    def test_chinese_headers_translate(self):
        view = PeaksView()
        view.set_language("zh_CN")
        headers = [
            view.peak_table.horizontalHeaderItem(i).text()
            for i in range(view.peak_table.columnCount())
        ]
        # at least the Status/Formula headers are localized (differ from English)
        assert "状态" in headers or "化学式" in headers
