"""Mouse-first regression contracts for spectrum navigation.

These tests intentionally dispatch real Matplotlib ``MouseEvent`` objects
through the canvas callback registry.  They describe the interaction visible
to a user and do not select a persistent pan/zoom tool before each gesture.
"""
from __future__ import annotations

import warnings

import numpy as np
import pytest
from matplotlib.backend_bases import KeyEvent, MouseButton, MouseEvent
from qtpy.QtCore import QPoint, Qt
from qtpy.QtTest import QTest

from tof_sims_studio.ui.spectrum_panel import SpectrumPanel


class _PixelDelta:
    def __init__(self, y_value: float):
        self._y_value = y_value

    def isNull(self) -> bool:  # noqa: N802 - mirrors QPoint API
        return self._y_value == 0.0

    def y(self) -> float:
        return self._y_value


class _PrecisionWheelEvent:
    def __init__(self, y_value: float):
        self._pixel_delta = _PixelDelta(y_value)

    def pixelDelta(self):  # noqa: N802 - mirrors QWheelEvent API
        return self._pixel_delta


def _show_log_spectrum(
    qapp,
    *,
    peak_selection_enabled: bool = True,
) -> SpectrumPanel:
    panel = SpectrumPanel(
        peak_selection_enabled=peak_selection_enabled,
        x_minimum=0.0,
    )
    panel.resize(900, 500)
    panel.show()
    qapp.processEvents()

    mass_axis = np.linspace(1.0, 200.0, 2_000)
    intensity = np.geomspace(1.0, 1_000_000.0, mass_axis.size)
    panel.set_log_scale(True)
    panel.plot_spectrum(mass_axis, intensity)
    panel.figure.canvas.draw()
    qapp.processEvents()
    return panel


def _emit_pixel(
    panel: SpectrumPanel,
    name: str,
    xpixel: float,
    ypixel: float,
    *,
    button=None,
    step: float = 0.0,
    key: str | None = None,
    modifiers=None,
    gui_event=None,
    buttons=None,
    dblclick: bool = False,
) -> MouseEvent:
    """Dispatch one backend event using display-space canvas coordinates."""
    panel.figure.canvas.draw()
    kwargs = {
        "button": button,
        "step": step,
        "key": key,
        "modifiers": modifiers,
        "guiEvent": gui_event,
        "dblclick": dblclick,
    }
    if name == "motion_notify_event":
        kwargs["buttons"] = buttons
    event = MouseEvent(
        name,
        panel.figure.canvas,
        float(xpixel),
        float(ypixel),
        **kwargs,
    )
    panel.figure.canvas.callbacks.process(name, event)
    return event


def _emit_data(
    panel: SpectrumPanel,
    name: str,
    xdata: float,
    ydata: float,
    **kwargs,
) -> MouseEvent:
    """Dispatch an event at a data-space position inside the plot area."""
    panel.figure.canvas.draw()
    xpixel, ypixel = panel.ax.transData.transform((xdata, ydata))
    event = _emit_pixel(panel, name, xpixel, ypixel, **kwargs)
    assert event.inaxes is panel.ax
    return event


def _emit_key(panel: SpectrumPanel, key: str) -> None:
    event = KeyEvent("key_press_event", panel.figure.canvas, key=key)
    panel.figure.canvas.callbacks.process("key_press_event", event)


def _drag_data(
    panel: SpectrumPanel,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    button=MouseButton.LEFT,
    key: str | None = None,
    modifiers=None,
) -> None:
    # Resolve both endpoints before dispatch.  A pan changes ``transData`` on
    # the motion event; recomputing the release pixel afterwards would no
    # longer describe one physical mouse drag.
    panel.figure.canvas.draw()
    start_pixel = tuple(map(float, panel.ax.transData.transform(start)))
    end_pixel = tuple(map(float, panel.ax.transData.transform(end)))
    _drag_pixels(
        panel,
        start_pixel,
        end_pixel,
        button=button,
        key=key,
        modifiers=modifiers,
    )


