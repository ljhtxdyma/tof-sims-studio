"""Contracts for the professional scientific-workbench interaction model."""
from __future__ import annotations

import numpy as np
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QMessageBox

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.workflow_panel import WorkflowPanel


def _dataset(source: str, *, dense: bool = True) -> SpectrumDataset:
    axis = np.linspace(0.0, 40.0, 81)
    metadata = DatasetMetadata(
        source_path=source,
        instrument="test",
        polarity="Positive",
        pixel_size_um=2.0,
        image_shape=(2, 3),
        mass_range_amu=(0.0, 40.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    if not dense:
        return SpectrumDataset(metadata=metadata)
    cube = np.ones((1, 2, 3, axis.size), dtype=float)
    cube[..., 20] = 100.0
    cube[..., 40] = 60.0
    return SpectrumDataset(metadata=metadata, mass_axis=axis, spectra_cube=cube)


def _peak_list() -> PeakList:
    return PeakList(
        [
            Peak(
                peak_id=1,
                mass=10.0,
                apex_mass=10.0,
                intensity=100.0,
                area=20.0,
                fwhm_da=0.1,
                resolution=100.0,
                snr=10.0,
            )
        ]
    )


def test_profile_plot_has_its_own_quantity_units_and_empty_state():
    window = MainWindow(language="zh_CN")

    assert window._depth_panel.ax.get_title() == "剖面曲线"
    assert window._depth_panel.ax.get_xlabel() == "距离 / 周期"
    assert window._depth_panel.ax.get_ylabel() == "强度（计数）"
    # Empty state now gives actionable guidance (Ctrl+D workflow) instead of
    # the old bare instruction. Untranslated long text falls back to the
    # English source, so assert on the shortcut + key concept.
    empty_text = window._depth_panel._empty_artist.get_text()
    assert "Ctrl+D" in empty_text
    assert "depth" in empty_text.lower()
    assert window.spectrum_panel.ax.get_xlabel() == "m/z"
    window.spectrum_panel.plot_spectrum(np.array([0.0, 1.0]), np.array([1.0, 2.0]))
    assert not window.spectrum_panel.ax.texts


def test_profile_empty_state_wraps_long_instruction_lines(qapp):
    """Regression: the Profiles empty state was one long line that overflowed
    the axes and got clipped by the curve table."""
    window = MainWindow()
    empty_text = window._depth_panel._empty_artist.get_text()
    assert empty_text.strip()
    lines = empty_text.splitlines()
    assert len(lines) >= 2  # wrapped, not a single runaway line
    assert max(len(line) for line in lines) <= 62


def test_peak_tables_stack_on_compact_workspaces(qapp):
    window = MainWindow()
    window.resize(1024, 768)
    window.show()
    window._show_main_view("peaks")
    qapp.processEvents()

    assert window._peaks_view._table_splitter.orientation() == Qt.Vertical

    window.resize(1400, 820)
    qapp.processEvents()
    assert window._peaks_view._table_splitter.orientation() == Qt.Horizontal


def test_qc_workspace_does_not_repeat_unrelated_global_commands():
    window = MainWindow()
    window._show_main_view("qc")
    assert window._context_bar.isHidden()

    window._show_main_view("spectrum")
    assert not window._context_bar.isHidden()


def test_loading_state_keeps_sample_identity_and_locks_old_document(monkeypatch, tmp_path):
    window = MainWindow()
    previous_path = tmp_path / "previous-sample.raw"
    previous_path.write_bytes(b"RAW")
    window.controller._dataset = _dataset(str(previous_path))
    window._active_path = previous_path
    raw_path = tmp_path / "current-sample.raw"
    raw_path.write_bytes(b"RAW")
    monkeypatch.setattr(window.controller, "load_file", lambda _path: None)
    monkeypatch.setattr(window.controller, "cancel_active_tasks", lambda: None)

    window._start_loading_file(raw_path)

    assert "current-sample.raw" in window.windowTitle()
    assert "Loading" in window.windowTitle()
    assert not window._view_stack.isEnabled()
    assert not window._task_progress.isHidden()
    assert not window._view_bar._tool_buttons["auto"].isEnabled()

    window._cancel_active_task()
    assert window._view_stack.isEnabled()
    assert not window._loading_in_progress
    assert window._active_path == previous_path
    assert "previous-sample.raw" in window.windowTitle()
    assert "current-sample.raw" not in window.windowTitle()
    assert window._view_bar._tool_buttons["auto"].isEnabled()


def test_load_error_restores_previous_document_identity(monkeypatch, tmp_path):
    window = MainWindow()
    previous_path = tmp_path / "previous-sample.raw"
    previous_path.write_bytes(b"RAW")
    window.controller._dataset = _dataset(str(previous_path))
    window._active_path = previous_path
    monkeypatch.setattr(window.controller, "load_file", lambda _path: None)
    # Load failures now surface a modal error dialog; dismiss it for the test.
    dialog_texts: list[str] = []

    def _capture_critical(_parent, title, text, *_args, **_kwargs):
        dialog_texts.append(text)
        return QMessageBox.Ok

    monkeypatch.setattr(
        "tof_sims_studio.ui.main_window.QMessageBox.critical", _capture_critical
    )

    window._start_loading_file(tmp_path / "broken.raw")
    window._on_error("invalid RAW")

    assert window._active_path == previous_path
    assert "previous-sample.raw" in window.windowTitle()
    assert window._view_stack.isEnabled()
    # The failure dialog names the offending file.
    assert dialog_texts and "broken.raw" in dialog_texts[0]


def test_auto_analyze_uses_the_current_raw_without_reselecting(monkeypatch, tmp_path):
    raw_path = tmp_path / "current.raw"
    raw_path.write_bytes(b"RAW")
    output = tmp_path / "results"
    output.mkdir()
    window = MainWindow()
    window.controller._dataset = _dataset(str(raw_path))
    monkeypatch.setattr(
        "tof_sims_studio.ui.auto_analysis_handlers.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("current RAW must not be selected again")
        ),
    )
    monkeypatch.setattr(
        "tof_sims_studio.ui.auto_analysis_handlers.QFileDialog.getExistingDirectory",
        lambda *_args, **_kwargs: str(output),
    )
    called = []
    monkeypatch.setattr(
        window,
        "_run_auto_analysis",
        lambda raw, root: called.append((raw, root)),
    )

    window._auto_analyze_dialog()

    assert called == [(raw_path, output)]


def test_peak_search_populates_the_authoritative_peak_workbench(monkeypatch):
    window = MainWindow()
    dataset = _dataset("sample.dat")
    window.controller._dataset = dataset
    window._spec_mass_axis = np.asarray(dataset.mass_axis)
    window._spec_intensity = dataset.spectra_cube[0].sum(axis=(0, 1))
    window.spectrum_panel.plot_spectrum(
        window._spec_mass_axis,
        window._spec_intensity,
    )
    monkeypatch.setattr(window, "_persist_peak_list", lambda: None)
    monkeypatch.setattr(
        window.controller,
        "run_peak_search",
        lambda: [
            {
                "mass": 10.0,
                "centroid_mass": 10.05,
                "apex_mass": 10.0,
                "intensity": 600.0,
                "area": 80.0,
                "fwhm": 0.1,
                "snr": 12.0,
            }
        ],
    )

    window._on_peak_search()

    assert window._peak_list is not None
    assert len(window._peak_list.peaks) == 1
    assert window._peak_list.peaks[0].mass == 10.05
    assert window._peak_table.rowCount() == 1
    assert window._current_view_key() == "spectrum"
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "peak_search"
    assert dict(record.parameters)["Cycle"] == 0
    assert dict(record.results)["Detected peak count"] == 1
    assert record.evidence_rows[0][1] == "10.050000"
    assert not window._props_dock.isHidden()
    assert window.properties_panel._tabs.currentWidget() is window.properties_panel.peak_review
    assert window.properties_panel.peak_review.current_peak_id() == 1

    window.properties_panel._evidence_table.cellClicked.emit(0, 0)

    assert window.spectrum_panel._peak_highlight is not None
    left, right = window.spectrum_panel.ax.get_xlim()
    assert 0.0 <= left < 10.05 < right
    assert window.spectrum_panel.ax.get_yscale() == "linear"


def test_peak_table_selection_highlights_and_activation_navigates_spectrum():
    window = MainWindow()
    window._peak_list = _peak_list()
    window._peaks_view.load_peak_list(window._peak_list)
    window.spectrum_panel.plot_spectrum(
        np.linspace(0.0, 40.0, 81), np.ones(81)
    )
    window._peaks_view.peak_table.selectRow(0)

    assert window.spectrum_panel._peak_highlight is not None
    window._on_peak_activated(1)

    assert window._current_view_key() == "spectrum"
    lower, upper = window.spectrum_panel.ax.get_xlim()
    assert 0.0 <= lower < 10.0 < upper


def test_preprocessing_revision_invalidates_stale_derived_results(monkeypatch):
    window = MainWindow()
    window._peak_list = _peak_list()
    window._peaks_view.load_peak_list(window._peak_list)
    window._annotated_peaks = [window._peak_list.peaks[0].to_dict()]
    window._current_volume_data = np.ones((2, 2, 2))
    replacement = _dataset("filtered.dat", dense=False)
    monkeypatch.setattr(window, "_remember_open_file", lambda _path: None)

    window._on_dataset_replaced(replacement)

    assert window._peak_list is None
    assert window._annotated_peaks == []
    assert window._peak_table.rowCount() == 0
    assert window._current_volume_data is None


def test_analysis_status_reports_failure_without_inventing_stage_progress():
    panel = WorkflowPanel()
    panel.mark_dataset_loaded(name="sample.raw", cycles=1, mode="SPECTRUM")
    panel.mark_analysis_running("sample.raw | single")

    panel.mark_analysis_complete("failed")

    assert panel._run_state.text() == "FAILED"
    assert panel._run_state.property("state") == "failed"
    assert panel._run_summary.text() == "sample.raw | single"
    assert "Results & Activity" in panel._evidence_hint.text()


def test_spectrum_export_failure_is_contained_in_the_ui(monkeypatch, tmp_path):
    window = MainWindow()
    window._spec_mass_axis = np.array([1.0, 2.0])
    window._spec_intensity = np.array([3.0, 4.0])
    unavailable = tmp_path / "missing" / "spectrum.csv"
    monkeypatch.setattr(
        "tof_sims_studio.ui.export_handlers.QFileDialog.getSaveFileName",
        lambda *_args, **_kwargs: (str(unavailable), "CSV"),
    )

    window._export_spectrum()

    assert "Export failed" in window._status_bar.currentMessage()
    assert not unavailable.exists()


def test_spectrum_export_writes_provenance_sidecar_and_result_record(
    monkeypatch, tmp_path
):
    import json

    window = MainWindow()
    window._spec_mass_axis = np.array([0.0, 1.0, 2.0])
    window._spec_intensity = np.array([1.0, 3.0, 2.0])
    window._last_calibration_report = {
        "record_id": "cal-1",
        "title": "Mass Calibration",
    }
    target = tmp_path / "spectrum.csv"
    monkeypatch.setattr(
        "tof_sims_studio.ui.export_handlers.QFileDialog.getSaveFileName",
        lambda *_args, **_kwargs: (str(target), "CSV"),
    )

    window._export_spectrum()

    sidecar = tmp_path / "spectrum.csv.provenance.json"
    assert target.read_text(encoding="utf-8").splitlines()[0] == "m_z,intensity_counts"
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["mass_calibration"]["record_id"] == "cal-1"
    assert payload["operation"]["results"]["Rows exported"] == 3
    assert window.properties_panel.current_record.operation_key == "export_spectrum"


def test_f1_is_context_help_not_about():
    window = MainWindow()

    assert window._ui_actions["interaction_help"].shortcut().toString() == "F1"
    assert window._ui_actions["about"].shortcut().isEmpty()
