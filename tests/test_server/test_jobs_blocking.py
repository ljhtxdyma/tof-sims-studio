"""Blocking jobs (an uninterruptible call) must still cancel and must not starve."""
from __future__ import annotations

import time
from threading import Event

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
