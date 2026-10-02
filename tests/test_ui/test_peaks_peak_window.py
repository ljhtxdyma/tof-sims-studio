"""TOF-DR-style Peak Window: zoom panel, editable properties, species colors."""
from types import SimpleNamespace

import numpy as np
from matplotlib.backend_bases import MouseButton
from qtpy.QtGui import QColor

from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.view_command_bar import ViewCommandBar


def _window_with_peak() -> MainWindow:
    window = MainWindow()
    window._peak_list = PeakList([
        Peak(1, 26.9, 26.9, 900, 900, 0.011, 2450, 942, formula="Al",
             ion_label="Al+", status="assigned")
    ])
    window._peaks_view.load_peak_list(window._peak_list)
    window._spec_mass_axis = np.linspace(0.0, 200.0, 20001)
    window._spec_intensity = np.ones(20001)
    window._spec_intensity[2690] = 900.0  # m/z 26.9 apex
    window._spec_polarity = "Positive"
    window.spectrum_panel.plot_spectrum(window._spec_mass_axis, window._spec_intensity)
    window._peaks_view.peak_table.selectRow(0)
    window._candidate_debounce.stop()
    return window


def test_peaks_view_precedes_derived_analysis_views():
    bar = ViewCommandBar()
    assert bar.view_keys == ("spectrum", "peaks", "images", "profiles", "volume", "qc")


def test_selecting_peak_shows_zoomed_window_with_integration_bounds():
    window = _window_with_peak()
    panel = window._peaks_view.window_panel

    assert panel._current_mass_axis is not None
    x_span = panel._current_mass_axis.max() - panel._current_mass_axis.min()
    assert x_span < 2.0  # zoomed onto the peak, not the full 0-200 amu axis
    # The view itself must be pinned to the data: the invisible drag-feedback
    # artist at (0, 0) once dragged the left edge of sub-range plots to m/z 0.
    view_lo, view_hi = panel.ax.get_xlim()
    assert view_lo >= 26.0 and view_hi <= 27.5
    # Two red integration-window boundary lines on top of the spectrum line.
    assert len(panel.ax.lines) >= 3
    info = window._peaks_view._window_info.text()
    assert "Integral" in info and "Centroid" in info and "Window" in info


def test_selecting_peak_populates_editable_properties():
    window = _window_with_peak()
    view = window._peaks_view

    assert view._prop_lo.isEnabled() and view._prop_hi.isEnabled()
    assert float(view._prop_lo.text()) < 26.9 < float(view._prop_hi.text())
    assert view._prop_formula.text() == "Al+  Al"
    assert view._prop_imaging.isChecked()
    assert view._prop_color.currentData() == ""


def test_window_edit_writes_to_peaklist_and_is_undoable():
    window = _window_with_peak()

    window._on_peak_properties_edited(1, {"lo_mass": 26.80, "hi_mass": 27.00})

    peak = window._peak_list._get(1)
    assert peak.lo_mass == 26.80 and peak.hi_mass == 27.00
    assert window._peak_edit_history.can_undo

    window._undo_peak_edit()

    peak = window._peak_list._get(1)
    assert peak.lo_mass is None and peak.hi_mass is None


def test_drag_on_peak_window_sets_integration_bounds():
    window = _window_with_peak()

    window._on_peak_window_dragged(26.95, 0.10)

    peak = window._peak_list._get(1)
    assert abs(peak.lo_mass - 26.85) < 1e-9
    assert abs(peak.hi_mass - 27.05) < 1e-9


def test_invalid_window_is_rejected_and_editor_reverted():
    window = _window_with_peak()
    view = window._peaks_view

    window._on_peak_properties_edited(1, {"lo_mass": 27.50, "hi_mass": 26.50})

    peak = window._peak_list._get(1)
    assert peak.lo_mass is None  # unchanged
    assert float(view._prop_lo.text()) < float(view._prop_hi.text())


def test_output_flags_and_species_color_round_trip():
    window = _window_with_peak()

    window._on_peak_properties_edited(
        1, {"use_imaging": False, "species_color": "#2ca02c"}
    )

    peak = window._peak_list._get(1)
    assert peak.use_imaging is False
    assert peak.species_color == "#2ca02c"
    # The formula cell carries the species color like the TOF-DR peak list.
    item = window._peaks_view.peak_table.item(0, 2)
    assert item.foreground().color() == QColor("#2ca02c")


def test_properties_editor_emits_changes_for_selected_peak():
    window = _window_with_peak()
    view = window._peaks_view
    received = []
    view.properties_edited.connect(lambda pid, changes: received.append((pid, changes)))

    view._prop_lo.setText("26.75")
    view._prop_lo.editingFinished.emit()

    assert received == [(1, {"lo_mass": 26.75})]


# -- draggable integration-boundary lines ------------------------------------


