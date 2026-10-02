"""Peak-window edits must not replay counts from another integration request."""
from types import SimpleNamespace
from copy import deepcopy

import numpy as np
import pytest
from qtpy.QtCore import QThread, Signal
from qtpy.QtTest import QTest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QDialog

from tof_sims_studio.core.annotation.calibration import MassCalibrationFit
from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.ui.main_window import MainWindow


@pytest.fixture
def volume_window(monkeypatch):
    requests = []

    class FakeVolumeWorker(QThread):
        result_ready = Signal(object)
        error_occurred = Signal(str)
        progress_update = Signal(str)

        def __init__(self, path, mass, tolerance, parent=None, *, calibration=None,
                     display_bounds=None):
            super().__init__(parent)
            self.calibration = deepcopy(calibration)
            self.display_bounds = display_bounds
            self.integration_evidence = None
            requests.append((path, mass, tolerance, self))

        def start(self):
            pass

    monkeypatch.setattr(
        "tof_sims_studio.workers.ion_volume_worker.IonVolumeWorker", FakeVolumeWorker
    )
    window = MainWindow()
    metadata = DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile"})
    metadata.source_path = "sample.raw"
    window._controller._dataset = SpectrumDataset(metadata=metadata)
    displayed = []
    monkeypatch.setattr(window, "_show_ion_volume", lambda *args: displayed.append(args))
    # Keep this wiring test independent of action-state dataset requirements.
    monkeypatch.setattr(window, "_update_action_states", lambda: None)
    yield window, requests, displayed
    window._controller._dataset = None
    window.close()


def test_identical_request_reuses_volume_for_different_view(volume_window):
    window, requests, displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    volume = SimpleNamespace(mass=69.0, warnings=())
    requests[-1][3].result_ready.emit(volume)

    window._start_ion_volume(69.0, "Ga relabelled", "3d", tolerance=0.25)

    assert len(requests) == 1
    assert displayed[-1] == (volume, "Ga relabelled", "3d")


def test_open_volume_source_retires_late_raw_volume_and_cache(volume_window, tmp_path):
    window, requests, displayed = volume_window
    window._start_ion_volume(51., "Raw", "3d")
    worker = requests[-1][3]
    worker.result_ready.emit(SimpleNamespace(mass=51., warnings=()))
    displayed.clear()
    path = tmp_path / "independent.npz"
    np.savez(path, data=np.ones((2, 4, 4)), peak_label="Independent")
    window._load_volume_source(path)
    worker.result_ready.emit(SimpleNamespace(mass=51., warnings=()))
    assert window._ion_volume_worker is None
    assert window._ion_volume_cache is None
    assert displayed == []
    assert window._active_path == path
    # The retained RAW dataset can still start a fresh explicit request.
    window._start_ion_volume(51., "Raw again", "3d")
    assert len(requests) == 2


def test_failed_volume_source_open_preserves_pending_raw_result(volume_window, tmp_path, monkeypatch):
    window, requests, displayed = volume_window
    window._start_ion_volume(51., "Raw", "3d")
    worker = requests[-1][3]

    def fail(_path):
        raise ValueError("bad volume")

    monkeypatch.setattr("tof_sims_studio.core.volume.open_volume_data_source", fail)
    window._load_volume_source(tmp_path / "invalid.npz")
    assert window._ion_volume_worker is worker
    volume = SimpleNamespace(mass=51., warnings=())
    worker.result_ready.emit(volume)
    assert displayed == [(volume, "Raw", "3d")]
    assert window._ion_volume_cache is not None


@pytest.mark.parametrize("mass,tolerance", [(69.0, 0.01), (69.01, 0.25)])
def test_changed_window_runs_new_integration(volume_window, mass, tolerance):
    window, requests, _displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    requests[-1][3].result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))

    window._start_ion_volume(mass, "Ga", "map", tolerance=tolerance)

    assert len(requests) == 2
    assert requests[-1][1:3] == (mass, tolerance)


@pytest.mark.parametrize("invalidation", ["_clear_spectrum", "_invalidate_peak_analysis",
                                          "_reset_dataset_analysis_state"])
