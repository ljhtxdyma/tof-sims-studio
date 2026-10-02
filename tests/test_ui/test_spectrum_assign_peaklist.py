"""Drag-select on the spectrum + assign must land in the authoritative PeakList."""
from types import SimpleNamespace

import numpy as np

from tof_sims_studio.core.data_model import DatasetMetadata, SpectrumDataset
from tof_sims_studio.core.peaklist import Peak, PeakList
from tof_sims_studio.ui.main_window import MainWindow


def _candidate(formula, ion_label, mass):
    return SimpleNamespace(
        formula=formula, ion_label=ion_label, confidence="A",
        mass_error_ppm=3.0, measured_mass=mass,
    )


def test_spectrum_assign_adds_manual_peak_to_peaklist():
    window = MainWindow()
    window._peak_list = PeakList([
        Peak(1, 69.0, 69.0, 9000, 9000, 0.02, 3450, 120, formula="Ga", status="assigned")
    ])
    window._peaks_view.load_peak_list(window._peak_list)
    window._spec_mass_axis = np.linspace(0.0, 200.0, 2001)
    window._spec_intensity = np.ones(2001)
    window._spec_polarity = "Positive"

    # User drags over a region with no detected peak (m/z 115) and assigns In+.
    window._selected_peak_mass = 115.0
    window._candidates = [_candidate("In", "In+", 115.0)]
    window._assign_selected_candidate()

    masses = [p.mass for p in window._peak_list.peaks]
    assert any(abs(m - 115.0) < 1e-6 for m in masses)
    new = next(p for p in window._peak_list.peaks if abs(p.mass - 115.0) < 1e-6)
    assert new.formula == "In"
    assert new.provenance == "manual"
    assert new.locked is True
    # The 9-column workbench table reflects it (not the old 5-column fill).
    assert window._peaks_view.peak_table.rowCount() == 2


def test_spectrum_assign_relabels_existing_peak_in_place():
    window = MainWindow()
    window._peak_list = PeakList([
        Peak(1, 114.903, 114.903, 300, 300, 0.02, 5000, 12, status="unassigned")
    ])
    window._peaks_view.load_peak_list(window._peak_list)
    window._spec_mass_axis = np.linspace(0.0, 200.0, 2001)
    window._spec_intensity = np.ones(2001)
    window._spec_polarity = "Positive"

    window._selected_peak_mass = 114.905  # within tolerance of the existing peak
    window._candidates = [_candidate("In", "In+", 114.905)]
    window._assign_selected_candidate()

    # No new peak added; the existing one is now assigned (manual).
    assert len(window._peak_list.peaks) == 1
    assert window._peak_list.peaks[0].formula == "In"
    assert window._peak_list.peaks[0].provenance == "manual"


def test_spectrum_candidate_review_stays_in_spectrum_and_assigns_from_right_panel():
    window = MainWindow()
    window._set_peak_list(PeakList([
        Peak(1, 69.0, 69.0, 9000, 9000, 0.02, 3450, 120, formula="Ga", status="assigned")
    ]))
    window._peaks_view.load_peak_list(window._peak_list)
    window._spec_mass_axis = np.linspace(0.0, 200.0, 2001)
    window._spec_intensity = np.ones(2001)
    window.spectrum_panel.plot_spectrum(window._spec_mass_axis, window._spec_intensity)
    candidate = _candidate("In", "In+", 115.0)
    window._selected_peak_mass = 115.0
    window._show_main_view("spectrum")

    window._show_candidate_review(115.0, [candidate])

    review = window.properties_panel.peak_review
    assert window._current_view_key() == "spectrum"
    assert review.current_peak_id() == -1
    assert review.current_candidate() is candidate
    assert review.assign_button.isEnabled()

    review.assign_button.click()

    new = next(p for p in window._peak_list.peaks if abs(p.mass - 115.0) < 1e-6)
    assert new.formula == "In"
    assert new.locked is True
    assert window._peak_edit_history is not None
    assert window._peak_edit_history.can_undo

    window._undo_peak_edit()

    assert all(abs(p.mass - 115.0) > 1e-6 for p in window._peak_list.peaks)


def test_peak_list_state_is_not_written_next_to_raw_file(tmp_path):
    raw_path = tmp_path / "sample.raw"
    raw_path.write_bytes(b"RAW")
    state_root = tmp_path / "state"
    window = MainWindow(state_root=state_root)
    metadata = DatasetMetadata(
        source_path=str(raw_path),
        instrument="test",
        polarity="Positive",
        pixel_size_um=1.0,
        image_shape=(1, 1),
        mass_range_amu=(0.0, 200.0),
        n_cycles=1,
        is_depth_profile=False,
        raw_metadata={},
    )
    window.controller._dataset = SpectrumDataset(
        metadata=metadata,
        mass_axis=np.linspace(0.0, 200.0, 201),
        spectra_cube=np.ones((1, 1, 1, 201)),
    )
    window._active_path = raw_path
    window._set_peak_list(PeakList([
        Peak(1, 69.0, 69.0, 9000, 9000, 0.02, 3450, 120)
    ]))

    window._persist_peak_list()

    assert not raw_path.with_name("sample_peaklist.json").exists()
    saved_path = window._peak_list_path()
    assert saved_path is not None
    assert saved_path.exists()
    assert state_root in saved_path.parents