def _mouse_event(panel, x_px: float, y_px: float, *, button=MouseButton.LEFT):
    """Minimal synthetic Matplotlib mouse event at a canvas pixel position."""
    xdata, ydata = panel._data_from_pixel(x_px, y_px)
    return SimpleNamespace(
        x=float(x_px),
        y=float(y_px),
        xdata=xdata,
        ydata=ydata,
        inaxes=panel.ax,
        button=button,
        key=None,
        modifiers=(),
        dblclick=False,
    )


def _plot_center(panel) -> tuple[float, float]:
    bbox = panel.ax.bbox
    return ((bbox.x0 + bbox.x1) / 2.0, (bbox.y0 + bbox.y1) / 2.0)


def _rendered_panel(window):
    """Return the peak-window panel after a real draw (pixel transforms need it)."""
    panel = window._peaks_view.window_panel
    panel._canvas.draw()
    return panel


def _drag_line(window, line_index: int, delta_px: float):
    """Press on a boundary line, drag by delta pixels, release; returns events."""
    panel = _rendered_panel(window)
    line = panel._window_bound_lines[line_index]
    bound = float(line.get_xdata()[0])
    start_px = float(panel.ax.transData.transform((bound, 0.0))[0])
    _, mid_y = _plot_center(panel)
    press = _mouse_event(panel, start_px, mid_y)
    panel._on_button_press(press)
    move = _mouse_event(panel, start_px + delta_px, mid_y)
    panel._on_motion(move)
    release = _mouse_event(panel, start_px + delta_px, mid_y)
    panel._on_button_release(release)
    return press, move, release


def test_boundary_lines_track_the_peak_window():
    window = _window_with_peak()
    panel = window._peaks_view.window_panel

    assert len(panel._window_bound_lines) == 2
    assert panel._window_bounds_editable
    lo = float(panel._window_bound_lines[0].get_xdata()[0])
    hi = float(panel._window_bound_lines[1].get_xdata()[0])
    peak = window._peak_list._get(1)
    expected_lo, expected_hi = peak.integration_window()
    assert abs(lo - expected_lo) < 1e-9
    assert abs(hi - expected_hi) < 1e-9


def test_dragging_boundary_line_updates_peaklist_and_is_undoable():
    window = _window_with_peak()
    panel = window._peaks_view.window_panel
    received = []
    panel.window_bounds_changed.connect(lambda lo, hi: received.append((lo, hi)))
    original_lo, original_hi = sorted(
        float(line.get_xdata()[0]) for line in panel._window_bound_lines
    )

    press, move, _ = _drag_line(window, 1, 30.0)

    assert press is not None and move is not None
    assert len(received) == 1
    lo, hi = received[0]
    assert 0.0 < lo < hi
    assert hi > original_hi  # the right line moved right
    peak = window._peak_list._get(1)
    assert abs(peak.lo_mass - lo) < 1e-9
    assert abs(peak.hi_mass - hi) < 1e-9
    # The edit round-tripped through the refresh without a feedback loop.
    assert abs(float(panel._window_bound_lines[0].get_xdata()[0]) - lo) < 1e-9
    assert window._peak_edit_history.can_undo

    window._undo_peak_edit()

    peak = window._peak_list._get(1)
    assert abs(peak.integration_window()[0] - original_lo) < 1e-6
    assert abs(peak.integration_window()[1] - original_hi) < 1e-6


def test_pressing_away_from_boundary_lines_still_pans():
    window = _window_with_peak()
    panel = _rendered_panel(window)
    mid_x, mid_y = _plot_center(panel)

    panel._on_button_press(_mouse_event(panel, mid_x, mid_y))

    assert panel._gesture is not None
    assert panel._gesture["kind"] == "pan"


def test_programmatic_window_bounds_never_emit():
    window = _window_with_peak()
    panel = window._peaks_view.window_panel
    received = []
    panel.window_bounds_changed.connect(lambda lo, hi: received.append((lo, hi)))

    panel.set_window_bounds(26.7, 27.1)

    assert received == []


def test_escape_cancels_boundary_drag_and_restores_lines():
    window = _window_with_peak()
    panel = _rendered_panel(window)
    received = []
    panel.window_bounds_changed.connect(lambda lo, hi: received.append((lo, hi)))
    original = [float(line.get_xdata()[0]) for line in panel._window_bound_lines]

    line = panel._window_bound_lines[1]
    start_px = float(panel.ax.transData.transform((original[1], 0.0))[0])
    _, mid_y = _plot_center(panel)
    panel._on_button_press(_mouse_event(panel, start_px, mid_y))
    panel._on_motion(_mouse_event(panel, start_px + 40.0, mid_y))
    assert float(line.get_xdata()[0]) != original[1]  # drag in progress
    panel._on_key_press(SimpleNamespace(key="escape"))

    assert panel._gesture is None
    assert received == []
    restored = [float(ln.get_xdata()[0]) for ln in panel._window_bound_lines]
    assert abs(restored[0] - original[0]) < 1e-9
    assert abs(restored[1] - original[1]) < 1e-9
