"""Bounded job history must preserve clients consuming live/terminal jobs."""
from concurrent.futures import ThreadPoolExecutor
import asyncio
import json
from threading import Event
from types import SimpleNamespace
import weakref

import pytest

from tof_sims_studio.core.cancellation import AnalysisCancelled
from tof_sims_studio.server import jobs as jobs_module
from tof_sims_studio.server.jobs import JobManager


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(jobs_module, "time", SimpleNamespace(
        monotonic=lambda: now[0], time=lambda: now[0],
    ))
    return now


def complete(manager, value=42):
    job = manager.submit("test", lambda progress, cancel: value)
    manager.wait(job, timeout=5)
    return job


def test_completed_count_limit_releases_results_and_auxiliary_state(clock):
    class Payload:
        pass

    manager = JobManager(max_completed_jobs=2, completed_grace_s=0)
    try:
        payload = Payload()
        reference = weakref.ref(payload)
        first = complete(manager, payload)
        del payload
        second = complete(manager)
        third = complete(manager)
        assert reference() is None
        assert {job["id"] for job in manager.list()} == {second, third}
        with pytest.raises(KeyError):
            manager.get(first)
        for mapping in (manager._events, manager._event_sequences,
                        manager._cancel_flags, manager._completed_at):
            assert first not in mapping
    finally:
        manager.shutdown()


def test_grace_preserves_recent_result_then_count_prunes_oldest(clock):
    manager = JobManager(max_completed_jobs=1, completed_grace_s=60)
    try:
        first = complete(manager)
        clock[0] += 30
        second = complete(manager)
        assert len(manager.list()) == 2
        clock[0] += 30
        assert [job["id"] for job in manager.list()] == [second]
        with pytest.raises(KeyError):
            manager.cancel(first)
    finally:
        manager.shutdown()


def test_ttl_expires_even_below_count_limit(clock):
    manager = JobManager(completed_ttl_s=10, completed_grace_s=1)
    try:
        job = complete(manager)
        clock[0] += 10
        assert manager.list() == []
        with pytest.raises(KeyError):
            manager.get(job)
    finally:
        manager.shutdown()


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled"])
def test_progress_replay_is_bounded_and_keeps_terminal_event(outcome):
    manager = JobManager(max_events_per_job=8)
    try:
        def work(progress, cancel):
            for i in range(1000):
                progress(i / 1000, str(i))
            if outcome == "failed":
                raise ValueError("expected")
            if outcome == "cancelled":
                raise AnalysisCancelled()
            return 42

        job = manager.submit("test", work)
        manager.wait(job, timeout=5)
        frames = [json.loads(frame.removeprefix("data: ")) for frame in manager.events(job)]
        assert len(frames) == 8
        assert frames[-1]["event"] == outcome
        assert frames[-2]["message"] == "999"
        assert manager.get(job)["status"] == outcome
    finally:
        manager.shutdown()


def test_slow_sse_reader_survives_overflow_and_ttl_then_releases_record(clock):
    finish = Event()
    manager = JobManager(max_events_per_job=4, completed_ttl_s=10, completed_grace_s=0)
    stream = None
    try:
        def work(progress, cancel):
            assert finish.wait(5)
            for i in range(100):
                progress(i / 100, str(i))

        job = manager.submit("test", work)
        stream = manager.events(job)
        assert '"started"' in next(stream)
        finish.set()
        manager.wait(job, timeout=5)
        clock[0] += 100
        assert manager.get(job)["status"] == "succeeded"
        remaining = list(stream)
        assert len(remaining) == 4
        assert '"succeeded"' in remaining[-1]
        assert manager.list() == []
    finally:
        finish.set()
        if stream is not None:
            stream.close()
        manager.shutdown()


def test_running_and_waiting_jobs_are_not_evicted(clock, monkeypatch):
    finish, waiting = Event(), Event()
    manager = JobManager(completed_ttl_s=10, completed_grace_s=0)
    original_wait = manager._condition.wait

    def observed_wait(timeout=None):
        waiting.set()
        return original_wait(timeout)

    monkeypatch.setattr(manager._condition, "wait", observed_wait)
    try:
        job = manager.submit("test", lambda p, c: finish.wait(5))
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiter = pool.submit(manager.wait, job, 5)
            assert waiting.wait(5)
            clock[0] += 100
            assert manager.get(job)["status"] == "running"
            finish.set()
            waiter.result(timeout=5)
        assert manager.get(job)["status"] == "succeeded"
        assert manager._readers == {}
    finally:
        finish.set()
        manager.shutdown()


