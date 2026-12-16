"""Preprocessed RAW cubes cannot silently recover original unprocessed events."""
from pathlib import Path
import runpy
import time
from types import SimpleNamespace

import numpy as np
import pytest
from qtpy.QtCore import QThread, Signal
from qtpy.QtTest import QTest

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.io.phi_raw_reader import PhiRawReader
from tof_sims_studio.core.preprocessing.crop import apply_mask_to_dataset
from tof_sims_studio.core.preprocessing.mass_filter import filter_mass_range, filter_mass_windows
from tof_sims_studio.core.preprocessing.normalization import normalize_tic, normalize_roi
from tof_sims_studio.ui.main_window import MainWindow


@pytest.mark.parametrize("operation", [
    lambda data: apply_mask_to_dataset(data, np.array([[True, False]])),
    normalize_tic,
    lambda data: normalize_roi(data, roi_mask=np.array([[True, False]])),
    lambda data: filter_mass_range(data, low=50., high=52.),
    lambda data: filter_mass_windows(data, windows=[(50., 52.)]),
])
def test_preprocessing_model_marks_original_raw_counts_incompatible(operation):
    source = SpectrumDataset(metadata=DatasetMetadata.from_phi_raw({}), mass_axis=np.array([51., 54.]),
                             spectra_cube=np.ones((1, 1, 2, 2)))
    processed = operation(source)
    assert not processed.raw_event_compatible
    assert source.raw_event_compatible
    assert not normalize_tic(processed).raw_event_compatible


@pytest.mark.parametrize("operation", ["crop", "normalize", "mass_filter"])
def test_processed_mapping_keeps_current_cube_and_disables_event_actions(
        qapp, tmp_path, monkeypatch, operation):
    fixture_path = Path(__file__).parents[1] / "test_pipeline" / "test_report_volume_windows.py"
    writer = runpy.run_path(str(fixture_path))["_write_depth"]
    path = writer(tmp_path / "source.raw", [[(51., 0, 0)] * 2 + [(51., 1, 0)] * 3
                                          + [(54., 2, 0)] * 4])
    window = MainWindow()
    window._controller._dataset = PhiRawReader().read(path, n_mass_bins=1000)
    # The actual preprocessing signal still invalidates worker/cache state;
    # rendering the TIC itself is outside this mapping/count regression.
    monkeypatch.setattr(window, "_display_dataset", lambda *args, **kwargs: None)
    monkeypatch.setattr(window, "_show_main_view", lambda *args: None)
    images = []
    canvas = SimpleNamespace(add_image=lambda image, **kwargs: images.append(image))
    monkeypatch.setattr(window, "_ensure_napari_canvas", lambda: canvas)
    requests = []

    def unexpected_worker(*args, **kwargs):
        requests.append((args, kwargs))
        raise AssertionError("original RAW must not be re-read after preprocessing")

    monkeypatch.setattr("tof_sims_studio.workers.ion_volume_worker.IonVolumeWorker", unexpected_worker)
    monkeypatch.setattr("tof_sims_studio.workers.depth_worker.DepthProfileWorker", unexpected_worker)
    monkeypatch.setattr("tof_sims_studio.workers.cross_section_worker.CrossSectionWorker", unexpected_worker)
    if operation == "crop":
        mask = np.zeros((4, 4), dtype=bool)
        mask[0, 0] = True
        window._controller.apply_crop(mask)
    elif operation == "normalize":
        window._controller.apply_normalize_tic()
    else:
        window._controller.apply_mass_filter(50., 52.)
    data = window._controller.dataset
    assert not data.raw_event_compatible
    mass = 54. if operation == "mass_filter" else 51.
    peak = {"mass": mass, "lo_mass": mass - .25, "hi_mass": mass + .25}
    monkeypatch.setattr(window, "_selected_peak", lambda: peak)
    window._on_peak_row_selected()
    assert window._map_btn.isEnabled()
    assert not window._depth_btn.isEnabled()
    assert not window._peak3d_btn.isEnabled()
    assert "Reopen" in window._depth_btn.toolTip()
    window._generate_mapping_for_selected()
    assert len(images) == 1
    np.testing.assert_array_equal(images[0], data.get_ion_image(mass, .25))
    if operation == "crop":
        assert images[0][0, :3].tolist() == [2., 0., 0.]
    elif operation == "normalize":
        assert images[0][0, :3].tolist() == [1., 1., 0.]
    else:
        assert not images[0].any()
    assert "histogram" in window._status_bar.currentMessage()
    window._generate_depth_for_selected()
    window._generate_3d_for_selected()
    window._start_ion_volume(mass, "processed", "3d")
    window._on_cross_section()
    assert "Reopen" in window._status_bar.currentMessage()
    assert requests == []
    # Reloading goes through the real LoadWorker and resets model eligibility.
    window._controller.load_file(path)
    deadline = time.monotonic() + 10
    while window._controller._load_worker is not None and time.monotonic() < deadline:
        qapp.processEvents()
        QTest.qWait(5)
    assert window._controller._load_worker is None
    assert window._controller.dataset.raw_event_compatible
    window._on_peak_row_selected()
    assert window._depth_btn.isEnabled()
    assert window._peak3d_btn.isEnabled()
    window._controller._dataset = None
    window.close()


def test_non_raw_depth_cube_cannot_start_raw_cross_section(monkeypatch):
    window = MainWindow()
    metadata = DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile"})
    metadata.source_path = "independent.npz"
    window._controller._dataset = SpectrumDataset(metadata=metadata)
    monkeypatch.setattr(window, "_prompt_form", lambda *args: pytest.fail("must stop before prompt"))
    window._on_cross_section()
    assert window._cross_section_worker is None
    assert "RAW" in window._status_bar.currentMessage()
    window._controller._dataset = None
    window.close()


@pytest.mark.parametrize("language,scope", [("en", "original RAW file"), ("zh_CN", "原始 RAW 文件")])
def test_autoanalysis_discloses_original_file_scope(monkeypatch, tmp_path, language, scope):
    class Worker(QThread):
        result_ready = Signal(str, object)
        error_occurred = Signal(str, str)

        def __init__(self, *args):
            super().__init__(args[-1])

        def start(self):
            pass

    monkeypatch.setattr("tof_sims_studio.ui.auto_analysis_handlers.AutoAnalysisWorker", Worker)
    window = MainWindow(language=language)
    records = []
    monkeypatch.setattr(window, "_publish_ui_record", lambda **record: records.append(record))
    path = tmp_path / "source.raw"
    window._run_auto_analysis(path, tmp_path)
    assert scope in window._status_bar.currentMessage()
    assert records[0]["parameters"] == {"Source": str(path), "Current preprocessing included": False}
    assert records[0]["provenance"]["Input"] == "Original RAW event records"
    window.close()
