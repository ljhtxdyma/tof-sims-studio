"""Interaction and redraw regression tests for logarithmic spectra."""
from __future__ import annotations

import warnings

import numpy as np
from matplotlib.ticker import LogLocator
from qtpy.QtCore import Qt
from qtpy.QtTest import QTest

from tof_sims_studio.ui.spectrum_panel import SpectrumPanel
from tof_sims_studio.ui.views.spectrum_view import SpectrumView


def _mouse_click(view: SpectrumView, key: str, qapp) -> None:
    """Send a genuine Qt mouse click to a visible spectrum tool button."""
    view.show()
    qapp.processEvents()
    QTest.mouseClick(view._buttons[key], Qt.LeftButton)
    qapp.processEvents()


def test_spectrum_view_starts_linear_and_toggle_round_trips_to_log(qapp):
    view = SpectrumView()
    mass_axis = np.linspace(1.0, 100.0, 100)
    view.panel.plot_spectrum(mass_axis, np.linspace(1.0, 1_000.0, 100))

    assert not view.log_scale
    assert not view.panel.log_scale
    assert view.panel.ax.get_yscale() == "linear"

    _mouse_click(view, "log", qapp)

    assert view.log_scale
    assert view.panel.log_scale
    assert view.panel.ax.get_yscale() == "log"
    assert isinstance(view.panel.ax.yaxis.get_major_locator(), LogLocator)

    _mouse_click(view, "log", qapp)

    assert not view.log_scale
    assert not view.panel.log_scale
    assert view.panel.ax.get_yscale() == "linear"


def test_spectrum_view_full_mass_axis_starts_at_zero():
    view = SpectrumView()
    mass_axis = np.linspace(1.0, 100.0, 100)
    view.panel.plot_spectrum(mass_axis, np.linspace(1.0, 1_000.0, 100))

    home_xlim = view.panel.home_limits[0]
    assert home_xlim is not None
    assert home_xlim[0] == 0.0
    assert view.panel.ax.get_xlim()[0] == 0.0


def test_reusable_panel_remains_linear_by_default_for_profiles():
    panel = SpectrumPanel()

    assert not panel.log_scale
    assert panel.ax.get_yscale() == "linear"


def test_all_zero_linear_spectrum_has_nonnegative_limits():
    panel = SpectrumPanel()
    mass_axis = np.linspace(1.0, 100.0, 100)

    panel.plot_spectrum(mass_axis, np.zeros_like(mass_axis))

    assert panel.ax.get_yscale() == "linear"
    assert panel.ax.get_ylim() == (0.0, 1.0)


def test_large_linear_count_labels_stay_inside_the_canvas(qapp):
    panel = SpectrumPanel()
    panel.resize(600, 400)
    panel.show()
    qapp.processEvents()
    panel.plot_spectrum(
        np.linspace(0.0, 150.0, 100),
        np.linspace(0.0, 250_000.0, 100),
    )
    qapp.processEvents()
    panel.figure.canvas.draw()

    renderer = panel.figure.canvas.get_renderer()
    label_bounds = panel.ax.yaxis.get_tightbbox(renderer)
    assert label_bounds is not None
    assert label_bounds.x0 >= 0.0


def test_default_view_linear_scale_survives_plot_annotate_and_clear():
    view = SpectrumView()
    panel = view.panel
    mass_axis = np.linspace(1.0, 10.0, 10)
    spectrum = np.array([0.0, 1.0, 2.0, 5.0, 10.0, 20.0, 10.0, 5.0, 2.0, 1.0])

    panel.plot_spectrum(mass_axis, spectrum, title="Plain")
    assert not panel.log_scale and panel.ax.get_yscale() == "linear"
    panel.plot_annotated(
        mass_axis,
        spectrum,
        [{"mass": 6.0, "intensity": 20.0, "ion_label": "C+"}],
    )
    assert not panel.log_scale and panel.ax.get_yscale() == "linear"
    panel.clear_spectrum()
    assert not panel.log_scale and panel.ax.get_yscale() == "linear"
    assert panel.ax.get_ylim()[0] == 0.0


