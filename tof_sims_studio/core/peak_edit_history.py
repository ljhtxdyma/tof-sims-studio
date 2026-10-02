"""In-memory undo/redo for human edits to an authoritative peak list.

All tracked mutations are applied to the supplied :class:`PeakList` instance.
Snapshots contain only copied ``Peak`` objects and are never written to disk.
Callers should route every editable peak-list action through this object while
continuing to use the original ``PeakList`` for reads and downstream analysis.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Callable, TypeVar

from tof_sims_studio.core.peaklist import Peak, PeakList


_ResultT = TypeVar("_ResultT")
_Snapshot = tuple[Peak, ...]


@dataclass(frozen=True)
class _PeakEdit:
    """The complete state immediately before and after one successful edit."""

    action: str
    before: _Snapshot
    after: _Snapshot


class PeakEditHistory:
    """Apply atomic peak edits and retain an in-memory undo/redo history.

    The history deliberately wraps, rather than subclasses, :class:`PeakList`.
    This keeps the scientific collection authoritative and makes history a UI
    concern that can be discarded at a dataset boundary with :meth:`clear`.
    """

    def __init__(self, peak_list: PeakList):
        if not isinstance(peak_list, PeakList):
            raise TypeError("peak_list must be a PeakList")
        self._peak_list = peak_list
        self._undo: list[_PeakEdit] = []
        self._redo: list[_PeakEdit] = []

    @property
    def peak_list(self) -> PeakList:
        """Return the authoritative list edited by this history."""
        return self._peak_list

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def add_peak(self, mass: float, intensity: float = 0.0) -> Peak:
        """Add a manual peak as one undoable edit."""
        return self._apply(
            "add",
            lambda: self._peak_list.add_manual_peak(mass, intensity),
        )

    def delete_peak(self, peak_id: int) -> Peak:
        """Delete an existing peak and return the removed peak."""
        peak = self._peak_list._get(int(peak_id))

        def remove() -> Peak:
            self._peak_list.remove(int(peak_id))
            return peak

        return self._apply("delete", remove)

    def assign_peak(
        self,
        peak_id: int,
        formula: str,
        ion_label: str | None = None,
    ) -> Peak:
        """Assign a formula using the validation rules of :class:`PeakList`."""
        return self._apply(
            "assign",
            lambda: self._peak_list.assign(int(peak_id), formula, ion_label),
        )

    def flag_peak(self, peak_id: int, *, flagged: bool = True) -> Peak:
        """Set or clear the review flag as one undoable edit."""
        peak_id = int(peak_id)

        def set_flag() -> Peak:
            if flagged:
                self._peak_list.flag(peak_id)
            else:
                self._peak_list.unflag(peak_id)
            return self._peak_list._get(peak_id)

        return self._apply("flag" if flagged else "unflag", set_flag)

    def apply(self, action: str, mutation: Callable[[PeakList], _ResultT]) -> _ResultT:
        """Apply a caller-defined peak-list mutation as one undoable edit."""
        return self._apply(str(action), lambda: mutation(self._peak_list))

    def undo(self) -> bool:
        """Undo the newest edit, returning ``False`` when history is empty."""
        if not self._undo:
            return False
        edit = self._undo[-1]
        self._restore(edit.before)
        self._undo.pop()
        self._redo.append(edit)
        return True

    def redo(self) -> bool:
        """Redo the newest undone edit, returning ``False`` when unavailable."""
        if not self._redo:
            return False
        edit = self._redo[-1]
        self._restore(edit.after)
        self._redo.pop()
        self._undo.append(edit)
        return True

    def clear(self) -> None:
        """Forget undo/redo entries without changing the peak list."""
        self._undo.clear()
        self._redo.clear()

    def _apply(self, action: str, mutation: Callable[[], _ResultT]) -> _ResultT:
        before = self._snapshot()
        try:
            result = mutation()
            after = self._snapshot()
        except Exception:
            # Restoring from the independent pre-edit copy makes even a badly
            # behaved mutation that changes state and then raises atomic.
            self._peak_list.peaks[:] = list(before)
            raise
        self._undo.append(_PeakEdit(action=action, before=before, after=after))
        # A successful edit after undo starts a new branch.
        self._redo.clear()
        return result

    def _snapshot(self) -> _Snapshot:
        return tuple(deepcopy(self._peak_list.peaks))

    def _restore(self, snapshot: _Snapshot) -> None:
        # Clone before touching live state. If deepcopy fails, neither the peak
        # list nor the history stacks have been modified.
        restored = list(deepcopy(snapshot))
        self._peak_list.peaks[:] = restored
