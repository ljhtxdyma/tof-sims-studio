"""Tests for the Platform / plugin dashboard widget."""
from tof_sims_studio.platform.capabilities import default_platform_capabilities
from tof_sims_studio.ui.platform_dashboard import PlatformDashboardWidget


class TestPlatformDashboard:
    def test_builds_without_data(self):
        widget = PlatformDashboardWidget()
        assert widget is not None
        # Matrix table exists and starts empty (0 data rows).
        assert widget._capability_table.rowCount() == 0

    def test_set_capabilities_populates_matrix(self):
        widget = PlatformDashboardWidget()
        caps = default_platform_capabilities()
        widget.set_capabilities(caps)
        # One row per capability; default registry has 8.
        assert widget._capability_table.rowCount() == len(caps) == 8

    def test_each_status_text_is_present_in_some_row(self):
        widget = PlatformDashboardWidget()
        widget.set_capabilities(default_platform_capabilities())
        status_texts = {
            widget._capability_table.item(row, 2).text()
            for row in range(widget._capability_table.rowCount())
        }
        # The default registry contains all three statuses across its 8 entries:
        # verified (ingest/qc/calibration/depth/export), candidate (annotation/
        # multivariate/plugins). "planned" is not in the default set but the
        # mapping must still cover it when present -- tested separately below.
        assert "Verified" in status_texts
        assert "Candidate" in status_texts

    def test_status_items_carry_color(self):
        widget = PlatformDashboardWidget()
        widget.set_capabilities(default_platform_capabilities())
        # Each status cell has a non-default foreground color (color is
        # reinforcement; the status word is always the cell text -- never
        # color-only).
        for row in range(widget._capability_table.rowCount()):
            item = widget._capability_table.item(row, 2)
            color = item.foreground().color().name().lower()
            assert color != "#000000", f"row {row} status has no color"
            # And the text is still present (accessibility: not color-only).
            assert item.text() in {"Verified", "Candidate", "Planned"}

    def test_planned_status_uses_gray(self):
        # The default registry has no "planned" entries, so exercise that
        # branch with a synthetic capability to cover the gray-chip render.
        from tof_sims_studio.platform.capabilities import PlatformCapability

        cap = PlatformCapability(
            capability_id="test.planned",
            stage="99_test",
            title="Planned stub",
            owner_module="none",
            status="planned",
            ui_surface="",
            automation="",
            extension_points=(),
            validation_refs=(),
        )
        widget = PlatformDashboardWidget()
        widget.set_capabilities((cap,))
        item = widget._capability_table.item(0, 2)
        assert item.text() == "Planned"
        assert item.foreground().color().name().lower() == "#6b7280"

    def test_selecting_capability_shows_evidence(self):
        widget = PlatformDashboardWidget()
        caps = default_platform_capabilities()
        widget.set_capabilities(caps)
        # Initially empty.
        assert widget._evidence_label.text() == ""
        # Select row 0 (ingest.phi_raw).
        widget._capability_table.selectRow(0)
        # The label now mentions extension points and validation refs of cap 0.
        text = widget._evidence_label.text()
        assert caps[0].extension_points[0] in text
        assert caps[0].validation_refs[0] in text

    def test_plugin_table_starts_with_placeholder(self):
        widget = PlatformDashboardWidget()
        # No report yet -> exactly one placeholder row.
        assert widget._plugin_table.rowCount() == 1
        assert "Refresh" in widget._plugin_table.item(0, 0).text()

    def test_set_plugin_report_populates_rows(self):
        widget = PlatformDashboardWidget()
        report = [
            {
                "plugin_id": "format.pyimzml",
                "available": True,
                "version": "1.5.5",
                "adapter": "PyImzMLAdapter",
                "capabilities": ["format.read.imzml"],
            },
            {
                "plugin_id": "r.cardinal",
                "available": False,
                "version": "",
                "adapter": "RBioconductorAdapter",
                "capabilities": ["r.package_probe"],
            },
        ]
        widget.set_plugin_report(report)
        assert widget._plugin_table.rowCount() == 2
        assert widget._plugin_table.item(0, 0).text() == "format.pyimzml"
        assert widget._plugin_table.item(1, 0).text() == "r.cardinal"

    def test_refresh_button_emits_signal(self):
        widget = PlatformDashboardWidget()
        seen: list[bool] = []
        widget.refresh_requested.connect(lambda: seen.append(True))
        widget._refresh_button.click()
        assert seen == [True]

    def test_plugin_summary_helper(self):
        widget = PlatformDashboardWidget()
        report = [
            {"plugin_id": "a", "available": True, "version": "1",
             "adapter": "X", "capabilities": []},
            {"plugin_id": "b", "available": False, "version": "",
             "adapter": "Y", "capabilities": []},
        ]
        widget.set_plugin_report(report)
        assert widget.plugin_summary() == (1, 2)

    def test_retranslate_to_chinese(self):
        widget = PlatformDashboardWidget()
        widget.set_capabilities(default_platform_capabilities())
        widget.set_plugin_report([
            {"plugin_id": "a", "available": True, "version": "1",
             "adapter": "X", "capabilities": []},
        ])
        widget.retranslate_ui("zh_CN")
        # Title translated.
        assert widget._title_label.text() == "能力矩阵"
        # Headers translated (every column, including Title which has its own key).
        assert widget._capability_table.horizontalHeaderItem(0).text() == "阶段"
        assert widget._capability_table.horizontalHeaderItem(1).text() == "标题"
        assert widget._capability_table.horizontalHeaderItem(2).text() == "状态"
        assert widget._plugin_table.horizontalHeaderItem(0).text() == "插件"
        # Refresh button translated.
        assert widget._refresh_button.text() == "刷新"
        # Status cell text translated.
        statuses = {widget._capability_table.item(r, 2).text()
                    for r in range(widget._capability_table.rowCount())}
        assert "已验证" in statuses
        # Reverse.
        widget.retranslate_ui("en")
        assert widget._title_label.text() == "Capability Matrix"
        assert widget._refresh_button.text() == "Refresh"


class TestMainWindowIntegration:
    def test_platform_view_exists(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        # Platform remains registered, but is an auxiliary menu destination.
        assert "platform" in window._views
        assert window._platform_dashboard is not None
        assert window._platform_dashboard._capability_table.rowCount() == 8
        assert "platform" not in window._view_bar._view_buttons
        assert window._view_actions["platform"].text() == "System"

    def test_selecting_platform_view_switches_stack(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        window._show_main_view("platform")
        assert window._view_stack.currentWidget() is window._views["platform"]

    def test_platform_view_translates(self):
        from tof_sims_studio.ui.main_window import MainWindow

        window = MainWindow()
        window.set_language("zh_CN")
        assert window._view_actions["platform"].text() == "系统"
        # Dashboard contents translate too.
        statuses = {window._platform_dashboard._capability_table.item(r, 2).text()
                    for r in range(window._platform_dashboard._capability_table.rowCount())}
        assert "已验证" in statuses
        assert window._platform_dashboard._refresh_button.text() == "刷新"
        window.set_language("en")
        assert window._view_actions["platform"].text() == "System"
