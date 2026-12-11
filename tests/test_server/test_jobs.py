"""Tests for the web server background job manager (server/jobs.py)."""
from __future__ import annotations

import json
import logging
import time
from threading import Event
import weakref

import pytest


class TestJobManagerSubmit:
    def test_job_completes_with_result(self):
        from tof_sims_studio.server.jobs import JobManager

        manager = JobManager()
        job_id = manager.submit("demo", lambda progress, cancel: 42)
        manager.wait(job_id, timeout=5)

        job = manager.get(job_id)
        assert job["status"] == "succeeded"
        assert job["result"] == 42
        assert job["error"] is None

    def test_job_failure_records_error(self):
        from tof_sims_studio.server.jobs import JobManager

        def boom(progress, cancel):
            raise RuntimeError("kaboom")

        manager = JobManager()
        job_id = manager.submit("demo", boom)
        manager.wait(job_id, timeout=5)

        job = manager.get(job_id)
        assert job["status"] == "failed"
        assert "kaboom" in job["error"]

    def test_progress_callback_updates_job(self):
        from tof_sims_studio.server.jobs import JobManager

        def work(progress, cancel):
            progress(0.25, "quarter")
            progress(0.9, "almost")
            return "done"

        manager = JobManager()
        job_id = manager.submit("demo", work)
        manager.wait(job_id, timeout=5)

        job = manager.get(job_id)
        assert job["status"] == "succeeded"
        assert job["progress"] == 1.0
        # The last progress message stays visible after completion.
        assert job["message"] == "almost"

    def test_cancel_flag_stops_cooperative_job(self):
        from tof_sims_studio.server.jobs import JobManager

        started = Event()

        def work(progress, cancel):
            started.set()
            for _ in range(200):
                if cancel():
                    raise RuntimeError("cancelled by user")
                time.sleep(0.01)
            return "never"

        manager = JobManager()
        job_id = manager.submit("demo", work)
        # Cancelling before the worker claims the job would cancel the pending
        # record instead of the running one, so wait for execution to begin.
        assert started.wait(5)
        manager.cancel(job_id)
        manager.wait(job_id, timeout=5)

        job = manager.get(job_id)
        assert job["status"] == "failed"
        assert "cancel" in job["error"].lower()

    def test_cancellation_sets_status_cancelled_when_supported(self):
        """Jobs raising the shared AnalysisCancelled land in status=cancelled."""
        from tof_sims_studio.core.cancellation import AnalysisCancelled
        from tof_sims_studio.server.jobs import JobManager

        def work(progress, cancel):
            raise AnalysisCancelled()

        manager = JobManager()
        job_id = manager.submit("demo", work)
        manager.wait(job_id, timeout=5)

        job = manager.get(job_id)
        assert job["status"] == "cancelled"
        assert job["result"] is None

    def test_unknown_job_raises_keyerror(self):
        from tof_sims_studio.server.jobs import JobManager

        manager = JobManager()
        with pytest.raises(KeyError):
            manager.get("nope")

    def test_events_stream_emits_frames(self):
        from tof_sims_studio.server.jobs import JobManager

        def work(progress, cancel):
            progress(0.5, "halfway")
            return "ok"

        manager = JobManager()
        job_id = manager.submit("demo", work)
        frames: list[str] = []
        for frame in manager.events(job_id, poll_s=0.01):
            frames.append(frame)
            if '"succeeded"' in frame:
                break

        assert any('"progress"' in f and "0.5" in f for f in frames)
        assert frames[-1].endswith("\n\n")  # SSE framing

    def test_list_reports_job_kinds(self):
        from tof_sims_studio.server.jobs import JobManager

        manager = JobManager()
        manager.submit("open", lambda p, c: 1)
        manager.submit("annotate", lambda p, c: 2)
        manager.wait_all(timeout=5)

        kinds = {job["kind"] for job in manager.list()}
        assert kinds == {"open", "annotate"}


def test_queued_cancel_releases_captured_payload_without_waiting_for_a_worker():
    from tof_sims_studio.server.jobs import JobManager

    class Payload:
        pass

    started, release = Event(), Event()
    invoked = []
    manager = JobManager(max_workers=1)
    try:
        def blocker(progress, cancel):
            started.set()
            assert release.wait(5)

        manager.submit("blocker", blocker)
        assert started.wait(5)
        payload = Payload()
        captured = weakref.ref(payload)

        def queued(progress, cancel, data=payload):
            invoked.append(True)
            return data

        job_id = manager.submit("queued", queued)
        del payload, queued
        assert captured() is not None
        assert manager.cancel(job_id)
        assert captured() is None
        manager.wait(job_id, timeout=0.1)
        assert manager.get(job_id)["status"] == "cancelled"
        assert not manager._pending_functions
        assert '"cancelled"' in list(manager.events(job_id))[-1]
        assert manager._readers == {}
        assert manager.cancel(job_id)  # idempotent terminal cancellation
        assert sum('"cancelled"' in frame for frame in manager.events(job_id)) == 1
    finally:
        release.set()
        manager.shutdown()
    assert invoked == []


