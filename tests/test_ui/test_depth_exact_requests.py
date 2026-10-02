"""Selected depth actions preserve exact counts, request identity and overlay axes."""
from copy import deepcopy
from pathlib import Path
import runpy
import time
from types import SimpleNamespace

import numpy as np
import pytest
from qtpy.QtCore import QThread, Signal, Qt
from qtpy.QtTest import QTest
from qtpy.QtWidgets import QInputDialog

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.ui.main_window import MainWindow


def _summary(counts=(2, 4), interval=2.):
    return SimpleNamespace(counts_by_cycle={"selected": np.array(counts)},
                           sputter_interval_s=interval, segmentation={}, warnings=[])


@pytest.fixture
def depth_window(monkeypatch):
    requests = []

    class Worker(QThread):
        result_ready = Signal(object)
        error_occurred = Signal(str)
        progress_update = Signal(str)
        progress_percent = Signal(int)

        def __init__(self, path, parent=None, *, windows, calibration):
            super().__init__(parent)
            self.windows = deepcopy(windows)
            self.calibration = deepcopy(calibration)
            self.integration_evidence = None
            requests.append(self)

        def start(self):
            pass

    monkeypatch.setattr("tof_sims_studio.workers.depth_worker.DepthProfileWorker", Worker)
    window = MainWindow()
    meta = DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile"})
    meta.source_path = "depth.raw"
    window._controller._dataset = SpectrumDataset(metadata=meta)
    selection = {"mass": 51., "lo_mass": 50.75, "hi_mass": 51.25, "ion_label": "A"}
    monkeypatch.setattr(window, "_selected_peak", lambda: selection)
    yield window, requests, selection
    window._controller._dataset = None
    window.close()


def test_request_freezes_peak_label_and_exact_endpoints(depth_window):
    window, requests, peak = depth_window
    window._generate_depth_for_selected()
    assert requests[-1].windows == [("selected", 50.75, 51.25)]
    peak.update(mass=54., ion_label="B", lo_mass=53.75, hi_mass=54.25)
    requests[0].result_ready.emit(_summary())
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, [2, 4])
    assert window._depth_curve_entries[0]["label"] == "A"


@pytest.mark.parametrize("change", ["window", "fit", "source", "generation"])
def test_cache_requires_identical_request(depth_window, change):
    window, requests, peak = depth_window
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary())
    window._generate_depth_for_selected()
    assert len(requests) == 1
    if change == "window":
        peak["hi_mass"] += .01
    elif change == "fit":
        window._display_mass_calibration = {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": 0.}
    elif change == "source":
        window._controller.dataset.metadata.source_path = "other.raw"
    else:
        window._dataset_generation += 1
    window._generate_depth_for_selected()
    assert len(requests) == 2
    requests[0].result_ready.emit(_summary((99, 99)))
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, [2, 4])


@pytest.mark.parametrize("boundary", ["_invalidate_peak_analysis", "_reset_dataset_analysis_state",
                                    "_clear_spectrum", "_cancel_active_task"])
def test_late_depth_result_cannot_cross_boundary(depth_window, boundary):
    window, requests, _peak = depth_window
    window._generate_depth_for_selected()
    getattr(window, boundary)()
    requests[0].result_ready.emit(_summary())
    assert window._depth_summary_cache is None
    assert window._depth_curve_requests == []
    assert window._depth_panel._current_mass_axis is None


def test_cached_replay_retires_different_pending_request(depth_window):
    window, requests, peak = depth_window
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary())
    peak["hi_mass"] = 52.
    window._generate_depth_for_selected()
    assert not window._task_progress.isHidden()
    peak["hi_mass"] = 51.25
    window._generate_depth_for_selected()
    assert window._task_progress.isHidden()
    assert window._cancel_task_button.isHidden()
    requests[1].result_ready.emit(_summary((99, 99)))
    assert len(requests) == 2
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, [2, 4])


