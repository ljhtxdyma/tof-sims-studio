"""Integration tests for UI components together."""

import os

import pytest

from tof_sims_studio.ui.main_window import MainWindow

# These assertions dereference the shared napari canvas, which requires a real
# OpenGL context; the offscreen platform cannot create one and MainWindow
# degrades to the no-viewer path there. Native window runs provide evidence.
requires_window_gl = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen",
    reason="asserts napari canvas layers; offscreen has no OpenGL context",
)


class TestUIIntegration:
    @requires_window_gl
    def test_window_components_connected(self):
        """All components should be accessible from main window."""
        window = MainWindow()
        assert window.napari_canvas is not None
        assert window.spectrum_panel is not None
        assert window.project_explorer is not None
        assert window.properties_panel is not None

    def test_metadata_displayed_after_load(self, sample_raw_small):
        """Metadata should be in properties panel after load."""
        window = MainWindow()
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
        reader = PhiRawReader()
        dataset = reader.read(sample_raw_small, n_mass_bins=100)
        window._on_dataset_loaded(dataset)

        text = window.properties_panel.text_area.toPlainText()
        assert "Instrument" in text
        assert "nanoTOF" in text
        import_record = next(
            record
            for record in window.properties_panel.records
            if record.operation_key == "data_import"
        )
        assert dict(import_record.results)["Mass bins"] == 100
        assert dict(import_record.provenance)["Parser"] == "PHI RAW reader"

    @requires_window_gl
    def test_tic_image_displayed_after_load(self, sample_raw_small):
        """TIC image should be in napari canvas after load."""
        window = MainWindow()
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
        reader = PhiRawReader()
        dataset = reader.read(sample_raw_small, n_mass_bins=100)
        window._on_dataset_loaded(dataset)

        assert len(window.napari_canvas.viewer.layers) == 1
        assert window.napari_canvas.viewer.layers[0].name.startswith("TIC")

    def test_spectrum_displayed_after_load(self, sample_raw_small):
        """Total spectrum should be plotted after load."""
        window = MainWindow()
        from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
        reader = PhiRawReader()
        dataset = reader.read(sample_raw_small, n_mass_bins=100)
        window._on_dataset_loaded(dataset)

        lines = window.spectrum_panel.ax.get_lines()
        assert len(lines) == 1
