import numpy as np
from qtpy.QtWidgets import QFrame, QLabel, QScrollArea, QToolButton, QWidget

from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.views.canvas_host_view import CanvasHostView
from tof_sims_studio.ui.views.peaks_view import PeaksView
from tof_sims_studio.ui.views.spectrum_view import SpectrumView


class TestSpectrumView:
    def test_exposes_spectrum_panel(self):
        view = SpectrumView()
        from tof_sims_studio.ui.spectrum_panel import SpectrumPanel

        assert isinstance(view.panel, SpectrumPanel)

    def test_plots_through_panel(self):
        view = SpectrumView()
        axis = np.linspace(0, 100, 50)
        view.panel.plot_spectrum(axis, np.ones_like(axis), title="t")
        assert view.panel._current_mass_axis is not None

    def test_guided_start_page_yields_to_plot_and_returns_after_clear(self):
        view = SpectrumView()
        assert view.showing_start_page
        assert view._start_page.objectName() == "SpectrumStartScroll"

        axis = np.linspace(0, 100, 50)
        view.panel.plot_spectrum(axis, np.ones_like(axis))
        assert not view.showing_start_page

        view.panel.clear_spectrum()
        assert view.showing_start_page

    def test_guided_start_page_is_bilingual(self):
        view = SpectrumView()
        view.set_language("zh_CN")

        title = view.findChild(QLabel, "StartTitle")
        status = view.findChild(QLabel, "StartStatus")
        assert title is not None
        assert title.text() == "从原始信号到可审计的科学结果"
        assert status is not None
        assert status.text() == "无数据 · 就绪"

    def test_start_page_offers_one_primary_open_action(self):
        view = SpectrumView()
        button = view.findChild(QToolButton, "StartPrimaryButton")
        assert button is not None

        seen: list[bool] = []
        view.open_requested.connect(lambda: seen.append(True))
        button.click()
        assert seen == [True]

    def test_start_page_primary_action_is_bilingual(self):
        view = SpectrumView()
        button = view.findChild(QToolButton, "StartPrimaryButton")
        hint = view.findChild(QLabel, "StartActionHint")
        assert button.text() == "Open a RAW file"

        view.set_language("zh_CN")
        assert button.text() == "打开 RAW 文件"
        assert hint is not None
        assert hint.text() == "或按 Ctrl+O"

    def test_start_page_flow_lists_five_numbered_stages(self):
        view = SpectrumView()
        rows = view.findChildren(QFrame, "WorkflowStepCard")
        assert len(rows) == 5

        numbers = [
            row.findChild(QLabel, "WorkflowStepNumber").text() for row in rows
        ]
        # Ordering is carried by the numbering, so it must survive a relayout.
        assert numbers == ["01", "02", "03", "04", "05"]

    def test_start_page_fills_the_workspace_without_overflowing(self):
        # The page is sized to cover the workspace rather than float as a small
        # island, but scaling it up must never push the last stages out of view.
        view = SpectrumView(show_toolbar=False)
        view.resize(1600, 739)
        view.show()
        try:
            scroll = view.findChild(QScrollArea, "SpectrumStartScroll")
            assert scroll is not None
            assert scroll.widget().sizeHint().height() <= scroll.viewport().height()

            panel = view.findChild(QWidget, "StartHeroPanel")
            assert panel is not None
            # Fills the width rather than sitting in a fixed-width column.
            assert panel.width() >= view.width() - 120
        finally:
            view.hide()

    def test_start_page_does_not_show_competing_step_numbers(self):
        # The retired info cards were numbered 01/02 while the flow above
        # already used 01-05, so the page showed two different "01" steps.
        view = SpectrumView()
        assert view.findChildren(QFrame, "StartInfoCard") == []
        assert view.findChildren(QLabel, "InfoCardEyebrow") == []


class TestPeaksView:
    def test_has_two_tables_with_headers(self):
        view = PeaksView()
        assert view.peak_table.columnCount() == 9
        assert view.candidate_table.columnCount() == 5

    def test_assign_button_emits(self):
        view = PeaksView()
        view.load_peak_list(PeakList([
            Peak(1, 69.0, 69.0, 10.0, 10.0, 0.02, 3450.0, 12.0)
        ]))
        view.peak_table.selectRow(0)
        view.set_candidate_assignment_available(True)
        got = []
        view.assign_requested.connect(lambda: got.append(True))
        view._assign_btn.click()
        assert got == [True]

    def test_candidate_columns_fit_real_content_without_eliding(self, qapp):
        """Regression: fixed (88,66,88,66) widths elided 'C2H3O+' in the Ion
        column and '-108.5' in ppm."""
        from qtpy.QtWidgets import QTableWidgetItem

        view = PeaksView()
        view.resize(1100, 700)
        view.show()
        view.candidate_table.setRowCount(1)
        for col, text in enumerate(("C27H45O2", "C2H3O2+", "59.04970", "-108.5", "B")):
            view.candidate_table.setItem(0, col, QTableWidgetItem(text))
        qapp.processEvents()

        header = view.candidate_table.horizontalHeader()
        metrics = view.candidate_table.fontMetrics()
        for col, text in ((0, "C27H45O2"), (1, "C2H3O2+"), (3, "-108.5")):
            assert header.sectionSize(col) >= metrics.horizontalAdvance(text)
        view.hide()


class TestCanvasHostView:
    def test_reparents_canvas(self):
        host = CanvasHostView(title="Images", ndisplay=2)
        assert host.ndisplay == 2
        placeholder = QLabel("canvas")
        host.take_canvas(placeholder)
        assert placeholder.parent() is not None
        host.release_canvas()


class TestSpectrumStartRecentFiles:
    def test_recent_files_render_as_clickable_shortcuts(self, tmp_path):
        view = SpectrumView()
        # Before any push the page must still say something rather than show a
        # bare gap where the shortcuts will land.
        assert view.findChild(QLabel, "StartRecentEmpty") is not None
        assert view.findChildren(QToolButton, "RecentFileCard") == []

        first = tmp_path / "016_Neg_5_T2.raw"
        second = tmp_path / "013_Neg_2_M1.raw"
        for path in (first, second):
            path.write_bytes(b"")
        view.set_recent_files([str(first), str(second)])

        cards = view.findChildren(QToolButton, "RecentFileCard")
        assert [card.text() for card in cards] == [first.name, second.name]

        opened: list[str] = []
        view.recent_file_requested.connect(opened.append)
        cards[1].click()
        assert opened == [str(second)]

    def test_recent_shortcuts_are_capped_and_replaced(self, tmp_path):
        view = SpectrumView()
        paths = []
        for index in range(7):
            path = tmp_path / f"sample_{index}.raw"
            path.write_bytes(b"")
            paths.append(str(path))

        view.set_recent_files(paths)
        assert len(view.findChildren(QToolButton, "RecentFileCard")) == 4

        # A second push must replace, not accumulate.
        view.set_recent_files(paths[:2])
        assert len(view.findChildren(QToolButton, "RecentFileCard")) == 2

        view.set_recent_files([])
        assert view.findChildren(QToolButton, "RecentFileCard") == []

    def test_recent_shortcuts_carry_accessibility_metadata(self, tmp_path):
        view = SpectrumView()
        path = tmp_path / "sample.raw"
        path.write_bytes(b"")
        view.set_recent_files([str(path)])

        card = view.findChildren(QToolButton, "RecentFileCard")[0]
        assert card.toolTip() == str(path)
        assert card.accessibleName() == path.name
        assert card.accessibleDescription() == str(path)
