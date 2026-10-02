"""Resilience checks for the compact main-window layout and fallback states."""
from __future__ import annotations

from itertools import combinations
from types import SimpleNamespace

import pytest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QPushButton, QToolButton

from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.ui.main_window import MainWindow


def _show_at(window: MainWindow, qapp, width: int, height: int) -> None:
    window.resize(width, height)
    window.show()
    qapp.processEvents()


@pytest.mark.parametrize("width,height", [(960, 600), (1400, 820)])
def test_results_inspector_is_a_single_full_height_right_column(
    qapp, width: int, height: int
) -> None:
    window = MainWindow()
    _show_at(window, qapp, width, height)

    window._publish_operation(
        OperationRecord.create(
            operation_key="mass_calibration",
            title="Mass Calibration",
            status="success",
            summary="Calibration applied",
            evidence_columns=("Formula", "Residual (ppm)"),
            evidence_rows=(("Si", 1.2),),
        ),
        reveal=True,  # layout contract is about the dock WHEN shown
    )
    qapp.processEvents()

    dock = window._props_dock
    assert window.dockWidgetArea(dock) == Qt.RightDockWidgetArea
    assert dock.isVisibleTo(window)
    assert window._sidebar_tabs.isHidden()
    assert window.centralWidget().geometry().right() < dock.geometry().left()
    assert dock.height() >= window._view_stack.height()
    assert window._view_stack.width() > dock.width()

    window._files_panel_action.setChecked(True)
    qapp.processEvents()

    assert dock.isHidden()
    assert window._sidebar_tabs.isVisibleTo(window)

    window._inspector_action.trigger()
    qapp.processEvents()

    assert dock.isVisibleTo(window)
    assert window._sidebar_tabs.isHidden()


@pytest.mark.parametrize("width,height", [(1040, 600), (1400, 820)])
@pytest.mark.parametrize("language", ["en", "zh_CN"])
def test_command_bar_buttons_stay_visible_without_overlap(
    qapp, width: int, height: int, language: str
) -> None:
    window = MainWindow(language=language)
    _show_at(window, qapp, width, height)

    bar = window._view_bar
    buttons = [
        *bar._tool_buttons.values(),
        *bar._view_buttons.values(),
    ]

    assert buttons
    assert all(button.isVisibleTo(bar) for button in buttons)
    for button in buttons:
        rect = button.geometry()
        assert rect.left() >= 0
        assert rect.top() >= 0
        assert rect.right() < bar.width()
        assert rect.bottom() < bar.height()

    for left, right in combinations(buttons, 2):
        assert not left.geometry().intersects(right.geometry()), (
            f"command buttons overlap: {left.text()!r} and {right.text()!r}"
        )
    assert max(button.geometry().right() for button in bar._tool_buttons.values()) < min(
        button.geometry().left() for button in bar._view_buttons.values()
    )


@pytest.mark.parametrize("width,height", [(1040, 600), (1400, 820)])
@pytest.mark.parametrize("language", ["en", "zh_CN"])
def test_context_actions_reflow_into_more_without_overlap(
    qapp, width: int, height: int, language: str
) -> None:
    window = MainWindow(language=language)
    _show_at(window, qapp, width, height)
    bar = window._context_bar

    for view_key in bar.context_keys:
        bar.set_context(view_key)
        qapp.processEvents()
        expected = bar.action_keys_for(view_key)
        visible = bar.visible_action_keys
        overflow = bar.overflow_action_keys

        assert visible + overflow == expected
        assert not set(visible).intersection(overflow)
        assert [action.data() for action in bar._more_menu.actions()] == list(overflow)
        assert bar._more_button.isVisibleTo(bar) == bool(overflow)

        visible_buttons = [bar.button_for(key) for key in visible]
        assert all(button is not None for button in visible_buttons)
        for button in visible_buttons:
            assert button.isVisibleTo(bar)
            rect = button.geometry()
            assert rect.left() >= 0
            assert rect.top() >= 0
            assert rect.right() < bar.width()
            assert rect.bottom() < bar.height()
            assert button.accessibleName().strip()
            assert button.accessibleDescription().strip()

        for left, right in combinations(visible_buttons, 2):
            assert not left.geometry().intersects(right.geometry()), (
                f"context buttons overlap in {language}/{view_key}: "
                f"{left.text()!r} and {right.text()!r}"
            )
        assert not hasattr(bar, "_gesture_hint")
        assert bar._title.toolTip()
        if view_key in {"spectrum", "profiles"}:
            assert "zoom" in bar._title.toolTip() or "缩放" in bar._title.toolTip()
        if overflow:
            more_rect = bar._more_button.geometry()
            assert more_rect.right() < bar.width()
            assert all(
                not button.geometry().intersects(more_rect)
                for button in visible_buttons
            )