def _drag_pixels(
    panel: SpectrumPanel,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    button=MouseButton.LEFT,
    key: str | None = None,
    modifiers=None,
) -> None:
    _emit_pixel(
        panel,
        "button_press_event",
        *start,
        button=button,
        key=key,
        modifiers=modifiers,
    )
    _emit_pixel(
        panel,
        "motion_notify_event",
        *end,
        button=button,
        buttons=frozenset({button}),
        key=key,
        modifiers=modifiers,
    )
    _emit_pixel(
        panel,
        "button_release_event",
        *end,
        button=button,
        key=key,
        modifiers=modifiers,
    )
    panel.figure.canvas.draw()


def _limits(panel: SpectrumPanel) -> tuple[tuple[float, float], tuple[float, float]]:
    return tuple(map(float, panel.ax.get_xlim())), tuple(map(float, panel.ax.get_ylim()))


def _linear_span(limits) -> float:
    lower, upper = map(float, limits)
    return upper - lower


def _log_span(limits) -> float:
    lower, upper = map(float, limits)
    assert 0.0 < lower < upper
    return float(np.log10(upper) - np.log10(lower))


def _linear_fraction(value: float, limits: tuple[float, float]) -> float:
    return (float(value) - limits[0]) / _linear_span(limits)


def _log_fraction(value: float, limits: tuple[float, float]) -> float:
    return (np.log10(float(value)) - np.log10(limits[0])) / _log_span(limits)


def _axis_edge_point(
    panel: SpectrumPanel,
    axis: str,
    *,
    fraction: float = 0.5,
    offset: float = 8.0,
) -> tuple[float, float, float]:
    """Return a pixel in an axis-edge band and its data-space anchor."""
    panel.figure.canvas.draw()
    box = panel.ax.bbox
    inverse = panel.ax.transData.inverted()
    if axis == "x":
        xpixel = float(box.x0 + box.width * fraction)
        ypixel = float(box.y0 - offset)
        # MouseEvent stores physical pointer coordinates as integer pixels.
        anchor = float(inverse.transform((int(xpixel), box.y0))[0])
    elif axis == "y":
        xpixel = float(box.x0 - offset)
        ypixel = float(box.y0 + box.height * fraction)
        anchor = float(inverse.transform((box.x0, int(ypixel)))[1])
    else:
        raise ValueError(axis)
    return xpixel, ypixel, anchor


def test_left_drag_pans_both_axes_without_selecting_a_mode(qapp):
    panel = _show_log_spectrum(qapp)
    panel.zoom_at(0.5, center=(100.0, 1_000.0))
    panel.figure.canvas.draw()
    before_xlim, before_ylim = _limits(panel)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))

    _drag_data(panel, (100.0, 1_000.0), (110.0, 2_000.0))

    after_xlim, after_ylim = _limits(panel)
    assert after_xlim != pytest.approx(before_xlim)
    assert after_ylim != pytest.approx(before_ylim)
    assert _linear_span(after_xlim) == pytest.approx(_linear_span(before_xlim))
    assert _log_span(after_ylim) == pytest.approx(_log_span(before_ylim))
    assert selected == []


