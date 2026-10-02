"""Undo/redo contracts for in-memory peak curation."""
from __future__ import annotations

import pytest

from tof_sims_studio.core.peak_edit_history import PeakEditHistory
from tof_sims_studio.core.peaklist import Peak, PeakList


def _peak(
    peak_id: int,
    mass: float,
    *,
    formula: str = "",
    status: str = "unassigned",
) -> Peak:
    return Peak(
        peak_id=peak_id,
        mass=mass,
        apex_mass=mass,
        intensity=100.0,
        area=80.0,
        fwhm_da=0.02,
        resolution=mass / 0.02,
        snr=10.0,
        formula=formula,
        ion_label=formula,
        status=status,
    )


def _state(peak_list: PeakList) -> dict:
    return peak_list.to_dict()


def test_add_delete_assign_and_flag_are_undoable_and_redoable():
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)
    initial = _state(peak_list)

    added = history.add_peak(114.9039, 25.0)
    after_add = _state(peak_list)
    assert added.peak_id == 2

    assigned = history.assign_peak(1, "Ga", "Ga+")
    after_assign = _state(peak_list)
    assert assigned.formula == "Ga"
    assert assigned.locked

    flagged = history.flag_peak(1)
    after_flag = _state(peak_list)
    assert flagged.status == "flagged"

    removed = history.delete_peak(2)
    after_delete = _state(peak_list)
    assert removed.peak_id == 2
    assert [peak.peak_id for peak in peak_list.peaks] == [1]
    assert history.can_undo and not history.can_redo

    for expected in (after_flag, after_assign, after_add, initial):
        assert history.undo()
        assert _state(peak_list) == expected
    assert not history.undo()
    assert not history.can_undo and history.can_redo

    for expected in (after_add, after_assign, after_flag, after_delete):
        assert history.redo()
        assert _state(peak_list) == expected
    assert not history.redo()
    assert history.can_undo and not history.can_redo


def test_unflag_is_undoable_and_restores_assigned_status():
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)
    history.assign_peak(1, "Ga")
    history.flag_peak(1)

    history.flag_peak(1, flagged=False)
    assert peak_list.peaks[0].status == "assigned"
    assert history.undo()
    assert peak_list.peaks[0].status == "flagged"
    assert history.redo()
    assert peak_list.peaks[0].status == "assigned"


def test_successful_edit_after_undo_clears_redo_branch():
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)
    history.add_peak(114.9039)
    history.flag_peak(1)

    assert history.undo()
    assert history.can_redo

    history.assign_peak(1, "Ga")

    assert not history.can_redo
    assert not history.redo()
    assert peak_list.peaks[0].formula == "Ga"
    assert peak_list.peaks[0].status == "assigned"


def test_composite_edit_is_one_undo_step():
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)

    def add_and_assign(peaks: PeakList) -> int:
        peak = peaks.add_manual_peak(114.9039, 25.0)
        peaks.assign(peak.peak_id, "In", "In+")
        return peak.peak_id

    new_peak_id = history.apply("assign_candidate", add_and_assign)

    assert new_peak_id == 2
    assert peak_list.peaks[-1].formula == "In"
    assert history.undo()
    assert [peak.peak_id for peak in peak_list.peaks] == [1]
    assert history.redo()
    assert [peak.peak_id for peak in peak_list.peaks] == [1, 2]
    assert peak_list.peaks[-1].formula == "In"


def test_failed_edit_rolls_back_state_and_preserves_both_history_stacks(monkeypatch):
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)
    history.add_peak(114.9039)
    assert history.undo()
    before_failure = _state(peak_list)
    can_undo = history.can_undo
    can_redo = history.can_redo

    original_add = peak_list.add_manual_peak

    def mutate_then_fail(mass: float, intensity: float = 0.0):
        original_add(mass, intensity)
        peak_list.peaks[0].status = "flagged"
        raise RuntimeError("simulated edit failure")

    monkeypatch.setattr(peak_list, "add_manual_peak", mutate_then_fail)

    with pytest.raises(RuntimeError, match="simulated edit failure"):
        history.add_peak(200.0)

    assert _state(peak_list) == before_failure
    assert history.can_undo is can_undo
    assert history.can_redo is can_redo
    assert history.redo()
    assert [peak.peak_id for peak in peak_list.peaks] == [1, 2]


@pytest.mark.parametrize(
    "edit",
    [
        lambda history: history.delete_peak(999),
        lambda history: history.assign_peak(1, "not a formula!!"),
        lambda history: history.flag_peak(999),
    ],
)
def test_validation_failures_do_not_create_history_or_change_peaks(edit):
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)
    before = _state(peak_list)

    with pytest.raises((KeyError, ValueError)):
        edit(history)

    assert _state(peak_list) == before
    assert not history.can_undo
    assert not history.can_redo


def test_clear_forgets_history_without_touching_current_peaks():
    peak_list = PeakList([_peak(1, 68.9256)])
    history = PeakEditHistory(peak_list)
    history.flag_peak(1)
    current = _state(peak_list)

    history.clear()

    assert _state(peak_list) == current
    assert not history.can_undo
    assert not history.can_redo
    assert not history.undo()
    assert not history.redo()