def test_revision_invalidation_rejects_late_volume(volume_window, invalidation):
    window, requests, displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    worker = requests[-1][3]
    worker.result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))
    displayed.clear()

    getattr(window, invalidation)()
    worker.result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))

    assert window._ion_volume_cache is None
    assert displayed == []
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    assert len(requests) == 2


def test_new_generation_never_reuses_old_volume(volume_window):
    window, requests, _displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    requests[-1][3].result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))
    window._dataset_generation += 1

    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)

    assert len(requests) == 2


def test_changed_source_path_never_reuses_old_volume(volume_window):
    window, requests, _displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    requests[-1][3].result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))
    window._controller.dataset.metadata.source_path = "replacement.raw"

    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)

    assert len(requests) == 2
    assert requests[-1][0] == "replacement.raw"


def test_cache_keeps_request_mass_instead_of_result_mass(volume_window):
    window, requests, displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map", tolerance=0.25)
    volume = SimpleNamespace(mass=68.999999, warnings=())
    requests[-1][3].result_ready.emit(volume)

    window._start_ion_volume(69.0, "Ga", "3d", tolerance=0.25)

    assert len(requests) == 1
    assert displayed[-1] == (volume, "Ga", "3d")


def test_fit_change_rejects_late_result_and_prevents_cache_reuse(volume_window):
    window, requests, displayed = volume_window
    window._start_ion_volume(69.0, "Ga", "map")
    old_worker = requests[-1][3]
    old_worker.result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))
    displayed.clear()
    window._display_mass_calibration = {
        "status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0,
    }
    old_worker.result_ready.emit(SimpleNamespace(mass=69.0, warnings=()))
    assert displayed == []

    window._start_ion_volume(69.0, "Ga", "map")
    assert len(requests) == 2
    assert requests[-1][3].calibration == window._display_mass_calibration
    window._display_mass_calibration["sqrt_slope"] = 3.0
    assert requests[-1][3].calibration["sqrt_slope"] == 2.0


def test_explicit_window_endpoints_are_part_of_cache_identity(volume_window):
    window, requests, _displayed = volume_window
    first = (50.75, 51.25)
    second = (float(np.nextafter(first[0], np.inf)), first[1])
    window._start_ion_volume(51.0, "ion", "map", display_bounds=first)
    requests[-1][3].result_ready.emit(SimpleNamespace(mass=51.0, warnings=()))
    window._start_ion_volume(51.0, "ion", "map", display_bounds=second)
    assert len(requests) == 2
    assert requests[-1][3].display_bounds == second


@pytest.mark.parametrize("mode", ["map", "3d"])
@pytest.mark.parametrize("has_cube", [False, True])
def test_peak_buttons_preserve_exact_window_for_depth_volume(
    volume_window, monkeypatch, mode, has_cube,
):
    window, requests, _displayed = volume_window
    window.controller.dataset.metadata.is_depth_profile = True
    if has_cube:
        window.controller.dataset.spectra_cube = np.ones((1, 1, 1, 2))
    bounds = (50.75000000000001, 51.24999999999999)
    peak = {"mass": 51.0, "lo_mass": bounds[0], "hi_mass": bounds[1]}
    monkeypatch.setattr(window, "_selected_peak", lambda: peak)
    button = window._map_btn if mode == "map" else window._peak3d_btn
    button.setEnabled(True)
    QTest.mouseClick(button, Qt.LeftButton)
    assert len(requests) == 1
    assert requests[0][3].display_bounds == bounds
    assert window._ion_volume_mode == mode