def test_mass_navigation_never_crosses_zero(qapp):
    panel = _show_log_spectrum(qapp)
    home_xlim, _home_ylim = panel.home_limits
    assert home_xlim is not None and home_xlim[0] == 0.0
    assert panel.ax.get_xlim()[0] == 0.0

    panel.zoom_at(0.3, center=(25.0, 1_000.0))
    panel.figure.canvas.draw()
    before_span = _linear_span(panel.ax.get_xlim())
    _drag_data(panel, (20.0, 1_000.0), (50.0, 2_000.0))
    assert panel.ax.get_xlim()[0] >= 0.0
    assert _linear_span(panel.ax.get_xlim()) == pytest.approx(before_span)

    for _ in range(8):
        xmin, xmax = map(float, panel.ax.get_xlim())
        _emit_data(
            panel,
            "scroll_event",
            xmin + 0.1 * (xmax - xmin),
            1_000.0,
            button="down",
            step=-1.0,
        )
    assert panel.ax.get_xlim()[0] == 0.0

    # Dragging the X-axis toward an impossible negative range clamps at zero
    # without changing the visible span.
    panel.zoom_at(0.25, center=(20.0, 1_000.0))
    panel.figure.canvas.draw()
    axis_span = _linear_span(panel.ax.get_xlim())
    x_start, y_start, _ = _axis_edge_point(panel, "x", fraction=0.45)
    x_end, y_end, _ = _axis_edge_point(panel, "x", fraction=0.85)
    _drag_pixels(panel, (x_start, y_start), (x_end, y_end))
    assert panel.ax.get_xlim()[0] == 0.0
    assert _linear_span(panel.ax.get_xlim()) == pytest.approx(axis_span)

    # A box released in the left-axis gutter uses the physical floor as its
    # clamped endpoint instead of creating a negative mass view.
    panel.reset_view()
    panel.figure.canvas.draw()
    box_start = tuple(map(float, panel.ax.transData.transform((40.0, 1_000.0))))
    box_end = (
        float(panel.ax.bbox.x0 - 8.0),
        float(panel.ax.transData.transform((0.0, 100.0))[1]),
    )
    _drag_pixels(panel, box_start, box_end, button=MouseButton.RIGHT)
    assert panel.ax.get_xlim()[0] == 0.0


def test_wheel_inside_plot_zooms_both_axes_at_pointer_without_mode_switch(qapp):
    panel = _show_log_spectrum(qapp)
    center_x, center_y = 70.0, 1_000.0
    before_xlim, before_ylim = _limits(panel)

    event = _emit_data(
        panel,
        "scroll_event",
        center_x,
        center_y,
        button="up",
        step=1.0,
    )

    after_xlim, after_ylim = _limits(panel)
    assert event.inaxes is panel.ax
    assert 0.0 < _linear_span(after_xlim) < _linear_span(before_xlim)
    assert 0.0 < _log_span(after_ylim) < _log_span(before_ylim)
    assert _linear_fraction(center_x, after_xlim) == pytest.approx(
        _linear_fraction(center_x, before_xlim)
    )
    assert _log_fraction(center_y, after_ylim) == pytest.approx(
        _log_fraction(center_y, before_ylim)
    )


@pytest.mark.parametrize(
    ("modifiers", "axis"),
    [
        (frozenset({"shift"}), "x"),
        (frozenset({"ctrl"}), "y"),
    ],
)
def test_qtagg_mouse_modifiers_limit_plot_wheel_to_one_axis(
    qapp,
    modifiers,
    axis: str,
):
    panel = _show_log_spectrum(qapp)
    before_xlim, before_ylim = _limits(panel)

    _emit_data(
        panel,
        "scroll_event",
        70.0,
        1_000.0,
        button="up",
        step=1.0,
        modifiers=modifiers,
    )

    after_xlim, after_ylim = _limits(panel)
    if axis == "x":
        assert _linear_span(after_xlim) < _linear_span(before_xlim)
        np.testing.assert_allclose(after_ylim, before_ylim, rtol=1e-12, atol=0.0)
    else:
        np.testing.assert_allclose(after_xlim, before_xlim, rtol=1e-12, atol=0.0)
        assert _log_span(after_ylim) < _log_span(before_ylim)


def test_real_qtagg_mouse_event_reports_ctrl_as_modifier(qapp):
    panel = _show_log_spectrum(qapp)
    captured: list[frozenset[str]] = []
    connection = panel.figure.canvas.mpl_connect(
        "button_press_event",
        lambda event: captured.append(event.modifiers),
    )
    bbox = panel.ax.bbox
    pixel_ratio = float(panel.figure.canvas.devicePixelRatioF())
    xpixel = float(bbox.x0 + bbox.width * 0.5)
    ypixel = float(bbox.y0 + bbox.height * 0.5)
    position = QPoint(
        round(xpixel / pixel_ratio),
        round(panel.figure.bbox.height / pixel_ratio - ypixel / pixel_ratio),
    )

    QTest.mouseClick(
        panel.figure.canvas,
        Qt.LeftButton,
        Qt.ControlModifier,
        position,
    )
    qapp.processEvents()
    panel.figure.canvas.mpl_disconnect(connection)

    assert captured and "ctrl" in captured[-1]


