"""Renderers share scientific windows, preserve evidence, and surface failures."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.pipeline import auto_analyze
from tof_sims_studio.pipeline.report_volume import load_report_calibration, report_volume_warnings
from tof_sims_studio.reporting import volume_render


@pytest.fixture
def fake_napari(monkeypatch):
    """Only the graphics lifecycle is replaced; no GUI thread is created."""
    thread = object()
    app = SimpleNamespace(thread=lambda: thread)
    monkeypatch.setitem(sys.modules, "qtpy.QtWidgets", SimpleNamespace(
        QApplication=SimpleNamespace(instance=lambda: app)))
    monkeypatch.setitem(sys.modules, "qtpy.QtCore", SimpleNamespace(
        QThread=SimpleNamespace(currentThread=lambda: thread),
        QEventLoop=lambda: SimpleNamespace(quit=lambda: None, exec=lambda: None),
        QTimer=SimpleNamespace(singleShot=lambda ms, callback: callback())))
    canvases = []

    class Canvas:
        def __init__(self):
            class Axes:
                # Like the real overlay model, this is an identity-hashable
                # key for the optional overlay-to-visual adapter.
                colored = True
                arrows = True

            camera = SimpleNamespace(angles=(0, 0, 0), center=(0, 0, 0), zoom=1.0)

            def set_view_direction(direction, *, up_direction):
                np.testing.assert_allclose(direction, np.full(3, -1 / np.sqrt(3)))
                assert up_direction == (1.0, 0.0, 0.0)
                camera.view_direction = tuple(direction)
                camera.up_direction = tuple(up_direction)

            camera.set_view_direction = set_view_direction
            self.viewer = SimpleNamespace(
                dims=SimpleNamespace(axis_labels=("0", "1", "2")),
                camera=camera, axes=Axes(), reset_view=lambda: None,
                text_overlay=SimpleNamespace(text="", visible=False, position="bottom_right",
                                             color=None, font_size=10, opacity=1.0),
                fit_to_view=lambda **kwargs: setattr(camera, "zoom", 1.0),
            )
            self.original_text_overlay = dict(vars(self.viewer.text_overlay))
            self.expected_axis_labels = self.viewer.dims.axis_labels
            self.closed = False
            canvases.append(self)
            self._qt_viewer = SimpleNamespace(canvas=SimpleNamespace(
                native=SimpleNamespace(width=lambda: 800, height=lambda: 600)))

        def show(self):
            pass

        def clear_layers(self):
            pass

        def add_volume(self, data, **kwargs):
            np.testing.assert_array_equal(data, np.ones((1, 2, 2)))
            assert kwargs["axis_labels"] == ("Z (sampled cycle)", "Y (px)", "X (px)")
            self.viewer.dims.axis_labels = kwargs["axis_labels"]
            self.expected_axis_labels = kwargs["axis_labels"]

        def screenshot(self, path):
            assert self.viewer.dims.axis_labels == self.expected_axis_labels
            assert vars(self.viewer.text_overlay) == self.original_text_overlay
            Path(path).write_bytes(b"synthetic graphics stub")

        def record_turntable(self, path, **kwargs):
            assert self.viewer.dims.axis_labels == ("Z", "Y", "X")
            assert self.viewer.text_overlay.visible is True
            assert self.viewer.text_overlay.text == "Z: sampled cycle\nX/Y: pixel index"
            Path(path).write_bytes(b"synthetic graphics stub")

        def close(self):
            self.closed = True

    monkeypatch.setitem(sys.modules, "tof_sims_studio.ui.napari_canvas",
                        SimpleNamespace(NapariCanvas=Canvas))
    yield
    # Check outside the renderer's cleanup exception handler, so a failed
    # restoration assertion cannot itself be swallowed as a cleanup error.
    for canvas in canvases:
        assert canvas.closed is True
        assert canvas.viewer.dims.axis_labels == canvas.expected_axis_labels
        assert vars(canvas.viewer.text_overlay) == canvas.original_text_overlay


@pytest.mark.parametrize("renderer", ["matplotlib", "napari"])
@pytest.mark.parametrize("outcome", ["rendered", "failed", "cancelled"])
def test_renderers_forward_window_fit_and_preserve_evidence(
    tmp_path, monkeypatch, fake_napari, renderer, outcome,
):
    peak = {"mass": 204.0, "intensity": 4.0, "lo_mass": 203.0, "hi_mass": 205.0}
    calibration = {"status": "applied", "sqrt_slope": 2.0, "sqrt_intercept": 0.0}
    evidence = {"integration": {"display_window": [203.0, 205.0],
                                "source_window": [50.75, 51.25],
                                "method": "inclusive_raw_event_mass_bounds",
                                "calibration": calibration},
                "cycle_indices": [0], "tic_by_cycle": [4], "segmentation": {},
                "warnings": ["synthetic segmentation warning"]}
    result = SimpleNamespace(volume=np.ones((1, 2, 2), dtype=np.uint32),
                             cycle_indices=np.array([0]))
    def cancel_check():
        return False

    def build(raw_path, actual_peak, **kwargs):
        assert raw_path == tmp_path / "sample.raw"
        assert actual_peak == peak
        assert kwargs["calibration"] == calibration
        assert kwargs["should_cancel"] is cancel_check
        assert kwargs["max_cycles"] == 3
        if outcome == "failed":
            raise ValueError("invalid scientific window")
        if outcome == "cancelled":
            raise AnalysisCancelled()
        return result, evidence

    module = auto_analyze if renderer == "matplotlib" else volume_render
    monkeypatch.setattr(module, "build_report_ion_volume", build)
    if renderer == "matplotlib":
        from tof_sims_studio.pipeline import figures
        monkeypatch.setattr(figures, "write_volume_figure", lambda *args, **kwargs: None)

    def render():
        if renderer == "matplotlib":
            return auto_analyze._write_ion_volume_artifacts(
                tmp_path, tmp_path / "sample.raw", [peak], calibration=calibration,
                max_cycles=3, should_cancel=cancel_check)
        return volume_render.render_napari_volume_artifacts(
            tmp_path / "sample.raw", tmp_path, peaks=[peak], calibration=calibration,
            max_cycles=3, should_cancel=cancel_check)

    if outcome == "cancelled":
        with pytest.raises(AnalysisCancelled):
            render()
        return
    records = render()
    assert len(records) == 1
    record = records[0]
    assert record["status"] == outcome
    if outcome == "failed":
        assert "invalid scientific window" in record["error"]
        assert "invalid scientific window" in report_volume_warnings(records)[0]
        assert not record.get("png") and not record.get("path")
    else:
        for key, value in evidence.items():
            assert record[key] == value
        assert record["total_counts"] == 4
        assert report_volume_warnings(records) == evidence["warnings"]


@pytest.mark.parametrize("calibration", [
    {"status": "applied", "sqrt_slope": 1.001, "sqrt_intercept": 0.02},
    {"status": "not_applied", "reason": "insufficient locks"},
])
def test_published_annotation_calibration_is_loaded_without_refitting(tmp_path, calibration):
    (tmp_path / "qc").mkdir()
    (tmp_path / "qc/peak_annotation.json").write_text(
        json.dumps({"mass_calibration": calibration}), encoding="utf-8")
    assert load_report_calibration(tmp_path) == calibration


@pytest.mark.parametrize("calibration", [{"status": "applied"}, {"status": "unknown"}, None])
def test_invalid_published_calibration_cannot_fall_back_to_header_axis(tmp_path, calibration):
    (tmp_path / "qc").mkdir()
    (tmp_path / "qc/peak_annotation.json").write_text(
        json.dumps({"mass_calibration": calibration}), encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        load_report_calibration(tmp_path)


@pytest.mark.parametrize("route", ["dense", "streaming", "depth"])
def test_all_report_routes_forward_the_published_annotation_fit(tmp_path, monkeypatch, route):
    calibration = {"status": "applied", "sqrt_slope": 1.001, "sqrt_intercept": 0.02}
    peak = {"mass": 51.0, "intensity": 4.0, "uncalibrated_mass": 50.0,
            "lo_mass": 50.8, "hi_mass": 51.2}
    (tmp_path / "qc").mkdir()
    (tmp_path / "qc/peak_annotation.json").write_text(
        json.dumps({"mass_calibration": calibration}), encoding="utf-8")
    metadata = SimpleNamespace(is_depth_profile=True, polarity="Positive")
    summary = SimpleNamespace(
        mass_axis=np.array([1.0, 2.0, 3.0]), intensity=np.ones(3), metadata=metadata,
        spectra_by_cycle=np.ones((2, 3)), spectra_cube=np.ones((1, 2, 2, 3)),
        top_peaks=[peak], segmentation={}, warnings=[], representative_cycle_images={},
        get_tic_image=lambda cycle: np.ones((2, 2)),
    )
    monkeypatch.setattr(auto_analyze, "PhiRawReader", lambda: SimpleNamespace(
        read=lambda *args, **kwargs: summary))
    for name in ("build_total_spectrum_summary", "summarize_depth_profile"):
        monkeypatch.setattr(auto_analyze, name, lambda *args, **kwargs: summary)
    monkeypatch.setattr(auto_analyze, "_write_annotation_outputs",
                        lambda *args, **kwargs: ({"_canonical_peaks": [peak]}, []))
    monkeypatch.setattr(auto_analyze, "find_peaks", lambda *args, **kwargs: [peak])
    monkeypatch.setattr(auto_analyze, "_read_raw_polarity", lambda path: "Positive")
    for name in ("write_image_figure", "write_spectrum_figure", "_write_total_spectrum_csv",
                 "_write_peaks_csv", "_write_pca_results", "_write_kmeans_results"):
        monkeypatch.setattr(auto_analyze, name, lambda *args, **kwargs: None)
    for name in ("run_pca", "run_kmeans"):
        monkeypatch.setattr(auto_analyze, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(auto_analyze, "_write_ion_image_artifacts", lambda *args, **kwargs: [])
    monkeypatch.setattr(auto_analyze, "write_depth_profile_artifacts", lambda *args: {})
    calls = []
    records = [{"mass": 51.0, "status": "failed", "error": "window verification failed"}]

    def matplotlib(package_root, raw_path, peaks, **kwargs):
        calls.append(("matplotlib", peaks, kwargs))
        return records

    def napari(raw_path, package_root, *, peaks, **kwargs):
        calls.append(("napari", peaks, kwargs))
        return records

    monkeypatch.setattr(auto_analyze, "_write_ion_volume_artifacts", matplotlib)
    monkeypatch.setattr(volume_render, "render_napari_volume_artifacts", napari)
    writer = SimpleNamespace(write_json=lambda *args: None)
    warnings = []
    kwargs = {"top_n_peaks": 4}
    if route != "streaming":
        kwargs["n_mass_bins"] = 500
    if route != "depth":
        kwargs["warnings"] = warnings
    function = {"dense": auto_analyze._run_spectrum_outputs,
                "streaming": auto_analyze._run_streaming_spectrum_outputs,
                "depth": auto_analyze._run_depth_profile_outputs}[route]
    artifacts = function(writer, tmp_path, tmp_path / "sample.raw", **kwargs)
    assert len(calls) == (2 if route == "depth" else 1)
    for _, peaks, call_kwargs in calls:
        assert peaks == [peak]
        assert call_kwargs["calibration"] == calibration
        assert "should_cancel" in call_kwargs
    assert artifacts["ion_volume_renders"]
    messages = artifacts["_warnings"] if route == "depth" else [item["message"] for item in warnings]
    assert any("window verification failed" in message for message in messages)
