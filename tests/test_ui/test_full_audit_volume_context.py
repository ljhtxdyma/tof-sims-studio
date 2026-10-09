"""Regression evidence for separate RAW/volume provenance and readable labels."""
import os
from types import SimpleNamespace

import numpy as np
import pytest
from qtpy.QtCore import Qt

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.napari_canvas import NapariCanvas

# Building a live NapariCanvas needs a real OpenGL context; offscreen cannot
# create one (native window runs provide the rendering evidence).
requires_window_gl = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen",
    reason="builds a live napari canvas; offscreen has no OpenGL context",
)


@pytest.fixture
def window(qapp, tmp_path):
    view = MainWindow(state_root=tmp_path / "state")
    raw = tmp_path / "source.raw"
    raw.write_bytes(b"raw identity fixture")
    view.controller._dataset = SpectrumDataset(
        metadata=DatasetMetadata(
            source_path=str(raw), instrument="Synthetic test", polarity="Positive",
            pixel_size_um=1.0, image_shape=(2, 3), mass_range_amu=(12.0, 16.0),
            n_cycles=1, is_depth_profile=False, raw_metadata={},
        ),
        mass_axis=np.array([12.0, 16.0]),
        spectra_cube=np.ones((1, 2, 3, 2)),
    )
    source = tmp_path / "channels.h5"
    source.write_bytes(b"volume identity fixture")
    view._volume_source = SimpleNamespace(source_path=str(source))
    view._active_path = source
    yield view
    view.close()
    qapp.processEvents()


def record(key, **kwargs):
    return OperationRecord.create(
        operation_key=key, title="Audit", status="success", summary="Audit", **kwargs
    )


def test_volume_channel_context_never_inherits_raw_revision(window):
    result = window._enrich_operation_record(record("volume_compare_overlay"))
    assert result.dataset_source == window._volume_source.source_path
    assert result.dataset == "channels.h5"
    assert result.dataset_id != window._dataset_id()
    assert result.input_revision_id == result.output_revision_id == ""


def test_raw_operation_still_uses_raw_after_volume_source_open(window):
    result = window._enrich_operation_record(record("peak_integration"))
    assert result.dataset_source == window.controller.dataset.metadata.source_path
    assert result.dataset == "source.raw"
    assert result.dataset_id == window._dataset_id()
    assert result.input_revision_id == result.output_revision_id == window._dataset_revision_id()


def test_compare_source_open_records_requested_input_not_previous_volume(window, tmp_path):
    source = tmp_path / "comparison.npz"
    result = window._enrich_operation_record(record(
        "volume_compare_source_open", parameters={"Source": str(source)}
    ))
    assert result.dataset_source == str(source)
    assert result.dataset == "comparison.npz"
    assert result.input_revision_id == ""


@pytest.mark.parametrize("rendered_source", ["raw", "volume"])
def test_volume_exports_retain_context_of_the_rendered_array(window, rendered_source):
    operation = record("peak_integration" if rendered_source == "raw" else "volume_channel_load")
    origin = window._enrich_operation_record(operation)
    fields = ("dataset", "dataset_source", "dataset_id", "input_revision_id", "output_revision_id")
    window._current_volume_context = {key: getattr(origin, key) for key in fields}
    window._volume_source = SimpleNamespace(source_path="later-unrendered.h5")
    for key in ("volume_mesh_export", "volume_make_model", "volume_turntable_export",
                "volume_view_preset_save", "volume_view_preset_load"):
        result = window._enrich_operation_record(record(key))
        assert {field: getattr(result, field) for field in fields} == window._current_volume_context


def test_dataset_reset_drops_rendered_volume_context(window):
    window._current_volume_context = {"dataset_source": "previous.raw"}
    window._current_volume_data = np.ones((2, 3, 4))
    window._reset_dataset_analysis_state()
    result = window._enrich_operation_record(record("volume_mesh_export"))
    assert window._current_volume_data is None
    assert result.dataset_source == result.dataset_id == result.input_revision_id == ""


def test_depth_curve_end_label_fits_native_figure_without_changing_counts(window):
    panel = window._depth_panel
    panel.figure.set_size_inches(6, 3)
    x, counts = np.arange(6), np.array([12, 15, 17, 19, 23, 25])
    panel.ax.plot(x, counts)
    panel.ax.set_xlim(0, 5)
    window._label_depth_curve_end("m/z 126.9045", "#0b76b7")
    panel._canvas.draw()
    bbox = panel.ax.texts[-1].get_window_extent(panel._canvas.get_renderer())
    extent = panel.figure.bbox
    assert extent.x0 <= bbox.x0 <= bbox.x1 <= extent.x1
    assert extent.y0 <= bbox.y0 <= bbox.y1 <= extent.y1
    np.testing.assert_array_equal(panel.ax.lines[-1].get_ydata(), counts)


@requires_window_gl
def test_orientation_labels_recover_after_scene_dpi_update(qapp):
    canvas = NapariCanvas()
    canvas.setAttribute(Qt.WA_ShowWithoutActivating, True)
    canvas.setWindowOpacity(0.0)
    canvas.resize(800, 600)
    try:
        canvas.add_volume(np.ones((6, 8, 10), dtype=np.float32))
        canvas.show()
        qapp.processEvents()
        visuals = canvas._qt_viewer.canvas._overlay_to_visual[canvas.viewer.axes]
        assert visuals
        for visual in visuals:
            visual.node.text.font_size = 30
            visual.node.text.anchors = ("center", "center")
        canvas._sync_axes_label_size()
        for visual in visuals:
            assert visual.node.text.font_size == pytest.approx(10)
            assert visual.node.text.anchors[0] == "left"
        assert canvas.viewer.dims.axis_labels == ("Z (slice)", "Y (px)", "X (px)")
    finally:
        canvas.close()
        qapp.processEvents()
