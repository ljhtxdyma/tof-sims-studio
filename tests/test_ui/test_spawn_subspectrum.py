"""UI tests for the Spawn Sub-Spectrum command (TOF-DR-style spawned window)."""
import numpy as np

from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.subspectrum_dialog import SubSpectrumDialog


def _window_with_spectrum():
    window = MainWindow()
    axis = np.linspace(0.0, 100.0, 1001)
    intensity = np.exp(-0.5 * ((axis - 27.0) / 0.3) ** 2) * 1000.0
    window._spec_mass_axis = axis
    window._spec_intensity = intensity
    window._spectrum_panel.plot_spectrum(axis, intensity)
    return window, axis, intensity


class TestSpawnSubSpectrum:
    def test_action_registered_and_gated(self):
        window = MainWindow()
        action = window._ui_actions["spawn_subspectrum"]
        assert not action.isEnabled()
        window._spec_mass_axis = np.linspace(0.0, 10.0, 11)
        window._spec_intensity = np.ones(11)
        window._update_action_states()
        assert action.isEnabled()

    def test_spawn_uses_last_box_selection(self):
        window, axis, intensity = _window_with_spectrum()
        window._on_mass_selected(27.0, 0.5)

        window._on_spawn_subspectrum()

        assert len(window._subspectrum_dialogs) == 1
        dialog = window._subspectrum_dialogs[0]
        assert isinstance(dialog, SubSpectrumDialog)
        lo, hi = dialog.mass_range
        assert 26.4 < lo < 26.6
        assert 27.4 < hi < 27.6
        expected = intensity[(axis >= 26.5) & (axis <= 27.5)]
        np.testing.assert_allclose(
            dialog.panel._current_spectrum, expected, rtol=1e-6
        )
        assert "m/z" in dialog.windowTitle()
        record = window.properties_panel.current_record
        assert record.operation_key == "spectrum_spawn"
        assert dict(record.parameters)["Source"] == "Box selection"
        assert dict(record.results)["Open sub-spectra"] == 1

    def test_spawn_without_selection_uses_visible_window(self):
        window, axis, _intensity = _window_with_spectrum()
        window._spectrum_panel.set_view_limits(xlim=(20.0, 40.0))

        window._on_spawn_subspectrum()

        dialog = window._subspectrum_dialogs[0]
        lo, hi = dialog.mass_range
        assert lo >= 20.0
        assert hi <= 40.0
        record = window.properties_panel.current_record
        assert dict(record.parameters)["Source"] == "Visible window"

    def test_spawn_without_spectrum_warns_and_spawns_nothing(self):
        window = MainWindow()
        window._on_spawn_subspectrum()
        assert window._subspectrum_dialogs == []

    def test_spawn_requires_at_least_two_points(self):
        window = MainWindow()
        window._spec_mass_axis = np.linspace(0.0, 100.0, 1001)
        window._spec_intensity = np.ones(1001)
        window._last_box_selection = (27.0, 27.0)
        window._on_spawn_subspectrum()
        assert window._subspectrum_dialogs == []

    def test_box_selection_cleared_on_dataset_reset(self):
        window, _axis, _intensity = _window_with_spectrum()
        window._on_mass_selected(27.0, 0.5)
        assert window._last_box_selection is not None
        window._reset_dataset_analysis_state()
        assert window._last_box_selection is None