def test_precision_touchpad_pixel_delta_produces_smooth_zoom(qapp):
    panel = _show_log_spectrum(qapp)
    before_xlim, before_ylim = _limits(panel)

    _emit_data(
        panel,
        "scroll_event",
        70.0,
        1_000.0,
        step=15.0,
        gui_event=_PrecisionWheelEvent(15.0),
    )

    after_xlim, after_ylim = _limits(panel)
    expected_factor = 1.25 ** (-15.0 / 60.0)
    assert _linear_span(after_xlim) / _linear_span(before_xlim) == pytest.approx(
        expected_factor
    )
    assert _log_span(after_ylim) / _log_span(before_ylim) == pytest.approx(
        expected_factor
    )


@pytest.mark.parametrize("axis", ["x", "y"])
def test_wheel_over_axis_edge_zooms_only_that_axis(qapp, axis: str):
    panel = _show_log_spectrum(qapp)
    before_xlim, before_ylim = _limits(panel)
    xpixel, ypixel, anchor = _axis_edge_point(panel, axis)

    event = _emit_pixel(
        panel,
        "scroll_event",
        xpixel,
        ypixel,
        button="up",
        step=1.0,
    )

    after_xlim, after_ylim = _limits(panel)
    # Axis labels and tick bands are outside the Axes patch.  Keeping this
    # assertion prevents the regression test from accidentally exercising the
    # ordinary in-plot wheel path instead of the edge hit-testing path.
    assert event.inaxes is None
    if axis == "x":
        assert 0.0 < _linear_span(after_xlim) < _linear_span(before_xlim)
        np.testing.assert_allclose(after_ylim, before_ylim, rtol=1e-12, atol=0.0)
        assert _linear_fraction(anchor, after_xlim) == pytest.approx(
            _linear_fraction(anchor, before_xlim)
        )
    else:
        np.testing.assert_allclose(after_xlim, before_xlim, rtol=1e-12, atol=0.0)
        assert 0.0 < _log_span(after_ylim) < _log_span(before_ylim)
        assert _log_fraction(anchor, after_ylim) == pytest.approx(
            _log_fraction(anchor, before_ylim)
        )


@pytest.mark.parametrize("axis", ["x", "y"])
def test_wheel_directly_on_axis_spine_zooms_only_that_axis(qapp, axis: str):
    panel = _show_log_spectrum(qapp)
    before_xlim, before_ylim = _limits(panel)
    box = panel.ax.bbox
    if axis == "x":
        point = (float(box.x0 + box.width * 0.5), float(box.y0))
    else:
        point = (float(box.x0), float(box.y0 + box.height * 0.5))

    _emit_pixel(panel, "scroll_event", *point, button="up", step=1.0)

    after_xlim, after_ylim = _limits(panel)
    if axis == "x":
        assert _linear_span(after_xlim) < _linear_span(before_xlim)
        np.testing.assert_allclose(after_ylim, before_ylim, rtol=1e-12, atol=0.0)
    else:
        np.testing.assert_allclose(after_xlim, before_xlim, rtol=1e-12, atol=0.0)
        assert _log_span(after_ylim) < _log_span(before_ylim)


@pytest.mark.parametrize("axis", ["x", "y"])
def test_left_drag_over_axis_edge_pans_only_that_axis(qapp, axis: str):
    panel = _show_log_spectrum(qapp)
    panel.zoom_at(0.5, center=(100.0, 1_000.0))
    panel.figure.canvas.draw()
    before_xlim, before_ylim = _limits(panel)
    start_x, start_y, _anchor = _axis_edge_point(panel, axis, fraction=0.45)
    end_x, end_y, _ = _axis_edge_point(panel, axis, fraction=0.55)

    _drag_pixels(panel, (start_x, start_y), (end_x, end_y))

    after_xlim, after_ylim = _limits(panel)
    if axis == "x":
        assert after_xlim != pytest.approx(before_xlim)
        assert _linear_span(after_xlim) == pytest.approx(_linear_span(before_xlim))
        np.testing.assert_allclose(after_ylim, before_ylim, rtol=1e-12, atol=0.0)
    else:
        np.testing.assert_allclose(after_xlim, before_xlim, rtol=1e-12, atol=0.0)
        assert after_ylim != pytest.approx(before_ylim)
        assert _log_span(after_ylim) == pytest.approx(_log_span(before_ylim))


