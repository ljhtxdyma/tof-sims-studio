"""Tests for spectrum panel widget."""
import numpy as np

from tof_sims_studio.ui.spectrum_panel import SpectrumPanel


np.random.seed(42)  # deterministic test fixtures

class TestSpectrumPanel:
    def test_create_panel_has_figure(self):
        """Panel creation should have a matplotlib figure."""
        panel = SpectrumPanel()
        assert panel.figure is not None
        assert panel.ax is not None

    def test_plot_spectrum_updates_data(self):
        """Plotting spectrum should update the line data."""
        panel = SpectrumPanel()
        mass_axis = np.linspace(2.0, 150.0, 1000)
        spectrum = np.random.randint(0, 100, size=1000)
        panel.plot_spectrum(mass_axis, spectrum, title="Test Spectrum")
        lines = panel.ax.get_lines()
        assert len(lines) == 1

    def test_clear_spectrum_removes_lines(self):
        """Clear should remove all plot lines."""
        panel = SpectrumPanel()
        mass_axis = np.linspace(2.0, 150.0, 100)
        spectrum = np.ones(100)
        panel.plot_spectrum(mass_axis, spectrum)
        panel.clear_spectrum()
        lines = panel.ax.get_lines()
        assert len(lines) == 0

    def test_set_title(self):
        """Title should be set on axes."""
        panel = SpectrumPanel()
        panel.set_title("My Spectrum")
        assert panel.ax.get_title() == "My Spectrum"

    def test_axes_use_instrument_theme(self):
        panel = SpectrumPanel()
        assert panel.figure.get_facecolor()[:3] == (1.0, 1.0, 1.0)
        assert panel.ax.xaxis.label.get_color() != "black"

    def test_overlay_isotopes_adds_one_stick_per_marker(self):
        from tof_sims_studio.core.annotation.tools import isotope_overlay

        panel = SpectrumPanel()
        panel.plot_spectrum(np.linspace(2.0, 150.0, 100), np.ones(100))
        n_before = len(panel.ax.get_lines())
        markers = isotope_overlay("Ga")
        panel.overlay_isotopes(markers)
        assert len(panel.ax.get_lines()) == n_before + len(markers)

    def test_clear_isotope_overlay_keeps_spectrum(self):
        from tof_sims_studio.core.annotation.tools import isotope_overlay

        panel = SpectrumPanel()
        panel.plot_spectrum(np.linspace(2.0, 150.0, 100), np.ones(100))
        spectrum_lines = len(panel.ax.get_lines())
        panel.overlay_isotopes(isotope_overlay("Ga"))
        panel.clear_isotope_overlay()
        assert len(panel.ax.get_lines()) == spectrum_lines

    def test_large_spectrum_uses_peak_preserving_display_envelope(self):
        panel = SpectrumPanel()
        panel.resize(900, 500)
        mass_axis = np.linspace(1.0, 200.0, 265_359)
        spectrum = np.zeros_like(mass_axis)
        spectrum[12_345] = 10_000.0
        spectrum[198_765] = 2_500.0

        panel.plot_spectrum(mass_axis, spectrum)

        displayed = panel.ax.get_lines()[0]
        displayed_y = np.asarray(displayed.get_ydata(), dtype=float)
        assert displayed_y.size <= panel._display_point_budget() + 2
        assert displayed_y.size < spectrum.size / 10
        assert np.nanmax(displayed_y) == spectrum.max()
        assert panel._current_mass_axis is not None
        assert panel._current_mass_axis.size == spectrum.size

        peak_mass = float(mass_axis[12_345])
        panel.ax.set_xlim(peak_mass - 0.1, peak_mass + 0.1)
        panel._update_primary_line_for_view()
        zoomed_x = np.asarray(displayed.get_xdata(), dtype=float)
        assert np.any(np.isclose(zoomed_x, peak_mass, rtol=0.0, atol=1e-12))

    def test_autoscale_syncs_cursor_data_after_direct_axes_plot(self):
        panel = SpectrumPanel()
        panel.plot_spectrum(np.arange(5.0), np.arange(5.0))
        direct_x = np.linspace(10.0, 20.0, 21)
        direct_y = np.linspace(100.0, 200.0, 21)
        panel.ax.plot(direct_x, direct_y)

        panel.autoscale()

        assert panel._nearest_sample(15.0) == (15.0, 150.0)