def test_open_imported_volume_retires_pending_raw_depth(depth_window, tmp_path):
    window, requests, _peak = depth_window
    window._generate_depth_for_selected()
    path = tmp_path / "independent.npz"
    np.savez(path, data=np.ones((2, 4, 4)), peak_label="Independent", peak_mass=27.)
    window._load_volume_source(path)
    requests[0].result_ready.emit(_summary())
    assert window._depth_summary_cache is None
    assert window._depth_curve_requests == []
    assert window._depth_panel._current_mass_axis is None
    assert window._active_path == path


def test_no_explicit_window_preserves_depth_fallback(depth_window):
    window, requests, peak = depth_window
    peak.pop("lo_mass")
    peak.pop("hi_mass")
    window._generate_depth_for_selected()
    assert requests[0].windows == [("selected", 50.6, 51.4)]


def test_overlay_sputter_rate_replots_every_curve_once(depth_window, monkeypatch):
    window, requests, peak = depth_window
    window._depth_overlay_mode = True
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary((0, 4)))
    peak.update(mass=54., ion_label="B", lo_mass=53.75, hi_mass=54.25)
    window._generate_depth_for_selected()
    requests[1].result_ready.emit(_summary((3, 6)))
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *args: (5., True))
    window._on_set_sputter_rate()
    assert len(window._depth_curve_requests) == 2
    assert len(window._depth_curve_entries) == 2
    assert len(window._depth_panel._overlay_lines) == 1
    np.testing.assert_array_equal(window._depth_panel._current_mass_axis, [0, 10])
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, [0, 4])
    np.testing.assert_array_equal(window._depth_panel._overlay_lines[0].get_xdata(), [0, 10])
    np.testing.assert_array_equal(window._depth_panel._overlay_lines[0].get_ydata(), [3, 6])
    assert window._depth_overlay_mode


def test_clear_overlay_cannot_reappear_after_rate_change(depth_window, monkeypatch):
    window, requests, peak = depth_window
    window._depth_overlay_mode = True
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary())
    peak.update(mass=54., ion_label="B", lo_mass=53.75, hi_mass=54.25)
    window._generate_depth_for_selected()
    requests[1].result_ready.emit(_summary((3, 6)))
    window._on_clear_overlays()
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *args: (5., True))
    window._on_set_sputter_rate()
    assert window._depth_panel._overlay_lines == []
    assert len(window._depth_curve_requests) == 1
    assert len(window._depth_curve_entries) == 1
    assert window._depth_curve_entries[0]["label"] == "A"
    assert not any(text.get_text() == "B" for text in window._depth_panel.ax.texts)
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, [2, 4])


def test_clear_overlay_retires_pending_overlay_request(depth_window):
    window, requests, peak = depth_window
    window._depth_overlay_mode = True
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary())
    peak.update(mass=54., ion_label="B", lo_mass=53.75, hi_mass=54.25)
    window._generate_depth_for_selected()
    window._on_clear_overlays()
    requests[1].result_ready.emit(_summary((3, 6)))
    assert window._depth_panel._overlay_lines == []
    assert len(window._depth_curve_requests) == 1
    assert window._depth_curve_entries[0]["label"] == "A"
    assert window._depth_worker is None
    assert window._task_progress.isHidden()


def test_different_calibration_overlay_replaces_old_axis(depth_window):
    window, requests, _peak = depth_window
    window._depth_overlay_mode = True
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary())
    window._display_mass_calibration = {"status": "applied", "sqrt_slope": 2., "sqrt_intercept": 0.}
    window._generate_depth_for_selected()
    requests[1].result_ready.emit(_summary((0, 0)))
    assert len(window._depth_curve_entries) == 1
    assert window._depth_panel._overlay_lines == []
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, [0, 0])


@pytest.mark.parametrize("language,prefix", [("en", "Interface candidates at"),
                                             ("zh_CN", "候选界面位置")])