@pytest.mark.parametrize(
    ("button", "modifiers"),
    [
        (MouseButton.RIGHT, None),
        (MouseButton.LEFT, frozenset({"shift"})),
    ],
)
def test_right_drag_and_shift_left_drag_temporarily_zoom_to_rectangle(
    qapp,
    button,
    modifiers,
):
    panel = _show_log_spectrum(qapp)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))

    _drag_data(
        panel,
        (40.0, 10.0),
        (80.0, 1_000.0),
        button=button,
        modifiers=modifiers,
    )

    np.testing.assert_allclose(panel.ax.get_xlim(), (40.0, 80.0), rtol=0.0, atol=1e-6)
    np.testing.assert_allclose(panel.ax.get_ylim(), (10.0, 1_000.0), rtol=1e-9)
    assert selected == []

    # A temporary box gesture must not latch.  The next unmodified left drag
    # is a pan and therefore preserves both spans instead of drawing a box.
    before_xlim, before_ylim = _limits(panel)
    _drag_data(panel, (60.0, 100.0), (65.0, 200.0))
    after_xlim, after_ylim = _limits(panel)
    assert _linear_span(after_xlim) == pytest.approx(_linear_span(before_xlim))
    assert _log_span(after_ylim) == pytest.approx(_log_span(before_ylim))
    assert after_xlim != pytest.approx(before_xlim)
    assert after_ylim != pytest.approx(before_ylim)


def test_box_zoom_release_in_axis_gutter_clamps_to_plot_boundary(qapp):
    panel = _show_log_spectrum(qapp)
    panel.figure.canvas.draw()
    start = tuple(map(float, panel.ax.transData.transform((40.0, 100.0))))
    x_end = float(panel.ax.transData.transform((80.0, 100.0))[0])
    expected_x_end = float(
        panel.ax.transData.inverted().transform((int(x_end), panel.ax.bbox.y0))[0]
    )
    end = (x_end, float(panel.ax.bbox.y0 - 8.0))

    _drag_pixels(panel, start, end, button=MouseButton.RIGHT)

    np.testing.assert_allclose(
        panel.ax.get_xlim(),
        (40.0, expected_x_end),
        rtol=0.0,
        atol=1e-6,
    )
    assert panel.ax.get_ylim()[0] == pytest.approx(panel.home_limits[1][0])
    assert panel.ax.get_ylim()[1] == pytest.approx(100.0)


def test_ctrl_left_drag_explicitly_selects_peak_range_without_navigating(qapp):
    panel = _show_log_spectrum(qapp)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))
    before = _limits(panel)

    _drag_data(
        panel,
        (30.0, 100.0),
        (50.0, 1_000.0),
        button=MouseButton.LEFT,
        modifiers=frozenset({"ctrl"}),
    )

    assert selected == [(pytest.approx(40.0), pytest.approx(10.0))]
    np.testing.assert_allclose(panel.ax.get_xlim(), before[0], rtol=1e-12, atol=0.0)
    np.testing.assert_allclose(panel.ax.get_ylim(), before[1], rtol=1e-12, atol=0.0)


def test_ctrl_drag_is_plain_navigation_when_peak_selection_is_disabled(qapp):
    panel = _show_log_spectrum(qapp, peak_selection_enabled=False)
    panel.zoom_at(0.5, center=(100.0, 1_000.0))
    before = _limits(panel)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))

    _drag_data(
        panel,
        (100.0, 1_000.0),
        (110.0, 2_000.0),
        button=MouseButton.LEFT,
        modifiers=frozenset({"ctrl"}),
    )

    assert selected == []
    after = _limits(panel)
    assert after[0] != pytest.approx(before[0])
    assert after[1] != pytest.approx(before[1])
    assert "Peak ID" not in panel.figure.canvas.toolTip()


