"""Blocking jobs (an uninterruptible call) must still cancel and must not starve."""
from __future__ import annotations

import threading
import time
from threading import Event

import pytest

from tof_sims_studio.server.jobs import JobManager


def test_blocking_job_completes_with_result():
    manager = JobManager()
    job_id = manager.submit("llm", lambda progress, cancel: "answer", blocking=True)
    manager.wait(job_id, timeout=5)

    job = manager.get(job_id)
    assert job["status"] == "succeeded"
    assert job["result"] == "answer"


def test_blocking_job_failure_records_error():
    def boom(progress, cancel):
        raise RuntimeError("model unavailable")

    manager = JobManager()
    job_id = manager.submit("llm", boom, blocking=True)
    manager.wait(job_id, timeout=5)

    assert manager.get(job_id)["status"] == "failed"
    assert "model unavailable" in manager.get(job_id)["error"]


def test_blocking_job_cancels_without_waiting_for_the_call():
    manager = JobManager()
    started = Event()

    def slow_call(progress, cancel):
        started.set()
        time.sleep(5)
        return "late"

    job_id = manager.submit("llm", slow_call, blocking=True)
    assert started.wait(2)
    manager.cancel(job_id)
    manager.wait(job_id, timeout=2)

    assert manager.get(job_id)["status"] == "cancelled"


def test_blocking_jobs_do_not_occupy_the_shared_pool():
    manager = JobManager(max_workers=1, blocking_workers=1)
    release = Event()

    def slow_call(progress, cancel):
        release.wait(5)
        return "slow"

    blocking_id = manager.submit("llm", slow_call, blocking=True)
    quick_id = manager.submit("demo", lambda progress, cancel: "quick")

    manager.wait(quick_id, timeout=2)
    assert manager.get(quick_id)["result"] == "quick"

    release.set()
    manager.wait(blocking_id, timeout=5)
    assert manager.get(blocking_id)["result"] == "slow"


def test_blocking_job_cancelled_while_waiting_for_a_worker_never_starts_the_call():
    manager = JobManager(max_workers=2, blocking_workers=1)
    occupying_started, release = Event(), Event()
    calls = []

    def occupying_call(progress, cancel):
        calls.append("occupying")
        occupying_started.set()
        release.wait(5)
        return "occupying"

    def queued_call(progress, cancel):
        calls.append("queued")
        return "queued"

    occupying = manager.submit("llm", occupying_call, blocking=True)
    # The only blocking worker is taken before the second job exists, so that
    # job can only queue behind the first call.
    assert occupying_started.wait(2)
    queued = manager.submit("llm", queued_call, blocking=True)
    # ... and the shared pool has already claimed it, which is the window in
    # which a cancel no longer removes the pending call.
    deadline = time.monotonic() + 5.0
    while queued in manager._pending_functions and time.monotonic() < deadline:
        time.sleep(0.01)
    assert queued not in manager._pending_functions

    manager.cancel(queued)
    release.set()
    manager.wait(occupying, timeout=5)
    manager.wait(queued, timeout=5)

    assert manager.get(queued)["status"] == "cancelled"
    # A call that was started despite the cancel runs on its own thread; let any
    # such thread finish before judging whether the call was prevented.
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and any(
        thread.name.startswith("webjob-call-") for thread in threading.enumerate()
    ):
        time.sleep(0.01)
    assert calls == ["occupying"]


def test_blocking_job_cancelled_as_the_call_ends_is_never_recorded_as_succeeded():
    # The watcher polls the cancel flag only between joins. A cancel recorded
    # while the call is still running used to be missed whenever the call then
    # returned during that join: the outcome was read and the job recorded as
    # succeeded with a result, unlike the same cancel on a slower call.
    manager = JobManager()
    submitted = {}

    def call(progress, cancel):
        manager.cancel(submitted["id"])
        return "finished anyway"

    submitted["id"] = manager.submit("llm", call, blocking=True)
    manager.wait(submitted["id"], timeout=5)

    job = manager.get(submitted["id"])
    assert job["status"] == "cancelled"
    assert job["result"] is None
    assert '"cancelled"' in list(manager.events(submitted["id"]))[-1]


@pytest.mark.parametrize("blocking", [False, True])
def test_base_exception_from_a_job_records_failure_instead_of_staying_running(blocking):
    # SystemExit is not an Exception. It used to escape the job thread, so no
    # terminal state was ever recorded: wait() hung until its timeout and the
    # event stream never ended.
    def exiting_call(progress, cancel):
        raise SystemExit("model exited")

    manager = JobManager()
    job_id = manager.submit("llm", exiting_call, blocking=blocking)
    manager.wait(job_id, timeout=5)

    job = manager.get(job_id)
    assert job["status"] == "failed"
    assert job["result"] is None
    assert "SystemExit" in job["error"] and "model exited" in job["error"]
    assert '"failed"' in list(manager.events(job_id))[-1]