def test_integration_evidence_is_published_with_source_window_and_cycle_counts(volume_window):
    window, requests, _displayed = volume_window
    calibration = {"status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0}
    window._display_mass_calibration = calibration
    window._start_ion_volume(204.0, "ion", "3d", tolerance=1.0)
    worker = requests[-1][3]
    evidence = {
        "integration": {"display_window": [203.0, 205.0], "source_window": [50.75, 51.25],
                        "method": "inclusive_raw_event_mass_bounds", "calibration": calibration},
        "cycle_indices": [0, 7], "tic_by_cycle": [2, 3], "warnings": [],
        "segmentation": {"status": "measured"},
    }
    worker.integration_evidence = evidence
    worker.result_ready.emit(SimpleNamespace(mass=51.0, warnings=()))
    record = window.properties_panel.current_record
    assert record.operation_key == "ion_volume"
    assert dict(record.parameters)["Mass interval"] == [203.0, 205.0]
    assert dict(record.parameters)["Source mass axis"] == [50.75, 51.25]
    assert dict(record.parameters)["Calibration"] == calibration
    assert dict(record.results) == {"Counts": 5, "Cycles": 2}
    assert record.evidence_rows == ((0, 2), (7, 3))
    assert dict(record.provenance)["Evidence"] == evidence


def test_automatic_annotation_replaces_fit_from_original_axis(volume_window):
    window, requests, displayed = volume_window
    window._display_mass_calibration = {"status": "applied", "sqrt_slope": 9.0,
                                        "sqrt_intercept": 1.0}
    window._start_ion_volume(204.0, "old", "map")
    old_worker = requests[-1][3]
    annotation = SimpleNamespace(
        mass_axis=np.array([40.0, 80.0, 120.0]), intensity=np.ones(3),
        peaks=[], peak_list=None, polarity="Positive",
        calibration={"status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0},
    )
    window._on_annotation_ready(annotation)
    assert window._display_mass_calibration == annotation.calibration
    assert window._ion_volume_cache is None
    old_worker.result_ready.emit(SimpleNamespace(mass=204.0, warnings=()))
    assert displayed == []
    annotation.calibration["sqrt_slope"] = 3.0
    assert window._display_mass_calibration["sqrt_slope"] == 2.0
    annotation.calibration = {"status": "not_applied"}
    window._on_annotation_ready(annotation)
    assert window._display_mass_calibration == {"status": "not_applied"}


def test_consecutive_manual_fits_compose_and_dataset_reset_clears_fit(volume_window, monkeypatch):
    window, _requests, _displayed = volume_window
    raw_axis = np.array([10.0, 20.0])
    window._spec_mass_axis = raw_axis.copy()
    window._spec_intensity = np.ones(2)
    fit = MassCalibrationFit(sqrt_slope=2.0, sqrt_intercept=0.125,
                             rms_residual_ppm=0.0, n_points=2, residuals_da=())
    dialog = SimpleNamespace(fit=fit, list_source=None,
                             exec=lambda: QDialog.Accepted,
                             reference_pairs=lambda: [(12.0, "C"), (27.0, "Al")])
    monkeypatch.setattr("tof_sims_studio.ui.main_window.MassCalibrationDialog", lambda **_kw: dialog)
    window._on_calibration_dialog()
    window._on_calibration_dialog()
    np.testing.assert_allclose(window._spec_mass_axis, fit.apply(fit.apply(raw_axis)))
    assert window._display_mass_calibration["sqrt_slope"] == 4.0
    assert window._display_mass_calibration["sqrt_intercept"] == 0.375
    expected = deepcopy(window._display_mass_calibration)
    window._reset_dataset_analysis_state(preserve_calibration=True)
    assert window._display_mass_calibration == expected
    window._reset_dataset_analysis_state()
    assert window._display_mass_calibration == {"status": "not_applied"}


def test_invalid_manual_fit_is_reported_without_slot_exception_or_mutation(volume_window, monkeypatch):
    window, _requests, _displayed = volume_window
    original = np.array([10.0, 20.0])
    window._spec_mass_axis = original.copy()
    fit = SimpleNamespace(sqrt_slope=0.0, sqrt_intercept=0.0)
    dialog = SimpleNamespace(fit=fit, exec=lambda: QDialog.Accepted)
    monkeypatch.setattr("tof_sims_studio.ui.main_window.MassCalibrationDialog", lambda **_kw: dialog)
    action = window._ui_actions["mass_calibration"]
    action.setEnabled(True)
    action.trigger()
    assert window.properties_panel.current_record.status == "error"
    assert window._display_mass_calibration == {"status": "not_applied"}
    np.testing.assert_array_equal(window._spec_mass_axis, original)


@pytest.mark.parametrize("calibration", [
    {"status": "applied", "sqrt_slope": 0.0, "sqrt_intercept": 0.0},
    {"status": "applied", "sqrt_intercept": 0.0},
])
def test_invalid_automatic_fit_preserves_current_axis_and_reports_failure(volume_window, calibration):
    window, _requests, _displayed = volume_window
    original = np.array([10.0, 20.0])
    window._spec_mass_axis = original.copy()
    window._on_annotation_ready(SimpleNamespace(calibration=calibration, polarity="Positive"))
    assert window.properties_panel.current_record.status == "error"
    assert window._display_mass_calibration == {"status": "not_applied"}
    np.testing.assert_array_equal(window._spec_mass_axis, original)


@pytest.mark.parametrize("suffix,is_raw", [
    (".raw", True), (".RAW", True), (".npz", False), (".h5", False), (".imzML", False),
])
def test_depth_click_routes_respect_raw_source_format(volume_window, monkeypatch, suffix, is_raw):
    window, requests, _displayed = volume_window
    data = window.controller.dataset
    data.metadata.source_path = "cycle-stack" + suffix
    data.metadata.is_depth_profile = True
    data.metadata.n_cycles = 2
    data.mass_axis = np.array([12.0, 23.0, 28.0])
    data.spectra_cube = np.arange(24, dtype=float).reshape(2, 2, 2, 3)
    peak = {"peak_id": 1, "mass": 23.0, "lo_mass": 22.75, "hi_mass": 23.25}
    monkeypatch.setattr(window, "_selected_peak", lambda: peak)
    monkeypatch.setattr(window, "_current_cycle", lambda: 1)
    images = []
    canvas = SimpleNamespace(add_image=lambda image, **kwargs: images.append((image, kwargs)))
    monkeypatch.setattr(window, "_ensure_napari_canvas", lambda: canvas)
    monkeypatch.setattr(window, "_show_main_view", lambda _name: None)
    depth_requests = []

    class FakeDepthWorker(QThread):
        result_ready = Signal(object)
        error_occurred = Signal(str)
        progress_update = Signal(str)
        progress_percent = Signal(int)

        def __init__(self, path, parent=None, *, windows=None, calibration=None):
            super().__init__(parent)
            depth_requests.append(str(path))

        def start(self):
            pass

    monkeypatch.setattr("tof_sims_studio.workers.depth_worker.DepthProfileWorker", FakeDepthWorker)
    window._on_peak_row_selected()
    assert window._map_btn.isEnabled()
    assert window._depth_btn.isEnabled() is is_raw
    assert window._peak3d_btn.isEnabled() is is_raw
    assert window._ui_actions["generate_mapping"].isEnabled()
    assert window._ui_actions["generate_depth"].isEnabled() is is_raw
    assert window._ui_actions["generate_3d"].isEnabled() is is_raw
    QTest.mouseClick(window._map_btn, Qt.LeftButton)
    QTest.mouseClick(window._depth_btn, Qt.LeftButton)
    QTest.mouseClick(window._peak3d_btn, Qt.LeftButton)

    if is_raw:
        assert len(requests) == 2
        assert [request[0] for request in requests] == [data.metadata.source_path] * 2
        assert all(request[3].display_bounds == (22.75, 23.25) for request in requests)
        assert depth_requests == [data.metadata.source_path]
        assert not images
    else:
        assert len(images) == 1
        np.testing.assert_array_equal(images[0][0], data.spectra_cube[1, :, :, 1])
        assert "cycle 1" in images[0][1]["name"]
        # Shortcuts/direct callers must obey the same boundary as disabled buttons.
        window._ui_actions["generate_depth"].trigger()
        window._ui_actions["generate_3d"].trigger()
        window._generate_depth_for_selected()
        window._generate_3d_for_selected()
        window._start_ion_volume(23.0, "ion", "3d")
        assert requests == []
        assert depth_requests == []
