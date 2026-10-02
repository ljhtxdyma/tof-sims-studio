from qtpy.QtCore import Qt

from tof_sims_studio.ui.view_command_bar import ViewCommandBar


class TestViewCommandBar:
    def test_emits_view_selected(self):
        bar = ViewCommandBar()
        received = []
        bar.view_selected.connect(received.append)
        bar._view_buttons["images"].click()
        assert received == ["images"]

    def test_set_active_view_marks_one_button_checked(self):
        bar = ViewCommandBar()
        bar.set_active_view("peaks")
        assert bar._view_buttons["peaks"].isChecked()
        assert not bar._view_buttons["spectrum"].isChecked()

    def test_tool_button_emits_tool_triggered(self):
        bar = ViewCommandBar()
        received = []
        bar.tool_triggered.connect(received.append)
        bar._tool_buttons["auto"].click()
        assert received == ["auto"]

    def test_has_two_primary_actions_and_six_daily_science_views(self):
        bar = ViewCommandBar()
        assert set(bar.view_keys) == {
            "spectrum", "images", "profiles", "volume", "peaks", "qc",
        }
        assert set(bar.tool_keys) == {"open", "auto"}

    def test_system_is_not_presented_as_a_daily_result_workspace(self):
        bar = ViewCommandBar()

        assert "platform" not in bar.view_keys
        assert "platform" not in bar._view_buttons

    def test_auxiliary_workspace_does_not_highlight_an_unrelated_result_view(self):
        bar = ViewCommandBar()
        bar.set_active_view("peaks")

        bar.set_active_view("platform")

        assert not any(button.isChecked() for button in bar._view_buttons.values())

    def test_navigation_is_icon_over_text_in_tofdr_toolbar_style(self):
        bar = ViewCommandBar()
        for button in bar._view_buttons.values():
            assert button.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
            assert not button.icon().isNull()
            assert button.text()
            assert button.toolTip()
        for button in bar._tool_buttons.values():
            assert button.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
            assert not button.icon().isNull()
            assert button.text()
            assert button.toolTip()

    def test_accessible_names_follow_language_switch(self):
        bar = ViewCommandBar()

        bar.set_language("zh_CN")

        button = bar._tool_buttons["open"]
        assert button.accessibleName() == button.text() == "打开"
        assert button.accessibleDescription() == button.toolTip()
