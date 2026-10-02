"""Validated, auditable curation of the shared authoritative PeakList.

Spectrum samples and detector measurements are never modified by curation.
Callers serialize access to a session with their dataset state lock.
"""
from __future__ import annotations

from copy import deepcopy
import math
from time import perf_counter
from uuid import uuid4

from tof_sims_studio.core.operation_record import OperationRecord
from tof_sims_studio.core.peak_edit_history import PeakEditHistory
from tof_sims_studio.core.peaklist import PeakList

HISTORY_LIMIT = 20
AUDIT_LIMIT = 500


class PeakEditSession:
    """One generation/annotation identity with bounded undo and full audit."""

    def __init__(self, annotation, generation: int, source: str):
        if not isinstance(getattr(annotation, "peak_list", None), PeakList):
            raise ValueError("The current annotation has no editable peak list")
        self.annotation = annotation
        self.generation = generation
        self.source = source
        self.history = PeakEditHistory(annotation.peak_list)
        self.revision = uuid4().hex
        self.audit: list[OperationRecord] = []
        self._undo: list[tuple[int, str]] = []
        self._redo: list[tuple[int, str]] = []

    def matches(self, annotation, generation: int) -> bool:
        return (self.annotation is annotation and self.generation == generation
                and self.history.peak_list is getattr(annotation, "peak_list", None))

    def rebind_generation(self, generation: int) -> None:
        """Restore an inactive session with its complete history under a new axis revision.

        The owner must hold its state lock and restore this session's original
        annotation/PeakList too. Retaining the whole inactive session preserves
        both history snapshots and their audit links without copying spectra.
        A fresh mutation revision rejects requests captured before restoration.
        """
        self.generation = generation
        self.revision = uuid4().hex

    def context(self) -> dict:
        return {"generation": self.generation, "revision": self.revision,
                "can_undo": self.history.can_undo, "can_redo": self.history.can_redo,
                "undo_count": len(self._undo), "redo_count": len(self._redo),
                "history_limit": HISTORY_LIMIT, "audit_count": len(self.audit),
                "audit_limit": AUDIT_LIMIT}

    def execute(self, action: str, parameters: dict) -> OperationRecord:
        if len(self.audit) >= AUDIT_LIMIT:
            raise ValueError("Peak edit audit limit reached; export the audit before starting a new analysis")
        started = perf_counter()
        params = deepcopy(parameters)
        peak_list = self.history.peak_list
        parent = ()
        if action in {"undo", "redo"}:
            stack = self._undo if action == "undo" else self._redo
            if not stack:
                raise ValueError(f"No peak edit to {action}")
            peak_id, record_id = stack[-1]
            parent = (record_id,)
        elif action == "add":
            peak_id = peak_list._next_id()
        else:
            peak_id = params.get("peak_id")
            if not isinstance(peak_id, int) or isinstance(peak_id, bool):
                raise ValueError("peak_id is required")
            peak_list._get(peak_id)
        before = self._evidence(peak_id)
        prior_revision, next_revision = self.revision, uuid4().hex

        def record() -> OperationRecord:
            return OperationRecord.create(
                operation_key=f"peak_{action}", title=f"Peak {action}", status="success",
                summary=f"Manual peak curation: {action}", dataset=self.source,
                dataset_id=str(self.generation), dataset_source=self.source,
                input_revision_id=prior_revision, output_revision_id=next_revision,
                parent_record_ids=parent, parameters={**params, "peak_id": peak_id},
                results={"peak_count": len(peak_list.peaks), "before": before,
                         "after": self._evidence(peak_id)},
                provenance={"actor": "human", "interface": "web", "source": "manual",
                            "engine": "PeakList + PeakEditHistory",
                            "formula_mass": "deterministic neutral monoisotopic, shared annotation convention"},
                notes=("Spectrum samples, detector intensity and area are unchanged. "
                       "Added peaks have zero unmeasured intensity and area.",
                       "Candidate evidence is retained; manual assignment is not an automatic confidence grade."),
                duration_ms=(perf_counter() - started) * 1000,
            )

        if action in {"undo", "redo"}:
            getattr(self.history, action)()
            try:
                operation = record()
                operation.to_dict()
            except Exception:
                getattr(self.history, "redo" if action == "undo" else "undo")()
                raise
            source, target = (self._undo, self._redo) if action == "undo" else (self._redo, self._undo)
            target.append(source.pop())
        else:
            def mutate(collection):
                self._mutate(collection, action, peak_id, params)
                result = record()
                result.to_dict()  # Serialization failure is part of the atomic edit.
                return result

            operation = self.history.apply(action, mutate)
            self._undo.append((peak_id, operation.record_id))
            self._redo.clear()
            # The shared Qt history is intentionally unbounded. Bound only this
            # server session's full-list snapshots, preserving all audit records.
            del self.history._undo[:-HISTORY_LIMIT]
            del self._undo[:-HISTORY_LIMIT]
        self.revision = next_revision
        self.audit.append(operation)
        return operation

    def _evidence(self, peak_id: int) -> dict | None:
        try:
            return deepcopy(self.history.peak_list._get(peak_id).to_dict())
        except KeyError:
            return None

    def _mutate(self, peaks: PeakList, action: str, peak_id: int, params: dict) -> None:
        allowed = {
            "add": {"mass", "formula", "ion_label", "lo_mass", "hi_mass"},
            "update": {"peak_id", "formula", "ion_label", "lo_mass", "hi_mass"},
            "delete": {"peak_id"}, "flag": {"peak_id"}, "review": {"peak_id"},
        }
        if action not in allowed or set(params) - allowed[action]:
            raise ValueError("Unsupported peak edit action or fields")
        if action == "update" and set(params) == {"peak_id"}:
            raise ValueError("No peak changes supplied")
        if action == "delete":
            peaks.remove(peak_id)
            return
        if action == "add":
            mass = _number(params.get("mass"), "mass")
            axis = self.annotation.mass_axis
            if not float(axis[0]) <= mass <= float(axis[-1]):
                raise ValueError("Peak mass must lie within the current spectrum")
            peak = peaks.add_manual_peak(mass)
        else:
            peak = peaks._get(peak_id)
        if "formula" in params:
            formula = _text(params["formula"], "formula", 128)
            if formula:
                # Use the same neutral monoisotopic convention as PeakList and
                # the instrument-calibrated candidate table in both polarities.
                peaks.assign(peak_id, formula)
                if not math.isfinite(peak.mass_error_ppm):
                    raise ValueError("Formula must have a finite positive mass")
                peak.confidence = "manual"
            else:
                peak.formula = ""
                peak.mass_error_ppm = math.nan
                peak.confidence = ""
                peak.status = "unassigned"
        if "ion_label" in params:
            peak.ion_label = _text(params["ion_label"], "ion_label", 256)
        if "lo_mass" in params or "hi_mass" in params:
            lo = _number(params.get("lo_mass"), "lo_mass")
            hi = _number(params.get("hi_mass"), "hi_mass")
            if not lo < hi or not lo <= peak.mass <= hi:
                raise ValueError("Integration window must increase and contain the peak mass")
            if lo < float(self.annotation.mass_axis[0]) or hi > float(self.annotation.mass_axis[-1]):
                raise ValueError("Integration window must lie within the current spectrum")
            peak.lo_mass, peak.hi_mass = lo, hi
        if action == "flag":
            peaks.flag(peak_id)
        elif action == "review":
            peaks.unflag(peak_id)
        peak.provenance = "manual"
        peak.locked = True


def _number(value, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite positive number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{field} must be a finite positive number")
    return result


def _text(value, field: str, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 for char in value):
        raise ValueError(f"{field} must be text with at most {limit} characters")
    return value.strip()