def test_closed_sse_reader_does_not_pin_expired_history(clock):
    manager = JobManager(completed_ttl_s=10, completed_grace_s=0)
    try:
        job = complete(manager)
        stream = manager.events(job)
        next(stream)
        clock[0] += 100
        assert len(manager.list()) == 1
        stream.close()
        assert manager.list() == []
        assert manager._readers == {}
    finally:
        manager.shutdown()


def test_submit_after_shutdown_does_not_leave_running_record():
    manager = JobManager()
    manager.shutdown()
    with pytest.raises(RuntimeError):
        manager.submit("test", lambda p, c: None)
    assert manager.list() == []
    assert manager._cancel_flags == {}


@pytest.mark.parametrize("options", [
    {"max_completed_jobs": 0}, {"max_events_per_job": 1},
    {"completed_ttl_s": 1, "completed_grace_s": 2},
    {"completed_ttl_s": float("inf")}, {"completed_grace_s": -1},
])
def test_invalid_retention_policy_is_rejected(options):
    with pytest.raises(ValueError):
        JobManager(**options)


def events_route(manager):
    from tof_sims_studio.server.app import create_app

    app = create_app(jobs=manager)
    return next(route.endpoint for route in app.routes
                if getattr(route, "path", None) == "/api/jobs/{job_id}/events")


def test_sse_route_pins_before_headers_and_releases_after_terminal(clock):
    manager = JobManager(completed_ttl_s=10, completed_grace_s=0)
    try:
        job = complete(manager)
        response = events_route(manager)(job)
        assert manager._readers == {job: 1}
        clock[0] += 10
        assert manager.get(job)["status"] == "succeeded"
        messages = []

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            messages.append(message)

        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
        assert messages[0]["status"] == 200
        assert b'"succeeded"' in b"".join(item.get("body", b"") for item in messages)
        assert manager._readers == {}
        assert manager.list() == []
    finally:
        manager.shutdown()


def test_sse_expired_before_acquisition_is_404(clock):
    from fastapi import HTTPException

    manager = JobManager(completed_ttl_s=10, completed_grace_s=0)
    try:
        job = complete(manager)
        clock[0] += 10
        with pytest.raises(HTTPException) as error:
            events_route(manager)(job)
        assert error.value.status_code == 404
        assert manager._readers == {}
    finally:
        manager.shutdown()


def test_sse_header_send_failure_releases_unconsumed_reader(clock):
    from starlette.requests import ClientDisconnect

    manager = JobManager(completed_ttl_s=10, completed_grace_s=0)
    try:
        job = complete(manager)
        response = events_route(manager)(job)
        clock[0] += 10

        async def receive():
            return {"type": "http.request"}

        async def send(message):
            raise OSError("client disconnected before headers")

        with pytest.raises(ClientDisconnect):
            asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
        assert manager._readers == {}
        assert manager.list() == []
    finally:
        manager.shutdown()


def test_sse_disconnect_during_silent_running_job_releases_reader():
    finish = Event()
    manager = JobManager()
    try:
        job = manager.submit("silent", lambda p, c: finish.wait(5))
        response = events_route(manager)(job)

        async def disconnected_response():
            started = asyncio.Event()

            async def receive():
                await started.wait()
                # Allow the stream to request its next, otherwise silent frame.
                await asyncio.sleep(0.03)
                return {"type": "http.disconnect"}

            async def send(message):
                if message["type"] == "http.response.body":
                    started.set()

            await asyncio.wait_for(response({"type": "http", "asgi": {"spec_version": "2.3"}},
                                            receive, send), timeout=1)

        asyncio.run(disconnected_response())
        assert manager.get(job)["status"] == "running"
        assert manager._readers == {}
    finally:
        finish.set()
        manager.shutdown()
