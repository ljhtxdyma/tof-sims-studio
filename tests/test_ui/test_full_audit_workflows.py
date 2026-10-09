"""Qt workflow audit with real algorithms, workers, napari layers and exports.

Only modal input/file-picking is automated; computation and rendering are real.
Synthetic cubes are integration fixtures, not claims of vendor-data accuracy.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import time

import imageio.v2 as imageio
import numpy as np
import pytest
from qtpy.QtCore import Qt
from qtpy.QtTest import QTest
from qtpy.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import PeakList
from tof_sims_studio.ui.analysis_params_dialog import AnalysisParamsDialog
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.mass_calibration_dialog import MassCalibrationDialog

# Workflows that assert rendered napari layers need a real OpenGL context;
# the offscreen platform cannot create one, so MainWindow degrades to the
# no-viewer path there. Native window sessions provide the rendering evidence.
requires_window_gl = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen",
    reason="workflow asserts napari layers; offscreen has no OpenGL context",
)


def _write_evidence(directory, name, payload):
    (directory / f"{name}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _wait(qapp, condition, seconds=30):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        qapp.processEvents()
        QTest.qWait(10)
    assert condition(), "Qt operation did not complete before the audit deadline"


@pytest.fixture
def audit_dir(tmp_path, request):
    configured = os.environ.get("TOF_QT_AUDIT_ARTIFACT_DIR")
    directory = Path(configured) / request.node.name if configured else tmp_path
    directory.mkdir(parents=True, exist_ok=True)
    return directory


@pytest.fixture
def audit_window(qapp, tmp_path):
    rng = np.random.default_rng(102)
    axis = np.array([12, 16, 23, 27, 28, 39, 40, 56, 69], dtype=float)
    cube = rng.poisson(3, size=(3, 8, 10, axis.size)).astype(float)
    cube[0, :4, :, 2] += 30
    cube[1, 4:, :, 2] += 90
    cube[2, :, 5:, 2] += 150
    cube[:, :, :5, 4] += 25
    cube[:, :, 5:, 8] += 45
    metadata = DatasetMetadata(
        source_path=str(tmp_path / "integration-cube.npz"), instrument="synthetic audit",
        polarity="Positive", pixel_size_um=0.5, image_shape=(8, 10),
        mass_range_amu=(12, 69), n_cycles=3, is_depth_profile=True,
        raw_metadata={},
    )
    data = SpectrumDataset(metadata=metadata, mass_axis=axis, spectra_cube=cube)
    window = MainWindow(state_root=tmp_path / "isolated-state")
    window.setAttribute(Qt.WA_ShowWithoutActivating, True)
    window.setWindowOpacity(0.0)
    window.resize(1280, 900)
    window.controller._dataset = data
    window._on_dataset_loaded(data)
    yield window
    window.controller.stop_workers(5000)
    window._stop_window_workers(5000)
    window.close()
    qapp.processEvents()


def test_full_audit_peak_edit_undo_redo_and_spectrum_export(audit_window, audit_dir, monkeypatch):
    window = audit_window
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    window._set_peak_list(PeakList())
    window._on_add_manual_peak(23.0)
    peak_id = window._peak_list.peaks[0].peak_id
    window._on_assign_formula(peak_id, "Na")
    assert window._peak_list.peaks[0].formula == "Na"
    window._ui_actions["undo_peak_edit"].trigger()
    assert window._peak_list.peaks[0].formula != "Na"
    window._ui_actions["redo_peak_edit"].trigger()
    assert window._peak_list.peaks[0].formula == "Na"
    window._on_delete_peak(peak_id)
    assert not window._peak_list.peaks
    window._ui_actions["undo_peak_edit"].trigger()
    assert len(window._peak_list.peaks) == 1
    output = audit_dir / "spectrum.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(output), ""))
    window._ui_actions["export_spectrum"].trigger()
    exported = np.loadtxt(output, delimiter=",", skiprows=1)
    np.testing.assert_allclose(exported[:, 0], window._spec_mass_axis)
    np.testing.assert_allclose(exported[:, 1], window._spec_intensity)
    assert json.loads(output.with_suffix(".csv.provenance.json").read_text())["schema"]
    output = audit_dir / "spectrum.png"
    window._ui_actions["export_spectrum_image"].trigger()
    image = imageio.imread(output)
    assert image.shape[0] > 200 and image.shape[1] > 200
    assert np.unique(image.reshape(-1, image.shape[-1]), axis=0).shape[0] > 30
    _write_evidence(audit_dir, "result", {"rows": len(exported), "image_shape": image.shape, "undo_redo": "real PeakEditHistory"})


@requires_window_gl
@pytest.mark.parametrize("cycle", [0, 1])
def test_full_audit_roi_linescan_and_rgb_follow_selected_cycle(audit_window, audit_dir, monkeypatch, cycle):
    window = audit_window
    window._cycle_slider.setValue(cycle)
    source = window.controller.dataset.spectra_cube[cycle, :, :, 2]
    values = {"r0": 1, "c0": 2, "r1": 5, "c1": 7, "mass": 23.0, "tol": 0.1}
    monkeypatch.setattr(window, "_prompt_form", lambda *_a, **_k: values)
    window._ui_actions["roi_stats"].trigger()
    stats = dict(window.properties_panel.current_record.results)
    assert stats["pixels"] == 30
    assert stats["sum"] == pytest.approx(source[1:6, 2:8].sum())
    assert dict(window.properties_panel.current_record.parameters)["cycle"] == cycle
    values = {"mass": 23.0, "r0": 2, "c0": 0, "r1": 2, "c1": 9, "w": 1, "tol": 0.1}
    window._ui_actions["linescan"].trigger()
    np.testing.assert_allclose(window._depth_panel.ax.lines[0].get_ydata(), source[2])
    values = {"r": 23.0, "g": 28.0, "b": 69.0, "tol": 0.1}
    window._ui_actions["rgb_overlay"].trigger()
    layer = window.napari_canvas.viewer.layers[-1]
    expected = window.controller.rgb_overlay_image((23, 28, 69), tolerance=0.1, cycle=cycle)
    np.testing.assert_allclose(layer.data, expected)
    assert layer.rgb and layer.data.shape == (8, 10, 3)
    assert dict(window.properties_panel.current_record.parameters)["Cycle"] == cycle
    values = {"op": "add", "left": 23.0, "right": 28.0, "mode": "image", "tol": 0.1}
    window._ui_actions["image_math"].trigger()
    np.testing.assert_allclose(window.napari_canvas.viewer.layers[-1].data,
                               source + window.controller.dataset.spectra_cube[cycle, :, :, 4])
    values = {"op": "multiply", "left": 23.0, "right": 2.5, "mode": "scalar", "tol": 0.1}
    window._ui_actions["image_math"].trigger()
    np.testing.assert_allclose(window.napari_canvas.viewer.layers[-1].data, source * 2.5)
    values = {"species": 23.0, "scale": 20.0, "tol": 0.1}
    window._ui_actions["topographic_strip"].trigger()
    expected_strip = window.controller.topographic_strip_image(23.0, scale=20.0, tolerance=0.1, cycle=cycle)
    np.testing.assert_allclose(window.napari_canvas.viewer.layers[-1].data, expected_strip)
    # A second selection reuses cached mass windows but must select the new cycle.
    next_cycle = 2
    window._cycle_slider.setValue(next_cycle)
    values = {"r0": 1, "c0": 2, "r1": 5, "c1": 7, "mass": 23.0, "tol": 0.1}
    window._ui_actions["roi_stats"].trigger()
    next_source = window.controller.dataset.spectra_cube[next_cycle, :, :, 2]
    assert dict(window.properties_panel.current_record.results)["sum"] == pytest.approx(next_source[1:6, 2:8].sum())
    roi_layers = [item for item in window.napari_canvas.viewer.layers if item.name.startswith("ROI m/z 23.000")]
    assert len(roi_layers) == 2
    np.testing.assert_allclose(roi_layers[0].data, source)
    np.testing.assert_allclose(roi_layers[-1].data, next_source)
    _write_evidence(audit_dir, "result", {"cycle": cycle, "roi": stats, "rgb_shape": layer.data.shape})


@pytest.mark.parametrize("language,phrase", [("en", "no intensity correction"), ("zh_CN", "未应用强度校正")])
@pytest.mark.parametrize("dead_time", [0.0, 25.0])
def test_full_audit_dead_time_is_record_only(audit_window, monkeypatch, language, phrase, dead_time):
    window = audit_window
    window.set_language(language)
    before = window.controller.dataset.spectra_cube.copy()
    prompts = []

    def accept_parameter(*args, **kwargs):
        prompts.append(args[2])
        return dead_time, True

    monkeypatch.setattr(QInputDialog, "getDouble", accept_parameter)
    action = window._ui_actions["set_dead_time"]
    assert phrase in action.toolTip()
    action.trigger()
    assert phrase in prompts[0]
    assert phrase in window._status_bar.currentMessage()
    assert window._dead_time_ns == dead_time
    np.testing.assert_array_equal(window.controller.dataset.spectra_cube, before)
    window._save_session_state()
    window._settings.sync()
    restored = MainWindow(state_root=Path(window._settings.fileName()).parent)
    assert restored._dead_time_ns == dead_time
    restored.close()


@requires_window_gl
@pytest.mark.parametrize("analysis,action", [("PCA", "pca"), ("KMeans", "kmeans"), ("MCR", "mcr")])
def test_full_audit_multivariate_real_workers_publish_images(audit_window, audit_dir, monkeypatch, qapp, analysis, action):
    window = audit_window
    observed = []
    errors = []
    window.controller.analysis_complete.connect(lambda name, result: observed.append((name, result)))
    window.controller.error_occurred.connect(errors.append)

    def accept_parameters(dialog):
        dialog._spin.setValue(2)
        return QDialog.Accepted

    monkeypatch.setattr(AnalysisParamsDialog, "exec", accept_parameters)
    window._ui_actions[action].trigger()
    _wait(qapp, lambda: bool(observed or errors))
    _wait(qapp, lambda: not window.controller.has_running_workers)
    assert not errors
    assert observed[0][0] == analysis
    record = next(r for r in reversed(window.properties_panel.records) if r.operation_key == analysis.lower())
    assert record.status == "success"
    assert record.evidence_rows
    layers = window.napari_canvas.viewer.layers
    added = [layer for layer in layers if not layer.name.startswith("TIC")]
    assert len(added) >= (1 if analysis == "KMeans" else 2)
    assert all(np.isfinite(np.asarray(layer.data)).all() for layer in added)
    _write_evidence(audit_dir, "result", {"analysis": analysis, "record": record.to_dict(), "layers": [layer.name for layer in added]})


@requires_window_gl
@pytest.mark.parametrize("action", ["pca", "kmeans", "mcr"])
@pytest.mark.parametrize("replacement", ["normalize", "filter", "crop", "calibrate"])
def test_full_audit_multivariate_result_cannot_cross_preprocessing(audit_window, monkeypatch, qapp, action, replacement):
    window = audit_window
    monkeypatch.setattr(AnalysisParamsDialog, "exec", lambda _dialog: QDialog.Accepted)
    window._ui_actions[action].trigger()
    worker = window.controller._analysis_worker
    assert worker is not None and worker.wait(15000)
    # The actual algorithm finished, but Qt has not dispatched its queued
    # result. Each scientific revision must invalidate this late delivery.
    if replacement == "normalize":
        window.controller.apply_normalize_tic()
    elif replacement == "filter":
        window.controller.apply_mass_filter(15, 40)
    elif replacement == "crop":
        mask = np.ones(window.controller.dataset.image_shape, dtype=bool)
        mask[:, :3] = False
        window.controller.apply_crop(mask)
    else:
        from tof_sims_studio.core.annotation.calibration import fit_mass_calibration
        fit = fit_mass_calibration([12.0, 69.0], [12.01, 69.01])
        window.controller.apply_mass_calibration(fit)
    _wait(qapp, lambda: not window.controller.has_running_workers)
    qapp.processEvents()
    assert all(not layer.name.startswith(("PC", "K-Means", "MCR")) for layer in window.napari_canvas.viewer.layers)
    assert not any(record.operation_key == action and record.status == "success"
                   for record in window.properties_panel.records)


@requires_window_gl
def test_full_audit_selected_mapping_and_overlay_controls(audit_window, qapp):
    window = audit_window
    window._set_peak_list(PeakList())
    window._on_add_manual_peak(23.0)
    window._cycle_slider.setValue(1)
    window._peak_table.selectRow(0)
    window._selected_peak_mass = 23.0
    window._update_action_states()
    window._ui_actions["generate_mapping"].trigger()
    data = window.controller.dataset
    np.testing.assert_array_equal(window.napari_canvas.viewer.layers[-1].data, data.spectra_cube[1, :, :, 2])
    window._ui_actions["spectrum_overlay"].trigger()
    assert window._spectrum_overlay_mode
    primary_y = window._spectrum_panel.ax.lines[0].get_ydata().copy()
    window._spectrum_panel.overlay_spectrum(data.mass_axis, data.spectra_cube[0].sum(axis=(0, 1)), label="reference")
    assert len(window._spectrum_panel._overlay_lines) == 1
    window._ui_actions["depth_overlay"].trigger()
    assert window._depth_overlay_mode
    window._ui_actions["clear_overlays"].trigger()
    assert not window._spectrum_panel._overlay_lines
    np.testing.assert_array_equal(window._spectrum_panel.ax.lines[0].get_ydata(), primary_y)
    window._ui_actions["spectrum_overlay"].trigger()
    window._ui_actions["depth_overlay"].trigger()
    assert not window._spectrum_overlay_mode and not window._depth_overlay_mode


def test_full_audit_calibration_preprocessing_export_and_session(audit_window, audit_dir, monkeypatch, qapp):
    window = audit_window
    original = window.controller.dataset.mass_axis.copy()
    dialog = MassCalibrationDialog(mass_axis=original, intensity=window._spec_intensity, annotated_peaks=())
    dialog.reference_table.setRowCount(0)
    for observed, formula in [(12.0, "C"), (28.0, "Si"), (69.0, "Ga")]:
        dialog.add_row(observed=str(observed), formula=formula)
    QTest.mouseClick(dialog.fit_button, Qt.LeftButton)
    assert dialog.fit is not None
    fitted = dialog.fit.apply(original)
    QTest.mouseClick(dialog.apply_button, Qt.LeftButton)
    assert dialog.result() == QDialog.Accepted
    monkeypatch.setattr(dialog, "exec", lambda: QDialog.Accepted)
    monkeypatch.setattr("tof_sims_studio.ui.main_window.MassCalibrationDialog", lambda **_kwargs: dialog)
    window._ui_actions["mass_calibration"].trigger()
    np.testing.assert_allclose(window.controller.dataset.mass_axis, fitted)
    np.testing.assert_allclose(window._spec_mass_axis, fitted)
    assert window._last_calibration_report is not None
    window.controller.apply_normalize_tic()
    np.testing.assert_allclose(window.controller.dataset.mass_axis, fitted)
    np.testing.assert_allclose(window._spec_mass_axis, fitted)
    assert window._last_calibration_report is not None, "Preprocessing must retain the calibration evidence"
    output = audit_dir / "calibrated-normalized.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(output), ""))
    window._export_spectrum()
    evidence = json.loads(output.with_suffix(".csv.provenance.json").read_text())
    assert evidence["mass_calibration"] is not None
    state = Path(window._settings.fileName()).parent
    window.set_language("zh_CN")
    assert window._file_menu.title() == "文件"
    window._depth_sputter_rate_nm_per_s = 0.125
    window._dead_time_ns = 7.5
    window._save_session_state()
    window._settings.sync()
    restored = MainWindow(state_root=state)
    assert restored._depth_sputter_rate_nm_per_s == pytest.approx(0.125)
    assert restored._dead_time_ns == pytest.approx(7.5)
    assert Path(restored._settings.fileName()).parent == state
    restored.close()
    qapp.processEvents()
    _write_evidence(audit_dir, "result", {"axis": fitted.tolist(), "calibration": evidence["mass_calibration"], "settings": str(state)})


def test_full_audit_duplicate_lock_rejects_fit_and_apply(qapp):
    dialog = MassCalibrationDialog(mass_axis=np.array([12.0, 27.0, 69.0]), intensity=np.array([10, 20, 30]), annotated_peaks=())
    dialog.reference_table.setRowCount(0)
    for _ in range(2):
        dialog.add_row(observed="27", formula="Al")
    QTest.mouseClick(dialog.fit_button, Qt.LeftButton)
    assert dialog.fit is None
    assert not dialog.apply_button.isEnabled()
    assert "fail" in dialog.result_label.text().lower()
    dialog.close()


@pytest.mark.slow
def test_full_audit_real_gl_volume_camera_export_turntable(audit_window, audit_dir, qapp):
    if qapp.platformName().lower() == "offscreen":
        pytest.skip("Real QOpenGLWidget rendering requires a window-system platform; offscreen is not GPU evidence")
    window = audit_window
    window._show_main_view("volume")
    canvas = window.napari_canvas
    canvas.clear_layers()
    z, y, x = np.mgrid[-1:1:20j, -1:1:24j, -1:1:28j]
    volume = np.exp(-((x + 0.2) ** 2 / 0.12 + (y - 0.1) ** 2 / 0.35 + z ** 2 / 0.08)).astype(np.float32)
    volume += 0.7 * np.exp(-((x - 0.45) ** 2 + (y + 0.4) ** 2 + (z - 0.4) ** 2) / 0.04).astype(np.float32)
    layer = canvas.add_volume(volume, name="asymmetric synthetic volume", rendering="mip", contrast_limits=(0, 1))
    window.show()
    QTest.qWait(350)
    qapp.processEvents()
    canvas.viewer.reset_view()
    QTest.qWait(150)
    axis_visuals = canvas._qt_viewer.canvas._overlay_to_visual[canvas.viewer.axes]
    assert axis_visuals and all(visual.node.text.font_size == pytest.approx(10.0) for visual in axis_visuals)
    assert canvas.viewer.axes.labels
    assert "px" in " ".join(canvas.viewer.dims.axis_labels)
    baseline = canvas._qt_viewer.screenshot(path=None, flash=False)
    output = audit_dir / "volume-mip.png"
    canvas.screenshot(output)
    assert baseline.shape[0] >= 200 and baseline.shape[1] >= 200
    assert np.unique(baseline.reshape(-1, baseline.shape[-1]), axis=0).shape[0] > 100
    before = canvas.camera_preset()
    preset_file = audit_dir / "camera.json"
    canvas.save_camera_preset(preset_file)
    canvas.viewer.camera.angles = (20, 30, 60)
    rotated = canvas._qt_viewer.screenshot(path=None, flash=False)
    assert np.mean(np.abs(rotated.astype(float) - baseline.astype(float))) > 0.1
    canvas.load_camera_preset(preset_file)
    assert canvas.camera_preset() == before
    layer.rendering = "iso"
    layer.iso_threshold = 0.4
    iso = canvas._qt_viewer.screenshot(path=None, flash=False)
    imageio.imwrite(audit_dir / "volume-iso.png", iso)
    assert np.mean(np.abs(iso.astype(float) - baseline.astype(float))) > 0.1
    movie = audit_dir / "turntable.mp4"
    written = canvas.record_turntable(movie, frames=6, degrees=180, fps=6)
    decoded = imageio.mimread(movie)
    assert written == len(decoded) == 6
    assert decoded[0].shape[0] >= 200
    assert np.mean(np.abs(np.asarray(decoded[0], dtype=float) - np.asarray(decoded[3], dtype=float))) > 0.1
    assert canvas.camera_preset() == before
    _write_evidence(audit_dir, "result", {"platform": qapp.platformName(), "mip_shape": baseline.shape, "frames_written": written, "frames_decoded": len(decoded), "camera_restored": True})


@requires_window_gl
@pytest.mark.parametrize("kind", ["npz", "h5"])
def test_full_audit_volume_source_channels_projection_and_mesh(audit_window, audit_dir, monkeypatch, qapp, kind):
    window = audit_window
    z, y, x = np.mgrid[-1:1:12j, -1:1:14j, -1:1:16j]
    volumes = [np.exp(-((x - offset) ** 2 + y ** 2 + z ** 2) / 0.2).astype(np.float32)
               for offset in (-0.35, 0.35)]
    if kind == "npz":
        source = audit_dir / "npz-channels"
        source.mkdir(exist_ok=True)
        for index, data in enumerate(volumes):
            np.savez(source / f"peak_{index}.npz", data=data, peak_index=index,
                     peak_label=f"Channel {index}", peak_mass=23.0 + index,
                     ion_mode="Positive", source_file="synthetic.raw", extracted_shape=data.shape)
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(source))
        window._open_volume_folder_dialog()
    else:
        h5py = pytest.importorskip("h5py")
        source = audit_dir / "channels.h5"
        with h5py.File(source, "w") as handle:
            group = handle.create_group("PeakData")
            group.create_dataset("PeakData", data=np.stack(volumes, axis=-1))
            group.create_dataset("PeakTable", data=np.array([(b"Channel 0", 23.0), (b"Channel 1", 24.0)],
                                 dtype=np.dtype([("label", "S32"), ("mass", "f8")])))
            handle.attrs["IonMode"] = "Positive"
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(source), ""))
        window._ui_actions["open_volume"].trigger()
    assert window._volume_peak_list.count() == 2
    window._volume_downsample_combo.setCurrentText("1x")
    window._volume_log_check.setChecked(False)
    for index in (0, 1):
        window._volume_peak_list.setCurrentRow(index)
        window._load_selected_volume()
        np.testing.assert_allclose(window._current_volume_data, volumes[index])
        layer = window.napari_canvas.viewer.layers[-1]
        np.testing.assert_allclose(layer.data, volumes[index])
        assert layer.name == f"Channel {index}"
        for axis, projection in enumerate(window._volume_projection_panel._axes):
            np.testing.assert_allclose(projection.images[0].get_array(), volumes[index].max(axis=axis))
        assert window.properties_panel.current_record.status == "success"
        if qapp.platformName().lower() != "offscreen":
            window.show()
            QTest.qWait(150)
            window.napari_canvas.screenshot(audit_dir / f"{kind}-channel-{index}.png")
    mesh = audit_dir / "channel-1.ply"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(mesh), ""))
    window._on_export_iso_mesh()
    header = mesh.read_text(encoding="utf-8").split("end_header", 1)[0]
    assert "element vertex" in header and "element face" in header
    result = dict(window.properties_panel.current_record.results)
    assert result["Vertices"] > 0 and result["Faces"] > 0
    _write_evidence(audit_dir, "result", {"source_kind": kind, "channels": 2, "shape": volumes[0].shape, "mesh": result})


@requires_window_gl
def test_full_audit_xz_real_raw_worker(audit_window, audit_dir, monkeypatch, qapp):
    # The dedicated XZ stream uses ADAD frame-advance records and the PHI
    # Mass/Time header convention. Generate that documented format directly.
    raw_path = audit_dir / "synthetic-adad-depth.raw"
    header = "\n".join([
        "Acquire Type=Phased Profile", "Polarity=Negative", "NoSputCycles=6",
        "ImagePixels=16", "Raster Resolution=16", "ScanWidthX=8", "SputterInterval=2",
        "Mass/Time=1.0", "MassOffset=0.0", "Start Mass (amu)=0", "End Mass (amu)=260",
    ]).encode("ascii").ljust(20000, b"\0")
    records = bytearray()
    masses = [12, 13.00782, 15.99491, 17.00274, 24, 25.00782, 34.96885, 78.91834, 126.90447, 253.80894]
    expected = []
    for cycle in range(6):
        count = 0
        for mass in masses:
            tick = int(round(np.sqrt(mass) * 1e6))
            for offset in range(-20, 21):
                repeats = max(1, int((cycle + 1) * 12 * np.exp(-0.5 * (offset / 5) ** 2)))
                for index in range(repeats):
                    records.extend(struct.pack("<II", (0x20 << 26) | (tick + offset), ((6 + index % 4) << 11) | ((index + cycle) % 16)))
                    if mass == 126.90447:
                        count += 1
        expected.append(count)
        records.extend(struct.pack("<II", 0x866C0002, 0xADAD003C))
    raw_path.write_bytes(header + records)
    window = audit_window
    window.controller.dataset.metadata.source_path = str(raw_path)
    monkeypatch.setattr(window, "_prompt_form", lambda *_a, **_k: {"mass": 126.90447, "tol": 0.19})
    window._ui_actions["cross_section"].trigger()
    worker = window._cross_section_worker
    assert worker is not None
    _wait(qapp, lambda: any(record.operation_key == "cross_section" for record in window.properties_panel.records), seconds=60)
    _wait(qapp, lambda: window._cross_section_worker is None)
    record = next(r for r in reversed(window.properties_panel.records) if r.operation_key == "cross_section")
    _write_evidence(audit_dir, "operation", record.to_dict())
    assert record.status == "success", record.to_dict()
    assert dict(record.results)["Cycles"] == 6
    assert dict(record.results)["Total counts"] > 0
    image = np.asarray(window.napari_canvas.viewer.layers[-1].data)
    assert image.ndim == 2 and np.isfinite(image).all() and image.max() > image.min()
    profile = window._depth_panel.ax.lines[0].get_ydata()
    assert len(profile) == 6 and np.sum(profile) > 0
    np.testing.assert_array_equal(profile, expected)
    _write_evidence(audit_dir, "result", {"record": record.to_dict(), "image_shape": image.shape, "profile_counts": profile.tolist()})
