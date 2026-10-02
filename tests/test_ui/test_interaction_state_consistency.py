"""Regression tests for high-risk cross-view interaction state."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QPushButton

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.main_window import MainWindow
from tof_sims_studio.ui.napari_canvas import NapariCanvas


def _peak(peak_id: int, mass: float, *, provenance: str = "auto") -> Peak:
    return Peak(
        peak_id=peak_id,
        mass=mass,
        apex_mass=mass,
        intensity=100.0,
        area=100.0,
        fwhm_da=0.02,
        resolution=mass / 0.02,
        snr=10.0,
        provenance=provenance,
    )


def test_dataset_reset_clears_profiles_and_qc_state():
    window = MainWindow(persist_language=False)
    window._depth_panel.plot_spectrum(
        np.array([0.0, 1.0, 2.0]),
        np.array([3.0, 2.0, 1.0]),
        title="stale profile",
    )
    window._qc_dashboard.set_qc_report(
        {
            "annotation": {
                "mass_calibration": {"status": "applied", "rms_residual_ppm": 5.0},
                "confidence_counts": {"A": 1},
                "peak_count": 1,
            },
            "intake": {"checks": {"header_ok": True}, "metadata": {}},
            "reference": {"status": "pass", "metrics": []},
        }
    )

    window._reset_dataset_analysis_state()

    assert len(window._depth_panel.ax.lines) == 0
    assert window._depth_panel.ax.get_title() != "stale profile"
    assert window._qc_dashboard._report == {
        "annotation": None,
        "intake": None,
        "reference": None,
    }
    assert window._qc_dashboard._calibration_table.rowCount() == 0
    assert window._qc_dashboard._intake_table.rowCount() == 0
    assert window._qc_dashboard._reference_table.rowCount() == 0


def test_selected_peak_uses_peak_id_for_a_manual_peak():
    window = MainWindow(persist_language=False)
    peak_list = PeakList(
        [
            _peak(1, 69.0),
            _peak(7, 115.0, provenance="manual"),
        ]
    )
    window._peak_list = peak_list
    # Deliberately stale legacy state: mass-nearest lookup would return the wrong peak.
    window._annotated_peaks = [{"peak_id": 1, "mass": 69.0, "provenance": "auto"}]
    window._peaks_view.load_peak_list(peak_list)

    manual_row = next(
        row
        for row in range(window._peak_table.rowCount())
        if window._peak_table.item(row, 0).data(Qt.UserRole) == 7
    )
    window._peak_table.selectRow(manual_row)

    selected = window._selected_peak()

    assert selected is not None
    assert selected["peak_id"] == 7
    assert selected["mass"] == pytest.approx(115.0)
    assert selected["provenance"] == "manual"


def test_candidate_fill_enables_and_dispatches_the_canonical_assign_button():
    window = MainWindow(persist_language=False)
    window._peak_table.clearSelection()
    candidate = SimpleNamespace(
        formula="In",
        ion_label="In+",
        exact_mass=114.903878,
        measured_mass=115.0,
        mass_error_ppm=1.1,
        confidence="A",
    )
    dispatched: list[bool] = []
    window._peaks_view.assign_requested.connect(lambda: dispatched.append(True))

    window._fill_candidate_table(115.0, [candidate])

    assert window._assign_btn is window._peaks_view.assign_button
    assert window._candidate_table.rowCount() == 1
    assert window._candidate_table.currentRow() == 0
    assert window._assign_btn.isEnabled()
    window._assign_btn.click()
    assert dispatched == [True]

    window._fill_candidate_table(115.0, [])
    assert not window._assign_btn.isEnabled()


class _NapariClickHarness:
    """Minimal receiver for testing NapariCanvas event gates without OpenGL."""

    _is_primary_click = staticmethod(NapariCanvas._is_primary_click)
    _is_probe_click = classmethod(NapariCanvas._is_probe_click.__func__)

    def __init__(self, ndisplay: int):
        self._viewer = SimpleNamespace(dims=SimpleNamespace(ndisplay=ndisplay))
        self._pixel_press_pos = None
        self.emitted = 0

    def _emit_pixel_at_cursor(self) -> None:
        self.emitted += 1


@pytest.mark.parametrize(
    ("ndisplay", "button", "modifiers", "press_pos", "release_pos", "expected"),
    [
        pytest.param(2, 1, (), (10.0, 20.0), (10.0, 20.0), 0, id="plain-click"),
        pytest.param(2, 1, ("Control",), (10.0, 20.0), (10.0, 20.0), 1, id="ctrl-probe"),
        pytest.param(2, 1, ("Control",), (10.0, 20.0), (18.0, 20.0), 0, id="ctrl-drag"),
        pytest.param(2, 2, ("Control",), (10.0, 20.0), (10.0, 20.0), 0, id="right-click"),
        pytest.param(3, 1, ("Control",), (10.0, 20.0), (10.0, 20.0), 0, id="3d-ctrl-click"),
    ],
)
def test_napari_pixel_probe_only_fires_for_a_stationary_ctrl_primary_2d_click(
    ndisplay: int,
    button: int,
    modifiers: tuple[str, ...],
    press_pos: tuple[float, float],
    release_pos: tuple[float, float],
    expected: int,
):
    canvas = _NapariClickHarness(ndisplay)
    press = SimpleNamespace(button=button, modifiers=modifiers, pos=press_pos)
    release = SimpleNamespace(button=button, modifiers=modifiers, pos=release_pos)

    NapariCanvas._on_mouse_press(canvas, press)
    NapariCanvas._on_mouse_release(canvas, release)

    assert canvas.emitted == expected
    assert canvas._pixel_press_pos is None


def test_nonidentity_mass_calibration_is_applied_exactly_once(monkeypatch):
    window = MainWindow(persist_language=False)
    original_axis = np.array([10.0, 20.0, 30.0])
    metadata = DatasetMetadata(
        source_path="calibration.dat",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(10.0, 30.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    window._controller._dataset = SpectrumDataset(
        metadata=metadata,
        mass_axis=original_axis.copy(),
        spectra_cube=np.ones((1, 1, 1, original_axis.size), dtype=float),
    )
    window._spec_mass_axis = original_axis.copy()
    window._spec_intensity = np.ones_like(original_axis)
    window._annotated_peaks = [
        {"mass": 10.0, "formula": "H"},
        {"mass": 20.0, "formula": "He"},
    ]

    class CountingNonIdentityFit:
        n_points = 2
        rms_residual_ppm = 2.5
        sqrt_slope = 1.0
        sqrt_intercept = 0.25

        def __init__(self):
            self.calls: list[np.ndarray] = []

        def apply(self, values):
            array = np.asarray(values, dtype=float)
            self.calls.append(array.copy())
            return array + 1.25

    fit = CountingNonIdentityFit()
    seen_pairs: list[list[tuple[float, str]]] = []

    def fake_fit_from_pairs(pairs):
        seen_pairs.append(list(pairs))
        return fit

    def sync_display(dataset, *_args, **_kwargs):
        # Preserve the controller -> UI synchronization without constructing napari.
        window._spec_mass_axis = np.asarray(dataset.mass_axis, dtype=float).copy()

    def nonblocking_exec(dialog):
        fit_button = next(
            button
            for button in dialog.findChildren(QPushButton)
            if button.text() == window._tr("Fit")
        )
        fit_button.click()
        button_box = dialog.findChild(QDialogButtonBox)
        assert button_box is not None
        apply_button = button_box.button(QDialogButtonBox.Apply)
        assert apply_button is not None and apply_button.isEnabled()
        apply_button.click()
        return QDialog.Accepted

    monkeypatch.setattr(
        "tof_sims_studio.core.annotation.calibration.calibration_fit_from_pairs",
        fake_fit_from_pairs,
    )
    monkeypatch.setattr(window, "_display_dataset", sync_display)
    monkeypatch.setattr(QDialog, "exec", nonblocking_exec)

    window._on_calibration_dialog()

    assert seen_pairs == [[(10.0, "H"), (20.0, "He")]]
    assert len(fit.calls) == 1
    np.testing.assert_allclose(window._controller.dataset.mass_axis, original_axis + 1.25)
    np.testing.assert_allclose(window._spec_mass_axis, original_axis + 1.25)
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "manual_mass_calibration"
    assert record.evidence_columns == (
        "Formula",
        "Observed m/z",
        "Exact m/z",
        "Calibrated m/z",
        "Residual (mDa)",
        "Residual (ppm)",
    )
    assert len(record.evidence_rows) == 2
    assert not window._props_dock.isHidden()
    assert window.dockWidgetArea(window._props_dock) == Qt.RightDockWidgetArea
    assert window._props_dock.minimumWidth() >= 360


def test_automatic_calibration_publishes_used_and_excluded_reference_evidence():
    window = MainWindow(persist_language=False)
    annotation = SimpleNamespace(
        peaks=[],
        mass_axis=np.array([0.0, 28.0, 39.0, 69.0]),
        intensity=np.array([1.0, 100.0, 80.0, 60.0]),
        polarity="Positive",
        peak_list=None,
        calibration={
            "status": "applied",
            "model": "linear_sqrt_mass",
            "sqrt_slope": 1.0,
            "sqrt_intercept": 0.0,
            "rms_residual_ppm": 4.2,
            "matched_lock_count": 2,
            "matched_locks": [
                {"label": "Si", "observed_mass": 28.0, "exact_mass": 28.0},
                {"label": "K", "observed_mass": 39.0, "exact_mass": 39.0},
            ],
            "excluded_locks": [
                {
                    "label": "Ga",
                    "observed_mass": 69.0,
                    "exact_mass": 68.9,
                    "reason": "dominant_peak_intensity_excluded",
                }
            ],
        },
    )

    window._on_annotation_ready(annotation)

    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "automatic_mass_calibration"
    assert len(record.evidence_rows) == 3
    assert [row[0] for row in record.evidence_rows] == ["Used", "Used", "Excluded"]
    assert record.evidence_rows[-1][-1] == "dominant_peak_intensity_excluded"
    assert window._last_calibration_report["record_id"] == record.record_id


def test_automatic_calibration_updates_controller_axis_used_by_ion_images(monkeypatch):
    window = MainWindow(persist_language=False)
    original_axis = np.array([10.0, 20.0, 30.0])
    slope = 1.0
    intercept = 0.25
    calibrated_axis = (slope * np.sqrt(original_axis) + intercept) ** 2
    metadata = DatasetMetadata(
        source_path="automatic-calibration.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(10.0, 30.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    cube = np.zeros((1, 1, 1, original_axis.size), dtype=float)
    cube[0, 0, 0, 1] = 17.0
    window._controller._dataset = SpectrumDataset(
        metadata=metadata,
        mass_axis=original_axis.copy(),
        spectra_cube=cube,
    )

    # Keep this regression focused on the controller/display mass contract;
    # rendering the replacement dataset is covered by the layout tests.
    monkeypatch.setattr(window, "_display_dataset", lambda *_args, **_kwargs: None)
    annotation = SimpleNamespace(
        peaks=[],
        mass_axis=calibrated_axis,
        intensity=np.array([1.0, 17.0, 1.0]),
        polarity="Positive",
        peak_list=None,
        calibration={
            "status": "applied",
            "model": "linear_sqrt_mass",
            "sqrt_slope": slope,
            "sqrt_intercept": intercept,
            "rms_residual_ppm": 2.0,
            "matched_lock_count": 2,
            "matched_locks": [
                {"label": "A", "observed_mass": 10.0, "exact_mass": calibrated_axis[0]},
                {"label": "B", "observed_mass": 30.0, "exact_mass": calibrated_axis[2]},
            ],
            "excluded_locks": [],
        },
    )

    window._on_annotation_ready(annotation)

    np.testing.assert_allclose(window._controller.dataset.mass_axis, calibrated_axis)
    np.testing.assert_allclose(window._spec_mass_axis, calibrated_axis)
    ion_image = window._controller.get_ion_image(
        float(calibrated_axis[1]),
        tolerance=0.01,
    )
    np.testing.assert_allclose(ion_image, [[17.0]])

    generation_after_first_result = window._dataset_generation
    window._on_annotation_ready(annotation)

    np.testing.assert_allclose(window._controller.dataset.mass_axis, calibrated_axis)
    assert window._dataset_generation == generation_after_first_result
    assert (
        dict(window.properties_panel.current_record.results)["Controller mass axis"]
        == "Already synchronized"
    )


def test_preprocessing_preserves_active_calibration_provenance(monkeypatch):
    window = MainWindow(persist_language=False)
    original_axis = np.array([10.0, 20.0, 30.0])
    metadata = DatasetMetadata(
        source_path="calibrated.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(10.0, 30.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    window._controller._dataset = SpectrumDataset(
        metadata=metadata,
        mass_axis=original_axis,
        spectra_cube=np.ones((1, 1, 1, original_axis.size), dtype=float),
    )
    active_calibration = {
        "record_id": "calibration-1",
        "operation_key": "automatic_mass_calibration",
        "title": "Automatic Mass Calibration",
        "status": "success",
    }
    window._last_calibration_report = active_calibration
    monkeypatch.setattr(window, "_display_dataset", lambda *_args, **_kwargs: None)

    window._on_normalize_tic()

    assert window._last_calibration_report is active_calibration
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "normalize_tic"
    assert dict(record.provenance)["Input mass calibration"] == "Automatic Mass Calibration"


def test_rejected_automatic_calibration_does_not_become_active_provenance():
    window = MainWindow(persist_language=False)
    annotation = SimpleNamespace(
        peaks=[],
        mass_axis=np.array([10.0, 20.0, 30.0]),
        intensity=np.ones(3),
        polarity="Positive",
        peak_list=None,
        calibration={
            "status": "rejected",
            "reason": "insufficient_lock_masses",
            "matched_lock_count": 1,
            "matched_locks": [],
            "excluded_locks": [],
        },
    )

    window._on_annotation_ready(annotation)

    assert window._last_calibration_report is None
    record = window.properties_panel.current_record
    assert record is not None
    assert record.operation_key == "automatic_mass_calibration"
    assert record.status == "warning"


def test_mass_filter_dialog_uses_effective_calibrated_axis_bounds(monkeypatch):
    window = MainWindow(persist_language=False)
    metadata = DatasetMetadata(
        source_path="calibrated.raw",
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(10.0, 30.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    effective_axis = np.array([11.5, 22.0, 33.25])
    window._controller._dataset = SpectrumDataset(
        metadata=metadata,
        mass_axis=effective_axis,
        spectra_cube=np.ones((1, 1, 1, effective_axis.size), dtype=float),
    )
    seen: dict[str, tuple[float, float, float]] = {}

    def inspect_dialog(dialog):
        low_spin, high_spin = dialog.findChildren(QDoubleSpinBox)
        seen["low"] = (low_spin.minimum(), low_spin.maximum(), low_spin.value())
        seen["high"] = (high_spin.minimum(), high_spin.maximum(), high_spin.value())
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_dialog)

    window._on_mass_filter_dialog()

    assert seen["low"] == pytest.approx((11.5, 33.25, 11.5))
    assert seen["high"] == pytest.approx((11.5, 33.25, 33.25))


def _applied_annotation() -> SimpleNamespace:
    return SimpleNamespace(
        peaks=[],
        mass_axis=np.array([0.0, 28.0, 39.0]),
        intensity=np.array([1.0, 100.0, 80.0]),
        polarity="Positive",
        peak_list=None,
        calibration={
            "status": "applied",
            "model": "linear_sqrt_mass",
            "sqrt_slope": 1.0,
            "sqrt_intercept": 0.0,
            "rms_residual_ppm": 4.2,
            "matched_lock_count": 2,
            "matched_locks": [
                {"label": "Si", "observed_mass": 28.0, "exact_mass": 28.0},
                {"label": "K", "observed_mass": 39.0, "exact_mass": 39.0},
            ],
            "excluded_locks": [],
        },
    )


def test_live_calibration_seeds_empty_qc_dashboard(qapp):
    """Interactive analysis has no qc/*.json; the QC view must still show the
    live calibration instead of staying on 'Not available'."""
    window = MainWindow(persist_language=False)
    assert not window._qc_dashboard.has_report()

    window._on_annotation_ready(_applied_annotation())

    assert window._qc_dashboard.has_report()
    rms_cell = window._qc_dashboard._calibration_table.item(0, 5)
    assert rms_cell is not None and rms_cell.text() == "4.20"
    # The status chip tracks the dashboard instead of staying on QC PENDING.
    assert window._qc_status.property("sourceText") == "QC LIVE"


def test_live_calibration_never_overwrites_package_qc_report(qapp):
    """A report loaded from a result package wins over later interactive
    annotations of other datasets."""
    window = MainWindow(persist_language=False)
    package_report = {
        "annotation": {
            "mass_calibration": {
                "status": "applied",
                "rms_residual_ppm": 9.9,
                "matched_locks": [],
            }
        }
    }
    window._qc_dashboard.set_qc_report(package_report)

    window._on_annotation_ready(_applied_annotation())

    rms_cell = window._qc_dashboard._calibration_table.item(0, 5)
    assert rms_cell is not None and rms_cell.text() == "9.90"  # package kept
    assert window._qc_status.property("sourceText") != "QC LIVE"
