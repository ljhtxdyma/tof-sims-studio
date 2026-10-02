"""End-to-end contracts for the streamlined user-interface state model."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import numpy as np

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.project_explorer import ProjectExplorer


def _dataset(*, dense: bool, cycles: int = 1) -> SpectrumDataset:
    axis = np.array([10.0, 20.0, 30.0, 40.0])
    metadata = DatasetMetadata(
        source_path="sample.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(3, 4),
        mass_range_amu=(10.0, 40.0),
        n_cycles=cycles,
        is_depth_profile=cycles > 1,
        raw_metadata={},
    )
    cube = np.ones((cycles, 3, 4, axis.size)) if dense else None
    return SpectrumDataset(metadata=metadata, mass_axis=axis if dense else None, spectra_cube=cube)


def test_dense_and_streamed_spectra_enable_only_executable_actions():
    dense_window = MainWindow()
    dense_window.controller._dataset = _dataset(dense=True)
    dense_window._spec_mass_axis = np.array([10.0, 20.0, 30.0, 40.0])
    dense_window._spec_intensity = np.array([1.0, 3.0, 2.0, 1.0])
    dense_window.spectrum_panel.plot_spectrum(
        dense_window._spec_mass_axis, dense_window._spec_intensity
    )
    dense_window._update_action_states()

    dense_keys = {
        "tic_normalize",
        "mass_filter",
        "roi_crop",
        "peak_search",
        "pca",
        "kmeans",
        "mcr",
        "rgb_overlay",
        "image_math",
        "topographic_strip",
        "linescan",
    }
    spectrum_keys = {
        "plot_reset",
        "plot_fit_y",
        "compound_id",
        "isotopes",
        "mass_calibration",
        "export_spectrum",
        "export_image",
        "clear_spectrum",
    }
    assert all(dense_window._ui_actions[key].isEnabled() for key in dense_keys)
    assert all(dense_window._ui_actions[key].isEnabled() for key in spectrum_keys)

    streamed_window = MainWindow()
    streamed_window.controller._dataset = _dataset(dense=False, cycles=3)
    streamed_window._spec_mass_axis = np.array([10.0, 20.0, 30.0, 40.0])
    streamed_window._spec_intensity = np.array([0.0, 8.0, 2.0, 0.0])
    streamed_window.spectrum_panel.plot_spectrum(
        streamed_window._spec_mass_axis, streamed_window._spec_intensity
    )
    streamed_window._update_action_states()

    assert all(not streamed_window._ui_actions[key].isEnabled() for key in dense_keys)
    assert all(streamed_window._ui_actions[key].isEnabled() for key in spectrum_keys)


def test_each_volume_button_dispatches_exactly_once(monkeypatch):
    window = MainWindow()
    expected = {
        "open_file",
        "open_folder",
        "load",
        "plot_depth",
        "save_view",
        "load_view",
        "open_compare_file",
        "open_compare_folder",
        "compare",
        "record",
        "export_mesh",
        "make_model",
    }
    assert set(window._volume_buttons) == expected
    assert set(window._volume_button_handlers) == expected

    for key in sorted(expected):
        button = window._volume_buttons[key]
        handler = Mock(name=f"volume_{key}")
        monkeypatch.setitem(window._volume_button_handlers, key, handler)
        button.setEnabled(True)

        button.click()

        handler.assert_called_once_with()
        assert button.text().strip()
        assert button.toolTip().strip()
        assert button.accessibleName().strip()
        assert button.accessibleDescription().strip()


def test_volume_prerequisite_states_and_fields_are_auditable():
    window = MainWindow()
    initially_enabled = {
        key for key, button in window._volume_buttons.items() if button.isEnabled()
    }
    assert initially_enabled == {
        "open_file", "open_folder", "open_compare_file", "open_compare_folder"
    }

    fields = (
        window._volume_peak_list,
        window._volume_downsample_combo,
        window._volume_crop_combo,
        window._volume_log_check,
        window._volume_render_combo,
        window._volume_opacity,
        window._volume_compare_peak_combo,
    )
    for field in fields:
        assert field.accessibleName().strip()
        assert field.toolTip().strip()
        assert field.accessibleDescription().strip()

    window._volume_source = Path("a.npz")
    window._volume_peak_list.addItem("Ga+")
    window._volume_compare_source = Path("b.npz")
    window._volume_compare_peak_combo.addItem("In+")
    window._current_volume_data = np.ones((2, 2, 2))
    window._update_volume_button_states()

    assert all(button.isEnabled() for button in window._volume_buttons.values())
    assert all(field.isEnabled() for field in fields)


def test_volume_render_labels_translate_without_changing_internal_values():
    window = MainWindow()
    assert [window._volume_render_combo.itemData(i) for i in range(2)] == [
        "attenuated_mip", "iso"
    ]
    english = [window._volume_render_combo.itemText(i) for i in range(2)]

    window.set_language("zh_CN")

    assert [window._volume_render_combo.itemData(i) for i in range(2)] == [
        "attenuated_mip", "iso"
    ]
    assert [window._volume_render_combo.itemText(i) for i in range(2)] != english


def test_project_explorer_only_advertises_supported_open_paths():
    explorer = ProjectExplorer()

    assert set(explorer.model().nameFilters()) == {
        "*.raw", "*.imzML", "*.h5", "*.hdf5", "*.npz"
    }
    for button in (explorer._open_btn, explorer._refresh_btn):
        assert button.icon().isNull()
        assert button.text().strip()
        assert button.toolTip().strip()
        assert button.accessibleName().strip()
        assert button.accessibleDescription().strip()
