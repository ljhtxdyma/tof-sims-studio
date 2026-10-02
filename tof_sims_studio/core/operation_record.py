"""Structured, auditable records for user-triggered scientific operations."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
import math
from pathlib import Path
from typing import Mapping, Sequence
from uuid import uuid4


OPERATION_RECORD_SCHEMA_VERSION = 1
_DISPLAY_STATUSES = {"success", "warning", "error", "info"}
_LIFECYCLE_STATES = {"running", "completed", "failed", "cancelled"}
_ISSUE_SEVERITIES = {"info", "warning", "error"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _parse_datetime(value: object, *, default: datetime | None = None) -> datetime | None:
    if value in (None, ""):
        return default
    if isinstance(value, datetime):
        return _aware_datetime(value)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return _aware_datetime(parsed)


def _json_value(value: object) -> object:
    """Normalize common scientific values into strict JSON-compatible data."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"__nonfinite_float__": str(value)}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return _aware_datetime(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return _json_value(value.value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_json_value(item) for item in sorted(value, key=repr)]

    # Avoid importing NumPy on application startup just for audit serialization.
    item = getattr(value, "item", None)
    if callable(item) and type(value).__module__.split(".", 1)[0] == "numpy":
        return _json_value(item())
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _restore_json_value(value: object) -> object:
    if isinstance(value, list):
        return [_restore_json_value(item) for item in value]
    if isinstance(value, dict):
        if set(value) == {"__nonfinite_float__"}:
            text = str(value["__nonfinite_float__"])
            return float(text)
        return {str(key): _restore_json_value(item) for key, item in value.items()}
    return value


def _pairs(values: Mapping[str, object] | None) -> tuple[tuple[str, object], ...]:
    if not values:
        return ()
    return tuple((str(key), value) for key, value in values.items())


def _mapping(value: object) -> dict[str, object]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return {str(key): _restore_json_value(item) for key, item in value.items()}
    try:
        return {str(key): _restore_json_value(item) for key, item in value}  # type: ignore[misc]
    except (TypeError, ValueError) as exc:
        raise ValueError("operation mapping fields must be mappings or key/value pairs") from exc


