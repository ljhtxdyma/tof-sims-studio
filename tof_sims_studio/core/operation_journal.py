"""Thread-safe, persistent lifecycle journal for scientific operations.

Production usage (MainWindow):
  - ``append(record)`` to add an already-terminal record (the common path).
  - ``cancel(request_id, reason)`` during startup crash-recovery, to mark
    operations left ``running`` by a previous session as cancelled. This
    relies on the lifecycle state machine and ``request_id`` matching.
  - ``records`` property for display, ``save``/``load`` for persistence.

The ``begin``/``succeed``/``warn``/``fail`` lifecycle transitions and the
revision-lineage fields (``input_revision_id``/``output_revision_id``/
``parent_record_ids``) are fully implemented and tested but not yet wired
into the worker lifecycle. They are retained because ``cancel`` depends on
the same state machine; removing them would break crash recovery. A future
worker-integration pass should route background tasks through ``begin`` ->
``succeed``/``fail`` so that ``request_id`` and ``started_at``/``finished_at``
are populated for every running operation, not just the crash-recovery path.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Mapping, Sequence
from uuid import uuid4

from tof_sims_studio.core.operation_record import OperationIssue, OperationRecord


OPERATION_JOURNAL_SCHEMA_VERSION = 1


def _merged(
    existing: tuple[tuple[str, object], ...],
    updates: Mapping[str, object] | None,
) -> dict[str, object]:
    values = dict(existing)
    if updates:
        values.update((str(key), value) for key, value in updates.items())
    return values


def _normalized_issues(
    values: Sequence[OperationIssue | Mapping[str, object]],
) -> tuple[OperationIssue, ...]:
    issues: list[OperationIssue] = []
    for value in values:
        if isinstance(value, OperationIssue):
            issues.append(value)
        elif isinstance(value, Mapping):
            issues.append(OperationIssue.from_dict(value))
        else:
            raise TypeError("issues must contain OperationIssue objects or mappings")
    return tuple(issues)


class OperationJournal:
    """Authoritative ordered operation history independent of Qt.

    ``begin`` appends one running record. A terminal method replaces that record
    at the same list position while preserving both ``record_id`` and
    ``request_id``. This avoids duplicate start/finish rows and gives workers a
    stable request key for success, warning, failure, cancellation, or retry UI.
    """

    def __init__(self, records: Sequence[OperationRecord] = ()):
        self._lock = RLock()
        self._records: list[OperationRecord] = []
        self._request_index: dict[str, int] = {}
        for record in records:
            self.append(record)

    @property
    def records(self) -> tuple[OperationRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)

    def append(self, record: OperationRecord) -> OperationRecord:
        """Append an existing record, rejecting ambiguous request identities."""
        if not isinstance(record, OperationRecord):
            raise TypeError("record must be an OperationRecord")
        with self._lock:
            if record.request_id in self._request_index:
                raise ValueError(f"duplicate operation request_id: {record.request_id}")
            self._request_index[record.request_id] = len(self._records)
            self._records.append(record)
        return record

    def get(self, request_id: str) -> OperationRecord:
        with self._lock:
            try:
                return self._records[self._request_index[str(request_id)]]
            except KeyError as exc:
                raise KeyError(f"unknown operation request_id: {request_id}") from exc

    def begin(
        self,
        *,
        operation_key: str,
        title: str,
        summary: str = "Operation started.",
        dataset: str = "",
        dataset_id: str = "",
        dataset_source: str = "",
        input_revision_id: str = "",
        parent_record_ids: Sequence[str] = (),
        parameters: Mapping[str, object] | None = None,
        provenance: Mapping[str, object] | None = None,
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
        request_id: str | None = None,
    ) -> OperationRecord:
        """Append and return a running operation record."""
        record = OperationRecord.create(
            operation_key=operation_key,
            title=title,
            status="info",
            lifecycle="running",
            summary=summary,
            dataset=dataset,
            dataset_id=dataset_id,
            dataset_source=dataset_source,
            input_revision_id=input_revision_id,
            parent_record_ids=parent_record_ids,
            parameters=parameters,
            provenance=provenance,
            issues=issues,
            request_id=request_id,
        )
        return self.append(record)

    def succeed(
        self,
        request_id: str,
        *,
        summary: str | None = None,
        output_revision_id: str | None = None,
        results: Mapping[str, object] | None = None,
        evidence_columns: Sequence[str] | None = None,
        evidence_rows: Sequence[Sequence[object]] | None = None,
        notes: Sequence[str] = (),
        provenance: Mapping[str, object] | None = None,
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
    ) -> OperationRecord:
        return self._finish(
            request_id,
            status="success",
            lifecycle="completed",
            summary=summary,
            output_revision_id=output_revision_id,
            results=results,
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=notes,
            provenance=provenance,
            issues=issues,
        )

    def warn(
        self,
        request_id: str,
        *,
        summary: str | None = None,
        output_revision_id: str | None = None,
        results: Mapping[str, object] | None = None,
        evidence_columns: Sequence[str] | None = None,
        evidence_rows: Sequence[Sequence[object]] | None = None,
        notes: Sequence[str] = (),
        provenance: Mapping[str, object] | None = None,
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
    ) -> OperationRecord:
        return self._finish(
            request_id,
            status="warning",
            lifecycle="completed",
            summary=summary,
            output_revision_id=output_revision_id,
            results=results,
            evidence_columns=evidence_columns,
            evidence_rows=evidence_rows,
            notes=notes,
            provenance=provenance,
            issues=issues,
        )

    def fail(
        self,
        request_id: str,
        *,
        summary: str | None = None,
        error: BaseException | str | None = None,
        code: str = "operation_failed",
        results: Mapping[str, object] | None = None,
        notes: Sequence[str] = (),
        provenance: Mapping[str, object] | None = None,
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
    ) -> OperationRecord:
        issue_values = list(issues)
        if error is not None:
            issue_values.append(
                OperationIssue.create(
                    severity="error",
                    code=code,
                    message=str(error),
                    details={"exception_type": type(error).__name__}
                    if isinstance(error, BaseException)
                    else None,
                )
            )
        resolved_summary = summary
        if resolved_summary is None and error is not None:
            resolved_summary = str(error)
        return self._finish(
            request_id,
            status="error",
            lifecycle="failed",
            summary=resolved_summary,
            results=results,
            notes=notes,
            provenance=provenance,
            issues=issue_values,
        )

    def cancel(
        self,
        request_id: str,
        *,
        summary: str | None = None,
        reason: str | None = None,
        notes: Sequence[str] = (),
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
    ) -> OperationRecord:
        issue_values = list(issues)
        if reason:
            issue_values.append(
                OperationIssue.create(
                    severity="info",
                    code="operation_cancelled",
                    message=reason,
                )
            )
        return self._finish(
            request_id,
            status="info",
            lifecycle="cancelled",
            summary=summary or reason or "Operation cancelled.",
            notes=notes,
            issues=issue_values,
        )

    def _finish(
        self,
        request_id: str,
        *,
        status: str,
        lifecycle: str,
        summary: str | None = None,
        output_revision_id: str | None = None,
        results: Mapping[str, object] | None = None,
        evidence_columns: Sequence[str] | None = None,
        evidence_rows: Sequence[Sequence[object]] | None = None,
        notes: Sequence[str] = (),
        provenance: Mapping[str, object] | None = None,
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
    ) -> OperationRecord:
        with self._lock:
            key = str(request_id)
            try:
                index = self._request_index[key]
            except KeyError as exc:
                raise KeyError(f"unknown operation request_id: {request_id}") from exc
            current = self._records[index]
            if current.lifecycle != "running":
                raise ValueError(
                    f"operation {request_id} is already terminal ({current.lifecycle})"
                )

            finished_at = datetime.now(timezone.utc)
            duration_ms = None
            if current.started_at is not None:
                duration_ms = max(
                    0.0,
                    (finished_at - current.started_at).total_seconds() * 1000.0,
                )
            finished = OperationRecord.create(
                operation_key=current.operation_key,
                title=current.title,
                status=status,
                lifecycle=lifecycle,
                summary=current.summary if summary is None else summary,
                dataset=current.dataset,
                dataset_id=current.dataset_id,
                dataset_source=current.dataset_source,
                input_revision_id=current.input_revision_id,
                output_revision_id=(
                    current.output_revision_id
                    if output_revision_id is None
                    else output_revision_id
                ),
                parent_record_ids=current.parent_record_ids,
                parameters=dict(current.parameters),
                results=_merged(current.results, results),
                evidence_columns=(
                    current.evidence_columns
                    if evidence_columns is None
                    else evidence_columns
                ),
                evidence_rows=(
                    current.evidence_rows if evidence_rows is None else evidence_rows
                ),
                notes=(*current.notes, *(str(note) for note in notes)),
                provenance=_merged(current.provenance, provenance),
                issues=(*current.issues, *_normalized_issues(issues)),
                duration_ms=duration_ms,
                request_id=current.request_id,
                record_id=current.record_id,
                created_at=current.created_at,
                started_at=current.started_at,
                finished_at=finished_at,
            )
            self._records[index] = finished
            return finished

    def to_dict(self) -> dict[str, object]:
        with self._lock:
            return {
                "schema_version": OPERATION_JOURNAL_SCHEMA_VERSION,
                "records": [record.to_dict() for record in self._records],
            }

    @classmethod
    def from_dict(cls, payload: Mapping[str, object] | Sequence[object]) -> "OperationJournal":
        if isinstance(payload, Mapping):
            schema_version = int(payload.get("schema_version", 0) or 0)
            if schema_version > OPERATION_JOURNAL_SCHEMA_VERSION:
                raise ValueError(
                    f"unsupported operation journal schema version: {schema_version}"
                )
            rows = payload.get("records", ())
        else:
            # Accept an early/plain list form for forward-compatible recovery.
            rows = payload
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise ValueError("journal records must be a sequence")
        records: list[OperationRecord] = []
        for row in rows:
            if not isinstance(row, Mapping):
                raise ValueError("each journal record must be a mapping")
            records.append(OperationRecord.from_dict(row))
        return cls(records)

    def save(self, path: str | Path) -> Path:
        """Atomically write a complete JSON journal in the target directory."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        payload = self.to_dict()
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(
                    payload,
                    handle,
                    ensure_ascii=False,
                    indent=2,
                    allow_nan=False,
                )
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return target

    @classmethod
    def load(cls, path: str | Path) -> "OperationJournal":
        target = Path(path)
        payload = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(payload, (Mapping, Sequence)) or isinstance(
            payload, (str, bytes)
        ):
            raise ValueError("journal root must be a mapping or sequence")
        return cls.from_dict(payload)
