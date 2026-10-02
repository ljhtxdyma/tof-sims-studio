"""Focused contracts for the compact right-side peak review panel."""

from __future__ import annotations

from types import SimpleNamespace

from qtpy.QtCore import Qt
from qtpy.QtWidgets import QDockWidget, QMainWindow, QWidget

from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.peak_review_panel import PeakReviewPanel


def _peak(peak_id: int, mass: float, ion: str, status: str = "assigned") -> Peak:
    return Peak(
        peak_id=peak_id,
        mass=mass,
        apex_mass=mass,
        intensity=1200.0 + peak_id,
        area=2400.0 + peak_id,
        fwhm_da=0.012,
        resolution=mass / 0.012,
        snr=24.5,
        formula=ion,
        ion_label=ion,
        confidence="A",
        provenance="auto",
        status=status,
    )


def _peak_list() -> PeakList:
    return PeakList(
        [
            _peak(7, 27.0235, "C2H3+"),
            _peak(42, 69.0000, "Ga+", status="flagged"),
        ]
    )


def test_empty_state_is_explicit_and_non_actionable():
    panel = PeakReviewPanel()

    assert panel.peak_count == 0
    assert panel.candidate_count == 0
    assert panel.current_peak_id() is None
    assert panel.current_candidate() is None
    assert not panel.assign_button.isEnabled()
    assert panel._peak_empty.text() == "No peaks available"
    assert panel._candidate_empty.text() == "No formula candidates available"
    assert all(label.text() == "—" for label in panel._detail_values.values())


def test_loads_peaklist_and_tolerant_mapping_with_stable_peak_ids():
    panel = PeakReviewPanel()
    panel.load_peak_list(_peak_list(), selected_peak_id=42)

    assert panel.peak_count == 2
    assert panel.current_peak_id() == 42
    assert panel.peak_table.item(0, 0).data(Qt.UserRole) == 7
    assert panel.peak_table.item(1, 0).data(Qt.UserRole) == 42
    assert panel._detail_values["mass"].text() == "69.000000"
    assert panel._detail_values["ion"].text() == "Ga+"
    assert panel._detail_values["status"].text() == "flagged"

    panel.load_peak_list(
        {
            "peaks": [
                {
                    "peak_id": 103,
                    "centroid_mass": 115.0,
                    "formula": "In",
                    "status": "unassigned",
                    "intensity": 800,
                },
                {"mass": 1.0},  # Missing a stable ID: ignored, never row-indexed.
            ]
        }
    )

    assert panel.peak_count == 1
    assert panel.peak_table.item(0, 0).data(Qt.UserRole) == 103


def test_user_selection_and_activation_emit_stable_id_without_recursion(qapp):
    panel = PeakReviewPanel()
    panel.load_peak_list(_peak_list())
    selected: list[int] = []
    activated: list[int] = []
    panel.peak_selected.connect(selected.append)
    panel.peak_selected.connect(lambda peak_id: panel.select_peak(peak_id))
    panel.peak_activated.connect(activated.append)

    panel.peak_table.selectRow(1)
    qapp.processEvents()

    assert selected == [42]
    assert panel.current_peak_id() == 42
    panel.peak_table.itemDoubleClicked.emit(panel.peak_table.item(1, 0))
    assert activated == [42]

    # A shared coordinator can silently reflect the same ID back into the panel.
    assert panel.select_peak(7)
    assert panel.current_peak_id() == 7
    assert selected == [42]

    panel.peak_table.selectRow(1)
    qapp.processEvents()
    assert selected == [42, 42]


def test_candidates_accept_objects_and_mappings_and_emit_original_payload():
    panel = PeakReviewPanel()
    panel.load_peak_list(_peak_list(), selected_peak_id=42)
    object_candidate = SimpleNamespace(
        formula="69Ga",
        exact_mass=68.925574,
        mass_error_ppm=1.25,
        confidence="A",
        evidence=("exact mass", "isotope pattern"),
    )
    mapping_candidate = {
        "formula": "C5H9",
        "exact_mz": 69.070425,
        "delta_ppm": -3.5,
        "confidence": "B",
        "source": "fragment library",
    }
    assigned: list[tuple[int, object]] = []
    panel.assign_requested.connect(lambda peak_id, candidate: assigned.append((peak_id, candidate)))

    panel.set_candidates(
        [object_candidate, mapping_candidate],
        peak_id=42,
        measured_mass=69.0,
    )

    assert panel.candidate_count == 2
    assert panel.candidate_table.item(0, 0).text() == "69Ga"
    assert panel.candidate_table.item(0, 1).text() == "68.925574"
    assert panel.candidate_table.item(0, 2).text() == "+1.25"
    assert panel.candidate_table.item(0, 4).text() == "exact mass; isotope pattern"
    assert panel.candidate_table.item(1, 4).text() == "fragment library"
    assert panel._candidate_context.text() == "m/z 69.0000"
    assert panel.current_candidate() is object_candidate
    assert panel.assign_button.isEnabled()

    panel.assign_button.click()
    assert assigned == [(42, object_candidate)]

    panel.select_peak(7)
    assert panel.candidate_count == 0
    assert not panel.assign_button.isEnabled()


def test_panel_remains_usable_in_a_960_by_600_right_dock(qapp):
    window = QMainWindow()
    window.setCentralWidget(QWidget())
    panel = PeakReviewPanel()
    panel.load_peak_list(_peak_list(), selected_peak_id=7)
    panel.set_candidates(
        [
            {
                "formula": "C2H3",
                "exact_mass": 27.023475,
                "mass_error_ppm": 0.9,
                "confidence": "A",
                "evidence": "exact mass",
            }
        ],
        peak_id=7,
        measured_mass=27.0235,
    )
    dock = QDockWidget("Peak Review", window)
    dock.setWidget(panel)
    window.addDockWidget(Qt.RightDockWidgetArea, dock)
    window.resizeDocks([dock], [400], Qt.Horizontal)
    window.resize(960, 600)
    window.show()
    qapp.processEvents()

    assert dock.isVisibleTo(window)
    assert 300 <= dock.width() < window.width()
    assert panel.peak_table.isVisibleTo(panel)
    assert panel.candidate_table.isVisibleTo(panel)
    assert panel.assign_button.isVisibleTo(panel)
    assert panel.assign_button.geometry().bottom() < panel.height()
    assert panel.peak_table.width() <= panel.width()
    assert panel.candidate_table.width() <= panel.width()