@dataclass(frozen=True)
class OperationIssue:
    """One structured warning or error attached to an operation."""

    severity: str
    code: str
    message: str
    details: tuple[tuple[str, object], ...] = ()

    @classmethod
    def create(
        cls,
        *,
        severity: str,
        code: str,
        message: str,
        details: Mapping[str, object] | None = None,
    ) -> "OperationIssue":
        normalized = str(severity).lower().strip()
        if normalized not in _ISSUE_SEVERITIES:
            raise ValueError(f"unsupported issue severity: {severity}")
        return cls(
            severity=normalized,
            code=str(code),
            message=str(message),
            details=_pairs(details),
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> "OperationIssue":
        return cls.create(
            severity=str(payload.get("severity", "info")),
            code=str(payload.get("code", "")),
            message=str(payload.get("message", "")),
            details=_mapping(payload.get("details")),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "details": _json_value(dict(self.details)),
        }


def _issues(
    values: Sequence[OperationIssue | Mapping[str, object]],
) -> tuple[OperationIssue, ...]:
    normalized: list[OperationIssue] = []
    for value in values:
        if isinstance(value, OperationIssue):
            normalized.append(value)
        elif isinstance(value, Mapping):
            normalized.append(OperationIssue.from_dict(value))
        else:
            raise TypeError("issues must contain OperationIssue objects or mappings")
    return tuple(normalized)


@dataclass(frozen=True)
class OperationRecord:
    """One immutable scientific-operation result shown in the UI history.

    Existing UI fields remain unchanged.  The additional lifecycle and revision
    fields let a non-Qt journal connect a running request to its terminal result
    and preserve dataset lineage across exports or application sessions.
    """

    operation_key: str
    title: str
    status: str
    summary: str
    dataset: str = ""
    parameters: tuple[tuple[str, object], ...] = ()
    results: tuple[tuple[str, object], ...] = ()
    evidence_columns: tuple[str, ...] = ()
    evidence_rows: tuple[tuple[object, ...], ...] = ()
    notes: tuple[str, ...] = ()
    provenance: tuple[tuple[str, object], ...] = ()
    duration_ms: float | None = None
    created_at: datetime = field(default_factory=_utc_now)
    record_id: str = field(default_factory=lambda: uuid4().hex)

    # Durable request/data lineage. Blank defaults preserve legacy callers.
    request_id: str = ""
    dataset_id: str = ""
    dataset_source: str = ""
    input_revision_id: str = ""
    output_revision_id: str = ""
    parent_record_ids: tuple[str, ...] = ()
    issues: tuple[OperationIssue, ...] = ()
    started_at: datetime | None = None
    finished_at: datetime | None = None
    lifecycle: str = "completed"

    def __post_init__(self) -> None:
        created = _aware_datetime(self.created_at)
        object.__setattr__(self, "created_at", created)
        if not self.request_id:
            object.__setattr__(self, "request_id", self.record_id)
        if self.started_at is None:
            object.__setattr__(self, "started_at", created)
        else:
            object.__setattr__(self, "started_at", _aware_datetime(self.started_at))
        if self.finished_at is not None:
            object.__setattr__(self, "finished_at", _aware_datetime(self.finished_at))
        elif self.lifecycle != "running":
            object.__setattr__(self, "finished_at", created)

    @classmethod
    def create(
        cls,
        *,
        operation_key: str,
        title: str,
        status: str,
        summary: str,
        dataset: str = "",
        parameters: Mapping[str, object] | None = None,
        results: Mapping[str, object] | None = None,
        evidence_columns: Sequence[str] = (),
        evidence_rows: Sequence[Sequence[object]] = (),
        notes: Sequence[str] = (),
        provenance: Mapping[str, object] | None = None,
        duration_ms: float | None = None,
        request_id: str | None = None,
        dataset_id: str = "",
        dataset_source: str = "",
        input_revision_id: str = "",
        output_revision_id: str = "",
        parent_record_ids: Sequence[str] = (),
        issues: Sequence[OperationIssue | Mapping[str, object]] = (),
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        lifecycle: str | None = None,
        created_at: datetime | None = None,
        record_id: str | None = None,
    ) -> "OperationRecord":
        """Build a normalized immutable record from convenient UI mappings."""
        normalized_status = str(status).lower().strip()
        if normalized_status not in _DISPLAY_STATUSES:
            raise ValueError(f"unsupported operation status: {status}")
        normalized_lifecycle = (
            str(lifecycle).lower().strip()
            if lifecycle is not None
            else ("failed" if normalized_status == "error" else "completed")
        )
        if normalized_lifecycle not in _LIFECYCLE_STATES:
            raise ValueError(f"unsupported operation lifecycle: {lifecycle}")
        columns = tuple(str(column) for column in evidence_columns)
        rows = tuple(tuple(row) for row in evidence_rows)
        if columns and any(len(row) != len(columns) for row in rows):
            raise ValueError("each evidence row must match evidence_columns")

        created = _aware_datetime(created_at or _utc_now())
        started = _aware_datetime(started_at or created)
        if finished_at is not None:
            finished = _aware_datetime(finished_at)
        elif normalized_lifecycle == "running":
            finished = None
        else:
            finished = created
        resolved_record_id = str(record_id or uuid4().hex)
        resolved_request_id = str(request_id or resolved_record_id)
        return cls(
            operation_key=str(operation_key),
            title=str(title),
            status=normalized_status,
            summary=str(summary),
            dataset=str(dataset),
            parameters=_pairs(parameters),
            results=_pairs(results),
            evidence_columns=columns,
            evidence_rows=rows,
            notes=tuple(str(note) for note in notes),
            provenance=_pairs(provenance),
            duration_ms=None if duration_ms is None else float(duration_ms),
            created_at=created,
            record_id=resolved_record_id,
            request_id=resolved_request_id,
            dataset_id=str(dataset_id),
            dataset_source=str(dataset_source),
            input_revision_id=str(input_revision_id),
            output_revision_id=str(output_revision_id),
            parent_record_ids=tuple(str(value) for value in parent_record_ids),
            issues=_issues(issues),
            started_at=started,
            finished_at=finished,
            lifecycle=normalized_lifecycle,
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> "OperationRecord":
        """Restore either the current schema or a legacy ``to_dict`` payload."""
        schema_version = int(payload.get("schema_version", 0) or 0)
        if schema_version > OPERATION_RECORD_SCHEMA_VERSION:
            raise ValueError(
                f"unsupported operation record schema version: {schema_version}"
            )
        created = _parse_datetime(payload.get("created_at"), default=_utc_now())
        assert created is not None
        started = _parse_datetime(payload.get("started_at"), default=created)
        lifecycle = payload.get("lifecycle")
        if lifecycle is None:
            lifecycle = "failed" if str(payload.get("status", "")).lower() == "error" else "completed"
        finished = _parse_datetime(payload.get("finished_at"))
        if finished is None and lifecycle != "running":
            finished = created
        issue_payload = payload.get("issues") or ()
        if not isinstance(issue_payload, Sequence) or isinstance(issue_payload, (str, bytes)):
            raise ValueError("issues must be a sequence")
        evidence_rows = payload.get("evidence_rows") or ()
        if not isinstance(evidence_rows, Sequence) or isinstance(evidence_rows, (str, bytes)):
            raise ValueError("evidence_rows must be a sequence")
        duration = _restore_json_value(payload.get("duration_ms"))
        return cls.create(
            operation_key=str(payload.get("operation_key", "")),
            title=str(payload.get("title", "")),
            status=str(payload.get("status", "info")),
            summary=str(payload.get("summary", "")),
            dataset=str(payload.get("dataset", "")),
            parameters=_mapping(payload.get("parameters")),
            results=_mapping(payload.get("results")),
            evidence_columns=tuple(str(value) for value in (payload.get("evidence_columns") or ())),
            evidence_rows=tuple(
                tuple(_restore_json_value(value) for value in row)  # type: ignore[arg-type]
                for row in evidence_rows
            ),
            notes=tuple(str(value) for value in (payload.get("notes") or ())),
            provenance=_mapping(payload.get("provenance")),
            duration_ms=(
                None if duration is None else float(duration)
            ),
            request_id=str(payload.get("request_id") or payload.get("record_id") or ""),
            dataset_id=str(payload.get("dataset_id", "")),
            dataset_source=str(payload.get("dataset_source", "")),
            input_revision_id=str(payload.get("input_revision_id", "")),
            output_revision_id=str(payload.get("output_revision_id", "")),
            parent_record_ids=tuple(str(value) for value in (payload.get("parent_record_ids") or ())),
            issues=tuple(
                OperationIssue.from_dict(value)
                if isinstance(value, Mapping)
                else value  # type: ignore[arg-type]
                for value in issue_payload
            ),
            started_at=started,
            finished_at=finished,
            lifecycle=str(lifecycle),
            created_at=created,
            record_id=str(payload.get("record_id") or uuid4().hex),
        )

    def to_dict(self) -> dict[str, object]:
        """Return a strict JSON-compatible audit representation."""
        return {
            "schema_version": OPERATION_RECORD_SCHEMA_VERSION,
            "record_id": self.record_id,
            "request_id": self.request_id,
            "operation_key": self.operation_key,
            "title": self.title,
            "status": self.status,
            "lifecycle": self.lifecycle,
            "summary": self.summary,
            "dataset": self.dataset,
            "dataset_id": self.dataset_id,
            "dataset_source": self.dataset_source,
            "input_revision_id": self.input_revision_id,
            "output_revision_id": self.output_revision_id,
            "parent_record_ids": list(self.parent_record_ids),
            "parameters": _json_value(dict(self.parameters)),
            "results": _json_value(dict(self.results)),
            "evidence_columns": list(self.evidence_columns),
            "evidence_rows": _json_value([list(row) for row in self.evidence_rows]),
            "notes": list(self.notes),
            "issues": [issue.to_dict() for issue in self.issues],
            "provenance": _json_value(dict(self.provenance)),
            "duration_ms": _json_value(self.duration_ms),
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at is not None else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at is not None else None,
        }