def test_navigation_gestures_never_emit_peak_selection(qapp):
    panel = _show_log_spectrum(qapp)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))
    panel.zoom_at(0.5, center=(100.0, 1_000.0))

    _emit_data(panel, "scroll_event", 90.0, 1_000.0, button="up", step=1.0)
    _drag_data(panel, (90.0, 1_000.0), (95.0, 2_000.0))
    _drag_data(
        panel,
        (75.0, 100.0),
        (105.0, 10_000.0),
        button=MouseButton.RIGHT,
    )
    _drag_data(
        panel,
        (80.0, 200.0),
        (100.0, 5_000.0),
        button=MouseButton.LEFT,
        modifiers=frozenset({"shift"}),
    )

    assert selected == []


def test_double_left_click_restores_exact_home_limits_and_log_scale(qapp):
    panel = _show_log_spectrum(qapp)
    home_xlim, home_ylim = panel.home_limits
    assert home_xlim is not None and home_ylim is not None
    panel.zoom_at(0.4, center=(70.0, 1_000.0))
    assert tuple(panel.ax.get_xlim()) != home_xlim
    assert tuple(panel.ax.get_ylim()) != home_ylim

    # Matplotlib marks the second press as the double-click event.  Include the
    # preceding ordinary click so accidental first-click navigation is covered.
    _emit_data(
        panel,
        "button_press_event",
        70.0,
        1_000.0,
        button=MouseButton.LEFT,
    )
    _emit_data(
        panel,
        "button_release_event",
        70.0,
        1_000.0,
        button=MouseButton.LEFT,
    )
    _emit_data(
        panel,
        "button_press_event",
        70.0,
        1_000.0,
        button=MouseButton.LEFT,
        dblclick=True,
    )
    _emit_data(
        panel,
        "button_release_event",
        70.0,
        1_000.0,
        button=MouseButton.LEFT,
    )

    np.testing.assert_allclose(panel.ax.get_xlim(), home_xlim, rtol=1e-12, atol=0.0)
    np.testing.assert_allclose(panel.ax.get_ylim(), home_ylim, rtol=1e-12, atol=0.0)
    assert panel.log_scale
    assert panel.ax.get_yscale() == "log"


@pytest.mark.parametrize("axis", ["x", "y"])
def test_double_click_on_axis_edge_resets_only_that_axis(qapp, axis: str):
    panel = _show_log_spectrum(qapp)
    home_xlim, home_ylim = panel.home_limits
    assert home_xlim is not None and home_ylim is not None
    panel.zoom_at(0.4, center=(70.0, 1_000.0))
    before_xlim, before_ylim = _limits(panel)
    xpixel, ypixel, _anchor = _axis_edge_point(panel, axis)

    _emit_pixel(
        panel,
        "button_press_event",
        xpixel,
        ypixel,
        button=MouseButton.LEFT,
        dblclick=True,
    )
    _emit_pixel(
        panel,
        "button_release_event",
        xpixel,
        ypixel,
        button=MouseButton.LEFT,
    )

    if axis == "x":
        np.testing.assert_allclose(panel.ax.get_xlim(), home_xlim, rtol=1e-12, atol=0.0)
        np.testing.assert_allclose(panel.ax.get_ylim(), before_ylim, rtol=1e-12, atol=0.0)
    else:
        np.testing.assert_allclose(panel.ax.get_xlim(), before_xlim, rtol=1e-12, atol=0.0)
        np.testing.assert_allclose(panel.ax.get_ylim(), home_ylim, rtol=1e-12, atol=0.0)


