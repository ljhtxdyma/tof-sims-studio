"""TOF-DR-style integer peak marks and the ×10 low-intensity expander."""
import numpy as np
import pytest

from tof_sims_studio.ui.spectrum_panel import SpectrumPanel
from tof_sims_studio.ui.views.spectrum_view import SpectrumView


def _two_peak_spectrum():
    axis = np.linspace(0.0, 200.0, 20001)
    counts = np.zeros_like(axis)
    counts[np.argmin(abs(axis - 26.98))] = 900.0  # Al+
    counts[np.argmin(abs(axis - 68.93))] = 2500.0  # Ga+
    return axis, counts


def _panel_with_marks() -> SpectrumPanel:
    panel = SpectrumPanel(x_minimum=0.0)
    panel.set_peak_marks_enabled(True)
    axis, counts = _two_peak_spectrum()
    panel.plot_spectrum(axis, counts)
    return panel


def test_integer_marks_appear_on_prominent_peaks(qapp):
    panel = _panel_with_marks()

    labels = [artist.get_text() for artist in panel._peak_mark_artists]
    assert "27" in labels and "69" in labels
    assert len(labels) == len(set(labels))  # integer labels are unique


def test_marks_toggle_off_removes_artists(qapp):
    panel = _panel_with_marks()
    assert panel._peak_mark_artists

    panel.set_peak_marks_enabled(False)

    assert panel._peak_mark_artists == []
    assert not panel.peak_marks_enabled


def test_marks_reapply_after_replot(qapp):
    panel = _panel_with_marks()
    axis, counts = _two_peak_spectrum()

    panel.plot_spectrum(axis, counts * 2.0)

    labels = [artist.get_text() for artist in panel._peak_mark_artists]
    assert "27" in labels and "69" in labels


def test_marks_default_off_for_plain_panels(qapp):
    panel = SpectrumPanel()
    axis, counts = _two_peak_spectrum()

    panel.plot_spectrum(axis, counts)

    assert panel._peak_mark_artists == []


def test_expander_ten_x_shrinks_linear_upper_limit(qapp):
    panel = SpectrumPanel(x_minimum=0.0)
    axis, counts = _two_peak_spectrum()
    panel.plot_spectrum(axis, counts)
    full_upper = float(panel.ax.get_ylim()[1])

    panel.set_y_expander(10.0)

    upper = float(panel.ax.get_ylim()[1])
    assert upper == pytest.approx(full_upper / 10.0, rel=1e-9)
    # Reset/home remembers the expanded view while the mode is active.
    home = panel.home_limits[1]
    assert home is not None and home[1] == pytest.approx(upper, rel=1e-9)

    panel.set_y_expander(1.0)
    assert float(panel.ax.get_ylim()[1]) == pytest.approx(full_upper, rel=1e-9)


def test_expander_rejects_invalid_factor(qapp):
    panel = SpectrumPanel()
    with pytest.raises(ValueError, match=">= 1.0"):
        panel.set_y_expander(0.5)


def test_expander_ignored_on_log_scale(qapp):
    panel = SpectrumPanel(x_minimum=0.0)
    axis, counts = _two_peak_spectrum()
    panel.plot_spectrum(axis, counts)
    panel.set_log_scale(True)
    log_upper = float(panel.ax.get_ylim()[1])

    panel.set_y_expander(10.0)

    assert float(panel.ax.get_ylim()[1]) == pytest.approx(log_upper, rel=1e-9)


def test_spectrum_view_strip_wires_marks_and_expander(qapp):
    view = SpectrumView()
    axis, counts = _two_peak_spectrum()

    # Marks default on, mirroring TOF-DR's labelled spectrum.
    assert view.panel.peak_marks_enabled
    view.panel.plot_spectrum(axis, counts)
    assert view.panel._peak_mark_artists

    view._buttons["expand"].click()
    assert view.panel.y_expander == 10.0

    # Log Y and the linear expander are mutually exclusive.
    view._buttons["log"].click()
    assert view.panel.log_scale
    assert not view._buttons["expand"].isEnabled()
    assert view.panel.y_expander == 1.0

    view._buttons["log"].click()
    assert view._buttons["expand"].isEnabled()
