"""Regression tests for the streamlined main-window command surfaces."""
from __future__ import annotations

from unittest.mock import Mock

import pytest
from qtpy.QtCore import Qt
from qtpy.QtTest import QTest
from qtpy.QtWidgets import QToolBar

from tof_sims_studio.ui.main_window import MainWindow


def test_main_window_exposes_only_five_focused_top_level_menus():
    window = MainWindow()

    menu_titles = [action.text() for action in window.menuBar().actions()]

    assert menu_titles == ["File", "Analyze", "View", "Tools", "Help"]


def test_main_window_has_no_legacy_duplicate_toolbar():
    window = MainWindow()

    assert window.findChildren(QToolBar) == []


def test_each_dispatchable_registry_action_calls_its_handler_once(monkeypatch):
    window = MainWindow()
    registered_keys = set(window._ui_actions)
    handler_keys = set(window._ui_action_handlers)

    assert handler_keys
    assert handler_keys <= registered_keys
    assert registered_keys - handler_keys == {
        "workspace_sidebar",
        "run_console",
        "language_en",
        "language_zh",
    }

    for key in sorted(handler_keys):
        action = window._ui_actions[key]
        handler = Mock(name=f"handler_{key}")
        monkeypatch.setitem(window._ui_action_handlers, key, handler)
        action.setEnabled(True)

        action.trigger()

        handler.assert_called_once_with()


def test_primary_buttons_delegate_to_the_same_canonical_actions(monkeypatch, qapp):
    window = MainWindow()
    window.show()
    qapp.processEvents()

    for key in ("open", "auto"):
        action = window._ui_actions[key]
        button = window._view_bar._tool_buttons[key]
        handler = Mock(name=f"handler_{key}")
        action_emissions: list[bool] = []
        monkeypatch.setitem(window._ui_action_handlers, key, handler)
        action.triggered.connect(
            lambda checked=False, emissions=action_emissions: emissions.append(
                bool(checked)
            )
        )
        action.setEnabled(True)

        QTest.mouseClick(button, Qt.LeftButton)
        qapp.processEvents()

        assert action_emissions == [False]
        handler.assert_called_once_with()


def test_context_buttons_reuse_the_same_canonical_actions():
    window = MainWindow()
    bar = window._context_bar

    all_context_keys: set[str] = set()
    for view_key in bar.context_keys:
        context_keys = bar.action_keys_for(view_key)
        if view_key == "qc":
            assert context_keys == ()
            continue
        assert context_keys
        all_context_keys.update(context_keys)
        for key in context_keys:
            button = bar.button_for(key)
            assert button is not None
            assert button.defaultAction() is window._ui_actions[key]

    assert {
        "plot_reset",
        "plot_fit_y",
        "spectrum_log",
        "go_to_mass",
    } <= all_context_keys


def test_context_button_click_dispatches_exactly_once(monkeypatch, qapp):
    window = MainWindow()
    window.resize(1800, 700)
    window.show()
    window._context_bar.set_context("spectrum")
    qapp.processEvents()

    key = "peak_search"
    action = window._ui_actions[key]
    button = window._context_bar.button_for(key)
    handler = Mock(name="context_peak_search")
    emissions: list[bool] = []
    monkeypatch.setitem(window._ui_action_handlers, key, handler)
    action.triggered.connect(lambda checked=False: emissions.append(bool(checked)))
    action.setEnabled(True)

    assert button is not None and button.isVisibleTo(window._context_bar)
    QTest.mouseClick(button, Qt.LeftButton)
    qapp.processEvents()

    assert emissions == [False]
    handler.assert_called_once_with()


def test_context_more_menu_reuses_action_and_dispatches_once(monkeypatch, qapp):
    window = MainWindow()
    window.resize(1040, 600)
    window.show()
    window._context_bar.set_context("spectrum")
    qapp.processEvents()

    overflow = window._context_bar.overflow_action_keys
    assert overflow
    key = overflow[0]
    action = window._ui_actions[key]
    menu_action = window._context_bar._more_menu.actions()[0]
    handler = Mock(name=f"overflow_{key}")
    monkeypatch.setitem(window._ui_action_handlers, key, handler)
    action.setEnabled(True)

    assert menu_action is action
    menu_action.trigger()

    handler.assert_called_once_with()


def test_context_button_tracks_canonical_enabled_text_and_accessibility(qapp):
    window = MainWindow()
    key = "mass_calculator"
    action = window._ui_actions[key]
    button = window._context_bar.button_for(key)
    assert button is not None

    action.setEnabled(False)
    action.setText("Formula Mass")
    action.setToolTip("Calculate an exact formula mass")
    qapp.processEvents()

    assert not button.isEnabled()
    assert button.text() == "Formula Mass"
    assert button.accessibleName() == "Formula Mass"
    assert button.accessibleDescription() == "Calculate an exact formula mass"