def test_escape_cancels_an_active_pan_and_restores_starting_limits(qapp):
    panel = _show_log_spectrum(qapp)
    panel.zoom_at(0.5, center=(100.0, 1_000.0))
    panel.figure.canvas.draw()
    before = _limits(panel)
    start = tuple(map(float, panel.ax.transData.transform((100.0, 1_000.0))))
    end = tuple(map(float, panel.ax.transData.transform((110.0, 2_000.0))))

    _emit_pixel(panel, "button_press_event", *start, button=MouseButton.LEFT)
    _emit_pixel(
        panel,
        "motion_notify_event",
        *end,
        button=MouseButton.LEFT,
        buttons=frozenset({MouseButton.LEFT}),
    )
    changed = _limits(panel)
    assert changed[0] != pytest.approx(before[0])
    assert changed[1] != pytest.approx(before[1])

    _emit_key(panel, "escape")

    np.testing.assert_allclose(panel.ax.get_xlim(), before[0], rtol=1e-12, atol=0.0)
    np.testing.assert_allclose(panel.ax.get_ylim(), before[1], rtol=1e-12, atol=0.0)


@pytest.mark.parametrize(
    ("button", "modifiers"),
    [
        (MouseButton.LEFT, None),
        (MouseButton.RIGHT, None),
        (MouseButton.LEFT, frozenset({"shift"})),
        (MouseButton.LEFT, frozenset({"ctrl"})),
    ],
)
def test_subthreshold_pointer_jitter_does_nothing(qapp, button, modifiers):
    panel = _show_log_spectrum(qapp)
    panel.zoom_at(0.6, center=(100.0, 1_000.0))
    panel.figure.canvas.draw()
    before = _limits(panel)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))
    box = panel.ax.bbox
    start = (float(box.x0 + box.width * 0.5), float(box.y0 + box.height * 0.5))
    threshold = panel._drag_threshold_logical_px * panel.figure.canvas.devicePixelRatioF()
    end = (start[0] + threshold / 2.0, start[1] + threshold / 3.0)

    _drag_pixels(panel, start, end, button=button, modifiers=modifiers)

    np.testing.assert_allclose(panel.ax.get_xlim(), before[0], rtol=1e-12, atol=0.0)
    np.testing.assert_allclose(panel.ax.get_ylim(), before[1], rtol=1e-12, atol=0.0)
    assert selected == []


def test_log_pan_preserves_decade_span_and_all_navigation_stays_positive(qapp):
    panel = _show_log_spectrum(qapp)
    panel.zoom_at(0.5, center=(100.0, 1_000.0))
    before_xlim, before_ylim = _limits(panel)

    _drag_data(panel, (100.0, 1_000.0), (110.0, 10_000.0))

    after_xlim, after_ylim = _limits(panel)
    assert _linear_span(after_xlim) == pytest.approx(_linear_span(before_xlim))
    assert _log_span(after_ylim) == pytest.approx(_log_span(before_ylim))
    assert np.isfinite(after_ylim).all()
    assert 0.0 < after_ylim[0] < after_ylim[1]

    # Repeated Y-edge wheel zooms exercise the event path whose MouseEvent has
    # no xdata/ydata and must still preserve valid logarithmic limits.
    for _ in range(8):
        xpixel, ypixel, _anchor = _axis_edge_point(panel, "y", fraction=0.15)
        event = _emit_pixel(
            panel,
            "scroll_event",
            xpixel,
            ypixel,
            button="up",
            step=1.0,
        )
        assert event.inaxes is None
    lower, upper = map(float, panel.ax.get_ylim())
    assert np.isfinite([lower, upper]).all()
    assert 0.0 < lower < upper


