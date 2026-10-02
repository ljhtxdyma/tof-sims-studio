from pathlib import Path

import pytest

from tof_sims_studio.core.operation_journal import OperationJournal
from tof_sims_studio.core.operation_record import OperationIssue, OperationRecord


def test_extended_operation_record_round_trips_json_compatible_payload():
    issue = OperationIssue.create(
        severity="warning",
        code="high_residual",
        message="Review the calibration fit.",
        details={"limit_ppm": 60.0},
    )
    record = OperationRecord.create(
        operation_key="mass_calibration",
        title="Mass Calibration",
        status="warning",
        summary="Calibration applied with a warning.",
        dataset="sample.raw",
        dataset_id="sha256:abc",
        dataset_source=r"C:\data\sample.raw",
        input_revision_id="rev-1",
        output_revision_id="rev-2",
        parent_record_ids=("import-record",),
        request_id="request-1",
        parameters={"source": Path("references.csv")},
        results={"RMS residual (ppm)": float("nan")},
        issues=(issue,),
    )

    payload = record.to_dict()
    restored = OperationRecord.from_dict(payload)

    assert restored.to_dict() == payload
    assert restored.request_id == "request-1"
    assert restored.dataset_id == "sha256:abc"
    assert restored.input_revision_id == "rev-1"
    assert restored.output_revision_id == "rev-2"
    assert restored.issues == (issue,)


def test_legacy_operation_payload_gets_compatible_lifecycle_defaults():
    record = OperationRecord.from_dict(
        {
            "record_id": "legacy-record",
            "operation_key": "peak_search",
            "title": "Peak Search",
            "status": "success",
            "summary": "Done",
            "parameters": {},
            "results": {},
            "evidence_columns": [],
            "evidence_rows": [],
            "notes": [],
            "provenance": {},
            "created_at": "2026-07-15T08:00:00+00:00",
        }
    )

    assert record.request_id == "legacy-record"
    assert record.lifecycle == "completed"
    assert record.started_at == record.created_at
    assert record.finished_at == record.created_at


def test_journal_succeeds_in_place_with_revision_lineage():
    journal = OperationJournal()
    running = journal.begin(
        operation_key="pca",
        title="PCA",
        summary="Running PCA.",
        dataset="sample.raw",
        dataset_id="dataset-1",
        input_revision_id="rev-2",
        parent_record_ids=("calibration-record",),
        parameters={"Components": 3},
        request_id="pca-request",
    )

    finished = journal.succeed(
        running.request_id,
        summary="PCA completed.",
        output_revision_id="rev-3",
        results={"Returned components": 3},
        evidence_columns=("Component", "Variance"),
        evidence_rows=(("PC1", 80.0),),
        provenance={"Backend": "CPU"},
    )

    assert len(journal) == 1
    assert journal.records[0] is finished
    assert finished.record_id == running.record_id
    assert finished.request_id == running.request_id
    assert finished.status == "success"
    assert finished.lifecycle == "completed"
    assert finished.input_revision_id == "rev-2"
    assert finished.output_revision_id == "rev-3"
    assert finished.parent_record_ids == ("calibration-record",)
    assert finished.finished_at is not None
    assert finished.finished_at >= finished.started_at
    assert finished.duration_ms is not None and finished.duration_ms >= 0.0


def test_journal_terminal_methods_preserve_one_row_and_structured_issues():
    warning_journal = OperationJournal()
    warning = warning_journal.begin(
        operation_key="calibration",
        title="Calibration",
        request_id="warning-request",
    )
    warning_done = warning_journal.warn(
        warning.request_id,
        issues=(
            OperationIssue.create(
                severity="warning",
                code="review_fit",
                message="Residual is above the preferred threshold.",
            ),
        ),
    )
    assert len(warning_journal) == 1
    assert warning_done.status == "warning"
    assert warning_done.lifecycle == "completed"
    assert warning_done.issues[0].code == "review_fit"

    failed_journal = OperationJournal()
    failed = failed_journal.begin(
        operation_key="mcr",
        title="MCR",
        request_id="failed-request",
    )
    failed_done = failed_journal.fail(failed.request_id, error=ValueError("empty data"))
    assert len(failed_journal) == 1
    assert failed_done.status == "error"
    assert failed_done.lifecycle == "failed"
    assert failed_done.issues[0].code == "operation_failed"
    assert dict(failed_done.issues[0].details)["exception_type"] == "ValueError"

    cancelled_journal = OperationJournal()
    cancelled = cancelled_journal.begin(
        operation_key="kmeans",
        title="K-Means",
        request_id="cancelled-request",
    )
    cancelled_done = cancelled_journal.cancel(
        cancelled.request_id,
        reason="Superseded by a newer request.",
    )
    assert len(cancelled_journal) == 1
    assert cancelled_done.status == "info"
    assert cancelled_done.lifecycle == "cancelled"
    assert cancelled_done.issues[0].code == "operation_cancelled"


def test_journal_rejects_duplicate_and_second_terminal_transition():
    journal = OperationJournal()
    running = journal.begin(
        operation_key="peak_search",
        title="Peak Search",
        request_id="same-request",
    )
    with pytest.raises(ValueError, match="duplicate"):
        journal.begin(
            operation_key="peak_search",
            title="Peak Search",
            request_id="same-request",
        )

    journal.succeed(running.request_id)
    with pytest.raises(ValueError, match="already terminal"):
        journal.fail(running.request_id, error="late failure")


def test_journal_save_load_round_trip(tmp_path):
    journal = OperationJournal()
    first = journal.begin(
        operation_key="data_import",
        title="Data Import",
        dataset="sample.raw",
        dataset_id="dataset-1",
        input_revision_id="source",
        request_id="import-request",
    )
    journal.succeed(
        first.request_id,
        output_revision_id="rev-1",
        results={"Events": 1234},
    )
    journal.begin(
        operation_key="annotation",
        title="Annotation",
        input_revision_id="rev-1",
        request_id="annotation-request",
    )
    target = tmp_path / "audit" / "operations.json"

    written = journal.save(target)
    restored = OperationJournal.load(target)

    assert written == target
    assert restored.to_dict() == journal.to_dict()
    assert restored.get("annotation-request").lifecycle == "running"
    assert not list(target.parent.glob(f".{target.name}.*.tmp"))


def test_failed_atomic_save_preserves_previous_journal(monkeypatch, tmp_path):
    import tof_sims_studio.core.operation_journal as journal_module

    target = tmp_path / "operations.json"
    journal = OperationJournal()
    journal.begin(
        operation_key="first",
        title="First",
        request_id="first-request",
    )
    journal.save(target)
    previous = target.read_bytes()
    journal.begin(
        operation_key="second",
        title="Second",
        request_id="second-request",
    )

    def fail_replace(_source, _target):
        raise OSError("replace failed")

    monkeypatch.setattr(journal_module.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        journal.save(target)

    assert target.read_bytes() == previous
    assert not list(tmp_path.glob(f".{target.name}.*.tmp"))