@pytest.mark.parametrize("width,height", [(1040, 600), (1400, 820)])
def test_volume_view_reserves_most_width_for_canvas(
    qapp, width: int, height: int
) -> None:
    window = MainWindow()
    # Exercise the real fallback layout without constructing a GPU-backed viewer.
    window._napari_unavailable_reason = "OpenGL unavailable in layout test"
    _show_at(window, qapp, width, height)

    window._show_main_view("volume")
    qapp.processEvents()

    controls = window._volume_view.widget(0)
    canvas_host = window._volume_canvas_host
    assert controls.isVisibleTo(window)
    assert canvas_host.isVisibleTo(window)
    assert controls.width() <= 360
    assert canvas_host.width() > controls.width()
    assert canvas_host.width() > window._volume_view.width() / 2
    assert (
        window._volume_buttons["load"].geometry().top()
        > window._volume_render_combo.geometry().top()
    )


@pytest.mark.parametrize("language", ["en", "zh_CN"])
def test_visible_product_buttons_have_accessible_labels_in_each_view(
    qapp, language: str
) -> None:
    window = MainWindow(language=language)
    # Keep this an application-chrome audit: third-party napari controls are not
    # created, and the product's unavailable placeholder remains testable.
    window._napari_unavailable_reason = "OpenGL unavailable in accessibility test"
    _show_at(window, qapp, 1040, 600)

    failures: list[str] = []
    for view_key in window._views:
        window._show_main_view(view_key)
        qapp.processEvents()
        for button_type in (QToolButton, QPushButton):
            for button in window.findChildren(button_type):
                if not button.isVisibleTo(window):
                    continue
                # Qt may create private scroll/tab navigation buttons. They are
                # toolkit chrome rather than controls owned by this application.
                if button.objectName().startswith("qt_"):
                    continue
                missing: list[str] = []
                if not (button.text().strip() or button.toolTip().strip()):
                    missing.append("text/tooltip")
                if not button.accessibleName().strip():
                    missing.append("accessibleName")
                if not button.accessibleDescription().strip():
                    missing.append("accessibleDescription")
                if missing:
                    failures.append(
                        f"{language}/{view_key}: "
                        f"{type(button).__name__}({button.objectName()!r}, "
                        f"text={button.text()!r}) missing {', '.join(missing)}"
                    )

    assert not failures, "\n".join(failures)


def test_no_opengl_fallback_is_cached_and_keeps_image_views_usable(
    qapp, monkeypatch
) -> None:
    import tof_sims_studio.ui.napari_canvas as napari_module

    attempts = 0

    class FailingNapariCanvas:
        def __init__(self, _parent=None):
            nonlocal attempts
            attempts += 1
            raise RuntimeError("no OpenGL context")

    monkeypatch.setattr(napari_module, "NapariCanvas", FailingNapariCanvas)
    window = MainWindow()
    _show_at(window, qapp, 1040, 600)

    for view_key, host in (
        ("images", window._images_view),
        ("volume", window._volume_canvas_host),
        ("images", window._images_view),
    ):
        window._show_main_view(view_key)
        qapp.processEvents()
        assert window._view_stack.currentWidget() is window._views[view_key]
        assert host._placeholder.isVisibleTo(host)
        assert "unavailable" in host._placeholder.text().lower()

    assert attempts == 1
    assert window._napari_unavailable_reason == "no OpenGL context"
    assert window._viewer_failure_reported


def test_cycle_selector_hides_for_one_cycle_and_starts_cleanly_for_many(qapp) -> None:
    window = MainWindow()
    _show_at(window, qapp, 1040, 600)

    window._setup_cycle_slider(SimpleNamespace(n_cycles=4))
    qapp.processEvents()
    assert window._cycle_container is not None
    assert window._cycle_container.isVisibleTo(window)
    assert window._cycle_slider.minimum() == 0
    assert window._cycle_slider.maximum() == 3
    assert window._cycle_label.text() == "0"

    window._setup_cycle_slider(SimpleNamespace(n_cycles=1))
    qapp.processEvents()
    assert window._cycle_container.isHidden()

    window._setup_cycle_slider(SimpleNamespace(n_cycles=3))
    qapp.processEvents()
    assert window._cycle_container.isVisibleTo(window)
    assert window._cycle_slider.maximum() == 2
    assert window._cycle_label.text() == "0"


@pytest.mark.parametrize("language", ["en", "zh_CN"])
def test_visible_workspace_sidebar_keeps_all_tabs_in_bounds(qapp, language: str) -> None:
    window = MainWindow(language=language)
    _show_at(window, qapp, 1040, 600)

    window._set_files_panel_visible(True)
    qapp.processEvents()

    tab_bar = window._sidebar_tabs.tabBar()
    assert not tab_bar.usesScrollButtons()
    assert [window._sidebar_tabs.tabText(i) for i in range(3)] == (
        ["Project", "Recent", "Status"]
        if language == "en"
        else ["项目", "最近", "状态"]
    )
    assert all(tab_bar.tabRect(i).right() < tab_bar.width() for i in range(3))
    assert window._sidebar_tabs.width() <= 220
    assert window._view_stack.width() >= window._sidebar_tabs.width() * 3