def test_depth_markers_are_labeled_candidates(depth_window, monkeypatch, language, prefix):
    window, requests, _peak = depth_window
    window.set_language(language)
    logs = []
    monkeypatch.setattr(window._properties_panel, "log", logs.append)
    monkeypatch.setattr("tof_sims_studio.core.analysis.depth_axis.detect_interfaces",
                        lambda *args, **kwargs: SimpleNamespace(cycle_indices=np.array([1]),
                                                                depth_values=np.array([2.])))
    window._generate_depth_for_selected()
    requests[0].result_ready.emit(_summary())
    assert any(message.startswith(prefix) for message in logs)
    assert window._status_bar.currentMessage().startswith(prefix)


@pytest.mark.parametrize("mass,lo,hi,slope,expected", [
    (51., 50.75, 51.25, 1., [2, 4]),
    (52., 51.75, 52.25, 1., [0, 0]),
    (204., 203., 205., 2., [2, 4]),
])
def test_native_selected_depth_action_uses_exact_events(qapp, tmp_path, monkeypatch,
                                                        mass, lo, hi, slope, expected):
    fixture_path = Path(__file__).parents[1] / "test_pipeline" / "test_report_volume_windows.py"
    writer = runpy.run_path(str(fixture_path))["_write_depth"]
    raw = writer(tmp_path / "adjacent.raw", [[(51., 0, 0)] * 2 + [(54., 1, 0)] * 3,
                                           [(51., 0, 0)] * 4 + [(54., 1, 0)] * 6])
    window = MainWindow()
    meta = DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile"})
    meta.source_path = str(raw)
    window._controller._dataset = SpectrumDataset(metadata=meta)
    window._display_mass_calibration = ({"status": "not_applied"} if slope == 1 else
        {"status": "applied", "sqrt_slope": slope, "sqrt_intercept": 0.})
    peak = {"mass": mass, "lo_mass": lo, "hi_mass": hi, "ion_label": "Requested"}
    monkeypatch.setattr(window, "_selected_peak", lambda: peak)
    records = []
    monkeypatch.setattr(window, "_publish_operation", records.append)
    window._on_peak_row_selected()
    window.show()
    QTest.mouseClick(window._depth_btn, Qt.LeftButton)
    deadline = time.monotonic() + 10
    while window._depth_worker is not None and time.monotonic() < deadline:
        qapp.processEvents()
        QTest.qWait(5)
    assert window._depth_worker is None
    np.testing.assert_array_equal(window._depth_panel._current_spectrum, expected)
    assert len(records) == 1
    record = records[0]
    assert dict(record.parameters)["Mass interval"] == [lo, hi]
    np.testing.assert_allclose(dict(record.parameters)["Source mass axis"], np.array([lo, hi]) / slope**2)
    assert dict(record.results)["Counts"] == sum(expected)
    assert list(record.evidence_rows) == [(0, expected[0]), (1, expected[1])]
    window._controller._dataset = None
    window.close()


def test_invalid_depth_fit_is_reported_without_qt_slot_error(qapp, tmp_path, monkeypatch):
    window = MainWindow()
    meta = DatasetMetadata.from_phi_raw({"Acquire Type": "Phased Profile"})
    meta.source_path = str(tmp_path / "absent.raw")
    window._controller._dataset = SpectrumDataset(metadata=meta)
    window._display_mass_calibration = {"status": "applied", "sqrt_slope": 0., "sqrt_intercept": 0.}
    monkeypatch.setattr(window, "_selected_peak", lambda: {"mass": 51.})
    errors = []
    monkeypatch.setattr(window, "_on_error", errors.append)
    window._generate_depth_for_selected()
    deadline = time.monotonic() + 10
    while window._depth_worker is not None and time.monotonic() < deadline:
        qapp.processEvents()
        QTest.qWait(5)
    assert window._depth_worker is None
    assert len(errors) == 1 and "slope" in errors[0].lower()
    assert window._depth_summary_cache is None
    assert window._depth_panel._current_mass_axis is None
    window._controller._dataset = None
    window.close()
