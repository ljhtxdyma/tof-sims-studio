"""UI tests for the 3D Make Model flow and orthogonal projection panel."""
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.volume_projections import VolumeProjectionPanel


def _write_peak_npz(tmp_path):
    volume = np.arange(3 * 4 * 5, dtype=np.float32).reshape(3, 4, 5)
    np.savez(
        tmp_path / "peak_ga.npz",
        data=volume,
        peak_index=np.array(1),
        peak_label=np.array("Ga+"),
        peak_mass=np.array(68.925),
        ion_mode=np.array("Positive"),
        source_file=np.array("synthetic.raw"),
        extracted_shape=np.array(volume.shape),
    )
    return volume


class _FakeCanvas:
    def __init__(self):
        self.volume = None
        self.name = None
        self.kwargs = None

    def clear_layers(self):
        return None

    def add_volume(self, data, *, name, contrast_limits=None, **kwargs):
        self.volume = data
        self.name = name
        self.kwargs = dict(kwargs)
        self.kwargs["contrast_limits"] = contrast_limits
        return SimpleNamespace(name=name)


def _window_with_rendered_volume(tmp_path):
    window = MainWindow()
    fake_canvas = _FakeCanvas()
    window._napari_canvas = fake_canvas
    window._load_volume_source(tmp_path)
    window._volume_peak_list.setCurrentRow(0)
    window._volume_downsample_combo.setCurrentText("1x")
    window._load_selected_volume()
    return window, fake_canvas


class TestMakeIsoModel:
    def test_make_model_button_registered_and_gated(self, tmp_path):
        _write_peak_npz(tmp_path)
        window = MainWindow()
        assert "make_model" in window._volume_buttons
        assert not window._volume_buttons["make_model"].isEnabled()
        window._load_volume_source(tmp_path)
        # Source loaded but nothing rendered yet -> Make Model stays disabled.
        assert not window._volume_buttons["make_model"].isEnabled()

    def test_make_model_renders_iso_with_dual_thresholds(self, tmp_path):
        volume = _write_peak_npz(tmp_path)
        window, fake_canvas = _window_with_rendered_volume(tmp_path)
        window._volume_iso_lower.setValue(20.0)
        window._volume_iso_upper.setValue(80.0)

        window._make_iso_model()

        display = np.log1p(volume)
        vmin, vmax = float(display.min()), float(display.max())
        span = vmax - vmin
        expected_threshold = vmin + 0.2 * span
        expected_ceiling = vmin + 0.8 * span
        assert fake_canvas.kwargs["rendering"] == "iso"
        assert fake_canvas.kwargs["iso_threshold"] == pytest.approx(expected_threshold)
        assert fake_canvas.kwargs["contrast_limits"][1] == pytest.approx(
            expected_ceiling
        )
        assert fake_canvas.volume.max() == pytest.approx(expected_ceiling)
        assert fake_canvas.name.endswith(" model")
        record = window.properties_panel.current_record
        assert record.operation_key == "volume_make_model"
        assert record.status == "success"
        assert dict(record.parameters)["Lower threshold (%)"] == 20.0
        assert dict(record.results)["Voxels above threshold"] > 0

    def test_make_model_rejects_inverted_thresholds(self, tmp_path):
        _write_peak_npz(tmp_path)
        window, fake_canvas = _window_with_rendered_volume(tmp_path)
        window._volume_iso_lower.setValue(80.0)
        window._volume_iso_upper.setValue(20.0)

        window._make_iso_model()

        record = window.properties_panel.current_record
        assert record.operation_key == "volume_make_model"
        assert record.status == "warning"
        assert record.issues[0].code == "volume_threshold_order"

    def test_make_model_without_volume_warns(self):
        window = MainWindow()
        window._make_iso_model()
        record = window.properties_panel.current_record
        assert record.operation_key == "volume_make_model"
        assert record.status == "warning"
        assert record.issues[0].code == "volume_not_rendered"


class TestVolumeProjectionPanel:
    def test_empty_state(self, qapp):
        panel = VolumeProjectionPanel()
        panel.set_volume(None)
        texts = [
            item
            for ax in panel._axes
            for item in ax.texts
        ]
        assert any("volume" in text.get_text().lower() for text in texts)
        assert all(not ax.images for ax in panel._axes)

    def test_set_volume_draws_three_max_projections(self, qapp):
        rng = np.random.default_rng(0)
        volume = rng.random((3, 4, 5), dtype=np.float32)
        panel = VolumeProjectionPanel()
        panel.set_volume(volume, label="Ga+")
        assert [len(ax.images) for ax in panel._axes] == [1, 1, 1]
        xy = panel._axes[0].images[0].get_array()
        xz = panel._axes[1].images[0].get_array()
        yz = panel._axes[2].images[0].get_array()
        np.testing.assert_allclose(xy, volume.max(axis=0))
        np.testing.assert_allclose(xz, volume.max(axis=1))
        np.testing.assert_allclose(yz, volume.max(axis=2))
        assert panel._axes[0].get_xlabel() == "Ga+"

    def test_retranslate_redraws_titles(self, qapp):
        panel = VolumeProjectionPanel()
        panel.set_volume(np.ones((2, 3, 4), dtype=np.float32))
        panel.retranslate(lambda text: f"zh:{text}")
        assert panel._axes[0].get_title() == "zh:XY (top)"

    def test_main_window_updates_and_clears_projections(self, tmp_path):
        volume = _write_peak_npz(tmp_path)
        window, _fake = _window_with_rendered_volume(tmp_path)
        panel = window._volume_projection_panel
        assert len(panel._axes[0].images) == 1
        np.testing.assert_allclose(
            panel._axes[0].images[0].get_array(),
            np.log1p(volume).max(axis=0),
            rtol=1e-5,
        )
        window._load_volume_source(tmp_path)  # reopening clears the render
        assert all(not ax.images for ax in panel._axes)