def test_log_scale_survives_plain_and_annotated_redraws():
    panel = SpectrumPanel()
    mass_axis = np.linspace(1.0, 10.0, 10)
    spectrum = np.array([0.0, 1.0, 2.0, 5.0, 10.0, 20.0, 10.0, 5.0, 2.0, 1.0])
    panel.set_log_scale(True)

    panel.plot_spectrum(mass_axis, spectrum, title="Plain")
    assert panel.log_scale
    assert panel.ax.get_yscale() == "log"
    assert panel.ax.get_ylim()[0] > 0.0

    panel.plot_annotated(
        mass_axis,
        spectrum,
        [{"mass": 6.0, "intensity": 20.0, "ion_label": "C+"}],
        title="Annotated",
    )
    assert panel.log_scale
    assert panel.ax.get_yscale() == "log"
    assert panel.ax.get_ylim()[0] > 0.0


def test_annotation_decrowding_keeps_isotope_labels_two_da_apart():
    """Full-scan annotation must not swallow isotope labels ~2 Da apart.

    Regression: the de-crowding radius used to be span * 0.025 (3.75 Da on a
    0-150 scan), so the 71Ga+ label next to 69Ga+ never appeared.
    """
    panel = SpectrumPanel()
    mass_axis = np.linspace(0.0, 150.0, 300)
    spectrum = np.zeros_like(mass_axis)
    panel.plot_annotated(
        mass_axis,
        spectrum,
        [
            {"mass": 68.92, "intensity": 12_000.0, "ion_label": "69Ga+"},
            {"mass": 70.92, "intensity": 8_000.0, "ion_label": "71Ga+"},
        ],
    )
    texts = [t.get_text() for t in panel.ax.texts]
    assert "69Ga+" in texts
    assert "71Ga+" in texts


def test_annotation_decrowding_still_merges_near_duplicate_labels():
    """Labels closer than the minimum gap on a full scan stay de-crowded."""
    panel = SpectrumPanel()
    mass_axis = np.linspace(0.0, 150.0, 300)
    spectrum = np.zeros_like(mass_axis)
    panel.plot_annotated(
        mass_axis,
        spectrum,
        [
            {"mass": 27.0, "intensity": 5_000.0, "ion_label": "Al+"},
            {"mass": 27.4, "intensity": 4_000.0, "ion_label": "C2H2+"},
        ],
    )
    texts = [t.get_text() for t in panel.ax.texts]
    assert texts == ["Al+"]


def test_all_zero_spectrum_has_valid_positive_log_limits_without_warning():
    panel = SpectrumPanel()
    mass_axis = np.linspace(1.0, 100.0, 100)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        panel.set_log_scale(True)
        panel.plot_spectrum(mass_axis, np.zeros_like(mass_axis))
        panel.figure.canvas.draw()

    lower, upper = panel.ax.get_ylim()
    assert panel.ax.get_yscale() == "log"
    assert 0.0 < lower < upper
    np.testing.assert_array_equal(panel.ax.get_lines()[0].get_ydata(), 0.0)


def test_fit_axes_keeps_log_scale_enabled(qapp):
    view = SpectrumView()
    view.set_log_scale(True)
    mass_axis = np.linspace(1.0, 100.0, 100)
    spectrum = np.geomspace(1.0, 10_000.0, 100)
    view.panel.plot_spectrum(mass_axis, spectrum)
    home_xlim = view.panel.home_limits[0]
    assert home_xlim is not None

    view.panel.ax.set_xlim(40.0, 50.0)
    view.panel.ax.set_ylim(100.0, 200.0)
    _mouse_click(view, "fit", qapp)

    lower, upper = view.panel.ax.get_ylim()
    assert view.log_scale
    assert view.panel.log_scale
    assert view.panel.ax.get_yscale() == "log"
    assert isinstance(view.panel.ax.yaxis.get_major_locator(), LogLocator)
    assert 0.0 < lower < upper
    assert upper >= spectrum.max()
    np.testing.assert_allclose(view.panel.ax.get_xlim(), home_xlim)