def test_canonical_log_action_is_the_single_source_of_plot_scale_state():
    window = MainWindow()
    action = window._ui_actions["spectrum_log"]
    button = window._context_bar.button_for("spectrum_log")

    assert action.isCheckable() and not action.isChecked()
    assert button is not None and not button.isChecked()
    assert window.spectrum_panel.ax.get_yscale() == "linear"
    window._spec_mass_axis = [0.0, 1.0]
    window._spec_intensity = [1.0, 2.0]
    window.spectrum_panel.plot_spectrum(
        window._spec_mass_axis, window._spec_intensity
    )
    window._update_action_states()
    assert action.isEnabled()

    action.trigger()
    assert action.isChecked()
    assert button.isChecked()
    assert window.spectrum_panel.ax.get_yscale() == "log"

    action.trigger()
    assert not action.isChecked()
    assert not button.isChecked()
    assert window.spectrum_panel.ax.get_yscale() == "linear"


def test_profile_data_does_not_enable_the_main_spectrum_log_action():
    window = MainWindow()
    window._depth_panel.plot_spectrum([0.0, 1.0], [1.0, 2.0])
    window._show_main_view("profiles")

    window._update_action_states()

    assert not window._ui_actions["spectrum_log"].isEnabled()


def test_basic_plot_navigation_has_no_persistent_mode_actions():
    window = MainWindow()
    removed_mode_keys = {
        "plot_select",
        "plot_zoom_x",
        "plot_zoom_y",
        "plot_zoom_box",
        "plot_pan",
    }

    assert removed_mode_keys.isdisjoint(window._ui_actions)
    assert not hasattr(window, "_plot_interaction_group")
    assert not hasattr(window._context_bar, "_gesture_hint")
    assert "wheel zooms XY" in window._context_bar._title.toolTip()
    assert "Ctrl+left-drag selects a peak range" in window._context_bar._title.toolTip()


@pytest.mark.parametrize("language", ["en", "zh_CN"])
def test_narrow_spectrum_bar_keeps_direct_plot_actions_visible(qapp, language):
    window = MainWindow(language=language)
    window.resize(1040, 600)
    window.show()
    window._context_bar.set_context("spectrum")
    qapp.processEvents()

    must_remain_visible = {
        "plot_reset",
        "plot_fit_y",
        "spectrum_log",
    }
    visible = window._context_bar.visible_action_keys
    overflow = window._context_bar.overflow_action_keys
    assert must_remain_visible <= set(visible)
    expected = window._context_bar.action_keys_for("spectrum")
    assert visible + overflow == expected
    assert set(visible).isdisjoint(overflow)
    assert not hasattr(window._context_bar, "_gesture_hint")
    assert window._context_bar._title.toolTip()
    if "peak_search" in visible:
        assert visible.index("peak_search") > max(
            visible.index(key) for key in must_remain_visible
        )

def test_data_dependent_analysis_and_export_actions_start_disabled():
    window = MainWindow()

    assert window.controller.dataset is None
    data_dependent_keys = {
        "tic_normalize",
        "mass_filter",
        "roi_crop",
        "peak_search",
        "compound_id",
        "isotopes",
        "mass_calibration",
        "pca",
        "kmeans",
        "mcr",
        "rgb_overlay",
        "image_math",
        "topographic_strip",
        "linescan",
        "clear_layers",
        "clear_spectrum",
        "export_image",
        "export_spectrum",
        "plot_reset",
        "plot_fit_y",
        "go_to_mass",
    }

    assert all(not window._ui_actions[key].isEnabled() for key in data_dependent_keys)
    # These commands obtain their own input or do not require loaded data.
    assert window._ui_actions["open"].isEnabled()
    assert window._ui_actions["auto"].isEnabled()
    assert window._ui_actions["mass_calculator"].isEnabled()


def test_command_bar_uses_distinct_icons_and_icon_over_text_navigation():
    window = MainWindow()
    bar = window._view_bar

    assert bar.tool_keys == ("open", "auto")
    primary_icons = [button.icon() for button in bar._tool_buttons.values()]
    assert all(not icon.isNull() for icon in primary_icons)
    assert len({icon.cacheKey() for icon in primary_icons}) == 2
    assert bar._tool_buttons["open"].property("variant") == "secondary"
    assert bar._tool_buttons["auto"].property("variant") == "primary"

    # Workflow order: confirm peaks/formulas first, then derived views
    # (imaging / profiling / 3D) consume the curated peak list.
    assert bar.view_keys == (
        "spectrum",
        "peaks",
        "images",
        "profiles",
        "volume",
        "qc",
    )
    # TOF-DR-style dense navigation: every view gets a DISTINCT semantic icon
    # above its one-word label (the old text-only design only existed because
    # the previous icons were generic and indistinguishable).
    view_icons = [button.icon() for button in bar._view_buttons.values()]
    assert all(not icon.isNull() for icon in view_icons)
    assert len({icon.cacheKey() for icon in view_icons}) == len(view_icons)
    assert all(
        button.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
        for button in (*bar._tool_buttons.values(), *bar._view_buttons.values())
    )

    for button in (*bar._tool_buttons.values(), *bar._view_buttons.values()):
        assert button.text().strip()
        assert button.toolTip().strip()
        assert button.accessibleName().strip()
        assert button.accessibleDescription().strip()