def test_release_outside_canvas_clears_drag_state(qapp):
    panel = _show_log_spectrum(qapp)
    panel.zoom_at(0.5, center=(100.0, 1_000.0))
    panel.figure.canvas.draw()
    box = panel.ax.bbox
    start = (float(box.x0 + box.width * 0.5), float(box.y0 + box.height * 0.5))
    outside = (-20.0, -20.0)

    _emit_pixel(panel, "button_press_event", *start, button=MouseButton.LEFT)
    _emit_pixel(
        panel,
        "motion_notify_event",
        *outside,
        button=MouseButton.LEFT,
        buttons=frozenset({MouseButton.LEFT}),
    )
    release = _emit_pixel(
        panel,
        "button_release_event",
        *outside,
        button=MouseButton.LEFT,
    )
    assert release.inaxes is None
    after_release = _limits(panel)

    # A later hover with no pressed buttons must not continue the old pan.
    hover = (float(box.x0 + box.width * 0.6), float(box.y0 + box.height * 0.6))
    _emit_pixel(
        panel,
        "motion_notify_event",
        *hover,
        buttons=frozenset(),
    )
    np.testing.assert_allclose(panel.ax.get_xlim(), after_release[0], rtol=1e-12, atol=0.0)
    np.testing.assert_allclose(panel.ax.get_ylim(), after_release[1], rtol=1e-12, atol=0.0)

    # The next ordinary left drag must start a fresh two-axis pan.
    before_new_pan = _limits(panel)
    x0, y0 = panel.ax.transData.inverted().transform(start)
    x1, y1 = panel.ax.transData.inverted().transform(
        (start[0] + 20.0, start[1] + 20.0)
    )
    _drag_data(panel, (float(x0), float(y0)), (float(x1), float(y1)))
    after_new_pan = _limits(panel)
    assert _linear_span(after_new_pan[0]) == pytest.approx(
        _linear_span(before_new_pan[0])
    )
    assert _log_span(after_new_pan[1]) == pytest.approx(_log_span(before_new_pan[1]))
    assert after_new_pan[0] != pytest.approx(before_new_pan[0])
    assert after_new_pan[1] != pytest.approx(before_new_pan[1])


def test_replot_keeps_one_copy_of_each_mouse_gesture_handler(qapp):
    panel = _show_log_spectrum(qapp)
    mass_axis = np.linspace(1.0, 200.0, 2_000)
    intensity = np.geomspace(1.0, 1_000_000.0, mass_axis.size)
    selected: list[tuple[float, float]] = []
    panel.mass_selected.connect(lambda center, tolerance: selected.append((center, tolerance)))
    for multiplier in range(1, 6):
        panel.plot_spectrum(mass_axis, intensity * multiplier)
        panel.figure.canvas.draw()

    _drag_data(
        panel,
        (30.0, 100.0),
        (50.0, 1_000.0),
        button=MouseButton.LEFT,
        modifiers=frozenset({"ctrl"}),
    )

    assert selected == [(pytest.approx(40.0), pytest.approx(10.0))]


def test_replot_cancels_active_gesture_and_clears_cursor_readout(qapp):
    panel = _show_log_spectrum(qapp)
    cleared: list[bool] = []
    panel.cursor_left.connect(lambda: cleared.append(True))
    _emit_data(
        panel,
        "button_press_event",
        100.0,
        1_000.0,
        button=MouseButton.LEFT,
    )
    assert panel._gesture is not None
    assert panel.figure.canvas.cursor().shape() == Qt.ClosedHandCursor

    panel.plot_spectrum(
        np.linspace(1.0, 200.0, 2_000),
        np.geomspace(1.0, 1_000_000.0, 2_000),
    )

    assert panel._gesture is None
    assert panel.figure.canvas.cursor().shape() == Qt.ArrowCursor
    assert cleared


def test_all_zero_log_spectrum_stays_positive_during_mouse_wheel_zoom(qapp):
    panel = SpectrumPanel()
    panel.resize(900, 500)
    panel.show()
    qapp.processEvents()
    mass_axis = np.linspace(1.0, 200.0, 500)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        panel.set_log_scale(True)
        panel.plot_spectrum(mass_axis, np.zeros_like(mass_axis))
        panel.figure.canvas.draw()
        lower, upper = panel.ax.get_ylim()
        _emit_data(
            panel,
            "scroll_event",
            100.0,
            float(np.sqrt(lower * upper)),
            button="up",
            step=1.0,
        )
        panel.figure.canvas.draw()

    lower, upper = panel.ax.get_ylim()
    assert panel.ax.get_yscale() == "log"
    assert np.isfinite([lower, upper]).all()
    assert 0.0 < lower < upper