def test_cancelled_queue_stub_can_run_after_its_history_was_pruned():
    from tof_sims_studio.server.jobs import JobManager

    started, release = Event(), Event()
    manager = JobManager(max_workers=1, max_completed_jobs=1, completed_grace_s=0)
    calls = []
    try:
        def blocker(progress, cancel):
            started.set()
            assert release.wait(5)

        manager.submit("blocker", blocker)
        assert started.wait(5)
        cancelled = manager.submit("queued", lambda p, c: calls.append("cancelled"))
        manager.cancel(cancelled)
        newer = manager.submit("queued", lambda p, c: calls.append("newer"))
        manager.cancel(newer)
        with pytest.raises(KeyError):
            manager.get(cancelled)
        # A subsequently queued live job must still execute after both no-op
        # stubs. Pin its history so aggressive retention cannot race this read.
        final = manager.submit("live", lambda p, c: calls.append("live"))
        stream = manager.events(final)
        next(stream)
        release.set()
        manager.wait(final, 5)
        assert manager.get(final)["status"] == "succeeded"
        assert '"succeeded"' in list(stream)[-1]
        assert calls == ["live"]
        assert not manager._pending_functions
    finally:
        release.set()
        manager.shutdown()


def test_cancel_after_execution_claim_keeps_cooperative_running_semantics():
    from tof_sims_studio.core.cancellation import AnalysisCancelled
    from tof_sims_studio.server.jobs import JobManager

    started, release = Event(), Event()
    manager = JobManager(max_workers=1)
    try:
        def running(progress, cancel):
            started.set()
            assert release.wait(5)
            if cancel():
                raise AnalysisCancelled()

        job_id = manager.submit("running", running)
        assert started.wait(5)
        manager.cancel(job_id)
        assert manager.get(job_id)["status"] == "running"
        release.set()
        manager.wait(job_id, 5)
        assert manager.get(job_id)["status"] == "cancelled"
    finally:
        release.set()
        manager.shutdown()


def test_rejected_submission_releases_queued_callable():
    from tof_sims_studio.server.jobs import JobManager

    manager = JobManager()
    manager.shutdown()
    with pytest.raises(RuntimeError):
        manager.submit("rejected", lambda p, c: None)
    assert manager._pending_functions == {}
    assert manager.list() == []


@pytest.mark.parametrize("exception_type,args,expected", [
    (MemoryError, (), "MemoryError"),
    (RuntimeError, (" \t\n",), "RuntimeError"),
    (ValueError, ("Invalid stream: synthetic-sensitive-value",),
     "Invalid stream: synthetic-sensitive-value"),
])
def test_failed_job_preserves_nonempty_reason_and_safe_stack_without_retaining_source(
    caplog, exception_type, args, expected,
):
    from tof_sims_studio.server.jobs import JobManager

    class Source:
        pass

    source = Source()
    captured = weakref.ref(source)
    manager = JobManager(max_workers=1)
    caplog.set_level(logging.ERROR, logger="tof_sims_studio.server.jobs")

    def failing_job(progress, cancel, data=source):
        assert data is not None
        raise exception_type(*args)

    try:
        job_id = manager.submit("failure", failing_job, label="synthetic-sensitive-label")
        del source, failing_job
        manager.wait(job_id, timeout=2)
    finally:
        manager.shutdown()

    job = manager.get(job_id)
    assert job["status"] == "failed" and job["result"] is None
    assert job["error"] == expected
    frames = [json.loads(frame.removeprefix("data: ")) for frame in manager.events(job_id)]
    assert frames[-1] == {"event": "failed", "error": expected}
    assert manager._pending_functions == {} and manager._readers == {}
    assert captured() is None
    records = [record for record in caplog.records
               if record.name == "tof_sims_studio.server.jobs"]
    assert len(records) == 1
    diagnostic = records[0].getMessage()
    assert exception_type.__name__ in diagnostic and job_id in diagnostic
    assert "Traceback (frames only)" in diagnostic
    assert "test_jobs.py" in diagnostic and "failing_job" in diagnostic
    assert "synthetic-sensitive" not in diagnostic
    assert records[0].exc_info is None, "Raw exception messages/locals must not reach the log sink"


def test_cancelled_job_is_not_logged_as_a_failure_and_releases_readers(caplog):
    from tof_sims_studio.core.cancellation import AnalysisCancelled
    from tof_sims_studio.server.jobs import JobManager

    manager = JobManager(max_workers=1)
    caplog.set_level(logging.ERROR, logger="tof_sims_studio.server.jobs")

    def cancelled_job(progress, cancel):
        raise AnalysisCancelled()

    try:
        job_id = manager.submit("cancelled", cancelled_job)
        manager.wait(job_id, timeout=2)
    finally:
        manager.shutdown()
    assert manager.get(job_id)["status"] == "cancelled"
    assert manager.get(job_id)["error"] is None
    assert '"cancelled"' in list(manager.events(job_id))[-1]
    assert manager._pending_functions == {} and manager._readers == {}
    assert not [record for record in caplog.records if record.name == "tof_sims_studio.server.jobs"]


def test_failed_log_sink_does_not_leave_a_running_job(monkeypatch):
    from tof_sims_studio.server.jobs import JobManager

    def failed_sink(*_args, **_kwargs):
        raise OSError("Diagnostic sink unavailable")

    monkeypatch.setattr(logging.getLogger("tof_sims_studio.server.jobs"), "error", failed_sink)
    manager = JobManager(max_workers=1)

    def failed_job(progress, cancel):
        raise MemoryError()

    try:
        job_id = manager.submit("failure", failed_job)
        manager.wait(job_id, timeout=2)
    finally:
        manager.shutdown()
    job = manager.get(job_id)
    assert job["status"] == "failed" and job["error"] == "MemoryError"
    assert '"failed"' in list(manager.events(job_id))[-1]
    assert manager._pending_functions == {} and manager._readers == {}
