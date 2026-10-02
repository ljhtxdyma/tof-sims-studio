"""Peak-selection feedback: apex-scoped highlight + automatic Peak-ID candidates."""
import numpy as np

from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.main_window import MainWindow

# Axis grid is 0..200 amu in 0.1 steps; 68.9 sits within 50 mDa of 69Ga+.
_PEAK_MASS = 68.9
_PEAK_INDEX = 689
_PEAK_CPS = 5000.0


def _window_with_peak() -> MainWindow:
    window = MainWindow()
    window._peak_list = PeakList([
        Peak(1, _PEAK_MASS, _PEAK_MASS, 9000, 9000, 0.02, 3450, 120,
             status="unassigned")
    ])
    window._peaks_view.load_peak_list(window._peak_list)
    window._spec_mass_axis = np.linspace(0.0, 200.0, 2001)
    window._spec_intensity = np.ones(2001)
    window._spec_intensity[_PEAK_INDEX] = _PEAK_CPS
    window._spec_polarity = "Positive"
    window.spectrum_panel.plot_spectrum(window._spec_mass_axis, window._spec_intensity)
    return window


def test_highlight_marks_only_the_peak_apex_not_the_full_plot():
    window = _window_with_peak()

    window.spectrum_panel.highlight_mass(_PEAK_MASS)

    marker = window.spectrum_panel._peak_highlight
    assert marker is not None
    ydata = list(marker.get_ydata())
    assert max(ydata) <= _PEAK_CPS * 1.05  # apex-scoped, never floor-to-ceiling
    assert min(ydata) == 0.0
    ylim_top = window.spectrum_panel.ax.get_ylim()[1]
    assert max(ydata) < ylim_top * 0.9

    window.spectrum_panel.highlight_mass(None)
    assert window.spectrum_panel._peak_highlight is None


def test_selecting_a_peak_row_auto_fills_formula_candidates():
    window = _window_with_peak()

    window._peaks_view.peak_table.selectRow(0)

    # Selection schedules the debounced Peak-ID instead of leaving the panel empty.
    assert window._candidate_debounce.isActive()
    window._candidate_debounce.stop()
    window._auto_rank_selected_peak_candidates()

    table = window._peaks_view.candidate_table
    assert table.rowCount() > 0
    formulas = [table.item(row, 0).text() for row in range(table.rowCount())]
    assert "Ga" in formulas
    assert window._peaks_view._assign_btn.isEnabled()


def test_stale_auto_candidate_result_is_dropped_when_selection_moved_on():
    window = _window_with_peak()
    window._peaks_view.peak_table.selectRow(0)
    window._candidate_debounce.stop()

    # Selection cleared before the debounced ranking runs: nothing to fill.
    window._peaks_view.peak_table.clearSelection()
    window._auto_rank_selected_peak_candidates()

    assert window._peaks_view.candidate_table.rowCount() == 0
    assert window._candidates == []
