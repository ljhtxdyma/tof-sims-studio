"""Background job manager for the web server: threads, progress, cancellation.

The web equivalent of the Qt ``workers/`` layer. Job functions receive
``(progress, cancel)`` where ``progress(fraction, message)`` publishes status
and ``cancel()`` reports a cooperative cancel request. Jobs raising
:class:`~tof_sims_studio.core.cancellation.AnalysisCancelled` are recorded as
``cancelled`` instead of failed, mirroring the Qt worker contract.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import traceback
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable

from tof_sims_studio.core.cancellation import AnalysisCancelled

JobFn = Callable[[Callable[[float, str], None], Callable[[], bool]], object]


class JobManager:
    """Runs jobs with bounded progress replay and retained terminal history.

    Completed records expire after ``completed_ttl_s``. Above
    ``max_completed_jobs``, the oldest eligible records are removed, but every
    result gets at least ``completed_grace_s`` for a client to retrieve it.
    Running jobs and records currently consumed by wait/SSE are never evicted;
    consequently the count limit is soft during bursts or active consumption.
    Cleanup is lazy on manager activity. SSE replays only the newest
    ``max_events_per_job`` frames; terminal frames are always retained until
    their entire job record is evicted.
    """

    def __init__(
        self, max_workers: int = 3, *, blocking_workers: int = 2,
        max_completed_jobs: int = 128,
        completed_ttl_s: float = 3600.0, completed_grace_s: float = 60.0,
        max_events_per_job: int = 256,
    ) -> None:
        if max_completed_jobs < 1 or max_events_per_job < 2:
            raise ValueError("History limits require at least one job and two events")
        if not 0 <= completed_grace_s <= completed_ttl_s < float("inf"):
            raise ValueError("Retention requires 0 <= grace <= finite TTL")
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="webjob")
        # Calls that cannot be interrupted (a single blocking HTTP request to a
        # local model) get their own workers so they can never occupy the slots
        # that loading, annotation and depth jobs need.
        self._blocking_pool = ThreadPoolExecutor(
            max_workers=blocking_workers, thread_name_prefix="webjob-blocking"
        )
        self._jobs: dict[str, dict[str, object]] = {}
        self._events: dict[str, deque[tuple[int, str]]] = {}
        self._event_sequences: dict[str, int] = {}
        self._condition = threading.Condition()
        self._cancel_flags: dict[str, threading.Event] = {}
        # Executor queue entries carry only small identities. Keeping queued
        # callables here lets cancellation release captured datasets immediately,
        # even while every worker is occupied and cannot dequeue its work item.
        self._pending_functions: dict[str, JobFn] = {}
        self._completed_at: dict[str, float] = {}
        self._readers: dict[str, int] = {}
        self._max_completed_jobs = max_completed_jobs
        self._completed_ttl_s = completed_ttl_s
        self._completed_grace_s = completed_grace_s
        self._max_events_per_job = max_events_per_job

    def _prune_locked(self) -> None:
        now = time.monotonic()
        remaining = len(self._completed_at)
        for job_id, completed in list(self._completed_at.items()):
            if self._readers.get(job_id, 0):
                continue
            age = now - completed
            expired = age >= self._completed_ttl_s
            excess = remaining > self._max_completed_jobs and age >= self._completed_grace_s
            if expired or excess:
                self._jobs.pop(job_id, None)
                self._events.pop(job_id, None)
                self._event_sequences.pop(job_id, None)
                self._cancel_flags.pop(job_id, None)
                self._completed_at.pop(job_id, None)
                remaining -= 1

    def _release_locked(self, job_id: str) -> None:
        count = self._readers[job_id] - 1
        if count:
            self._readers[job_id] = count
        else:
            self._readers.pop(job_id)
        self._prune_locked()

    # -- submission ----------------------------------------------------------

    def submit(self, kind: str, fn: JobFn, *, label: str = "", blocking: bool = False) -> str:
        job_id = uuid.uuid4().hex[:12]
        cancel_event = threading.Event()
        with self._condition:
            self._prune_locked()
            self._jobs[job_id] = {
                "id": job_id,
                "kind": kind,
                "label": label or kind,
                "status": "running",
                "progress": 0.0,
                "message": "",
                "result": None,
                "error": None,
                "created": time.time(),
            }
            self._events[job_id] = deque(maxlen=self._max_events_per_job)
            self._event_sequences[job_id] = 0
            self._cancel_flags[job_id] = cancel_event
            self._pending_functions[job_id] = fn
            self._emit(job_id, {"event": "started", "kind": kind})
            try:
                # Blocking jobs still queue here so a cancel that arrives before
                # execution prevents the call; _run hands the work to the
                # blocking pool once the job has been claimed.
                self._pool.submit(self._run, job_id, cancel_event, blocking)
            except RuntimeError:
                # An executor already shutting down must not leave a forever
                # running phantom record that can never be cancelled or pruned.
                self._jobs.pop(job_id)
                self._events.pop(job_id)
                self._event_sequences.pop(job_id)
                self._cancel_flags.pop(job_id)
                self._pending_functions.pop(job_id)
                raise
        return job_id

    def _run(self, job_id: str, cancel_event: threading.Event, blocking: bool = False) -> None:
        with self._condition:
            # Claiming execution and pre-start cancellation are atomic. A
            # cancelled record can already have expired before this stub runs.
            fn = self._pending_functions.pop(job_id, None)
        if fn is None:
            return

        def progress(fraction: float, message: str = "") -> None:
            with self._condition:
                job = self._jobs.get(job_id)
                if job is None:
                    # A blocking call abandoned by a cancellation may still
                    # report progress after its record expired.
                    return
                job["progress"] = max(0.0, min(1.0, float(fraction)))
                job["message"] = str(message)
                self._emit(
                    job_id,
                    {"event": "progress", "progress": job["progress"], "message": message},
                )
                self._condition.notify_all()

        def cancel() -> bool:
            return cancel_event.is_set()

        if blocking:
            # Hand the uninterruptible work to the blocking pool and free this
            # worker immediately. A cancel arriving before that pool starts the
            # call still prevents it (_run_blocking checks the flag first).
            try:
                self._blocking_pool.submit(
                    self._execute, job_id, fn, progress, cancel, cancel_event, True
                )
            except RuntimeError:
                # A shutting-down executor must not leave a record that can
                # never reach a terminal state.
                with self._condition:
                    job = self._jobs[job_id]
                    job["status"] = "failed"
                    job["error"] = "Server is shutting down"
                    self._emit(job_id, {"event": "failed", "error": job["error"]})
                    self._completed_at[job_id] = time.monotonic()
                    self._prune_locked()
                    self._condition.notify_all()
            return

        self._execute(job_id, fn, progress, cancel, cancel_event, False)

    def _execute(self, job_id, fn, progress, cancel, cancel_event, blocking) -> None:
        try:
            result = (
                self._run_blocking(job_id, fn, progress, cancel, cancel_event)
                if blocking
                else fn(progress, cancel)
            )
        except AnalysisCancelled:
            with self._condition:
                self._jobs[job_id]["status"] = "cancelled"
                self._emit(job_id, {"event": "cancelled"})
                self._completed_at[job_id] = time.monotonic()
                self._prune_locked()
                self._condition.notify_all()
            return
        except BaseException as exc:
            # Not only Exception: a call that raises SystemExit must not leave
            # a record that never leaves "running" (wait() would hang and the
            # event stream would never end).
            message = str(exc)
            error_type = type(exc).__name__
            if not isinstance(exc, Exception):
                message = f"{error_type}: {message}" if message.strip() else error_type
            error = message if message.strip() else error_type
            with self._condition:
                self._jobs[job_id]["status"] = "failed"
                self._jobs[job_id]["error"] = error
                self._emit(job_id, {"event": "failed", "error": error})
                self._completed_at[job_id] = time.monotonic()
                self._prune_locked()
                self._condition.notify_all()
            # Publish failure before consulting a log sink. Keep diagnostic
            # frames, but omit source lines, exception text and request values.
            stack = traceback.StackSummary.extract(
                traceback.walk_tb(exc.__traceback__), lookup_lines=False,
            )
            frames = "\n".join(
                f'  File "{frame.filename}", line {frame.lineno}, in {frame.name}'
                for frame in stack
            )
            logging.getLogger(__name__).error(
                "Background job %s failed (%s).\nTraceback (frames only):\n%s",
                job_id, error_type, frames,
            )
            return
        with self._condition:
            job = self._jobs[job_id]
            # A blocking call cannot check the cancel flag itself, so a cancel
            # recorded before the terminal state wins even when the watcher read
            # the outcome in the same instant (it polls the flag only between
            # joins). Checked under the lock that cancel() needs, so the same
            # cancel cannot end as "cancelled" or "succeeded" depending on timing.
            if blocking and cancel_event.is_set():
                job["status"] = "cancelled"
                self._emit(job_id, {"event": "cancelled"})
            else:
                job["status"] = "succeeded"
                job["result"] = result
                job["progress"] = 1.0
                self._emit(job_id, {"event": "succeeded"})
            self._completed_at[job_id] = time.monotonic()
            self._prune_locked()
            self._condition.notify_all()

    def _run_blocking(self, job_id, fn, progress, cancel, cancel_event):
        """Run a call that cannot be interrupted itself.

        A single blocking HTTP request to a local model cannot be cancelled
        from inside, so it runs on a daemon thread while the job watches the
        cancel flag. Cancelling publishes the terminal state immediately
        instead of after the model answers; the abandoned call finishes on its
        own and its result is discarded.
        """
        outcome: dict[str, object] = {}

        def target() -> None:
            try:
                outcome["result"] = fn(progress, cancel)
            except BaseException as exc:  # re-raised on the job thread below
                outcome["error"] = exc

        # A cancel that arrived while this job waited for a blocking worker
        # (after the shared pool claimed it) must still prevent the call.
        if cancel_event.is_set():
            raise AnalysisCancelled()
        thread = threading.Thread(
            target=target, daemon=True, name=f"webjob-call-{job_id}"
        )
        thread.start()
        while thread.is_alive():
            if cancel_event.is_set():
                raise AnalysisCancelled()
            thread.join(0.1)
        error = outcome.get("error")
        if error is not None:
            raise error
        return outcome.get("result")

    # -- queries ---------------------------------------------------------------

    def get(self, job_id: str) -> dict[str, object]:
        with self._condition:
            self._prune_locked()
            if job_id not in self._jobs:
                raise KeyError(job_id)
            return dict(self._jobs[job_id])

    def list(self) -> list[dict[str, object]]:
        with self._condition:
            self._prune_locked()
            return [dict(job) for job in self._jobs.values()]

    def result(self, job_id: str):
        return self.get(job_id)["result"]

    def cancel(self, job_id: str) -> bool:
        with self._condition:
            self._prune_locked()
            if job_id not in self._jobs:
                raise KeyError(job_id)
            self._cancel_flags[job_id].set()
            job = self._jobs[job_id]
            if job_id in self._pending_functions:
                self._pending_functions.pop(job_id)
                job["status"] = "cancelled"
                self._emit(job_id, {"event": "cancelled"})
                self._completed_at[job_id] = time.monotonic()
                self._prune_locked()
                self._condition.notify_all()
                return True
            if job["status"] == "running":
                job["message"] = "cancelling..."
        return True

    def wait(self, job_id: str, timeout: float | None = None) -> None:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            self._prune_locked()
            if job_id not in self._jobs:
                raise KeyError(job_id)
            self._readers[job_id] = self._readers.get(job_id, 0) + 1
            try:
                while self._jobs[job_id]["status"] == "running":
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if remaining is not None and remaining <= 0:
                        raise TimeoutError(f"job {job_id} did not finish in {timeout}s")
                    self._condition.wait(remaining)
            finally:
                self._release_locked(job_id)

    def wait_all(self, timeout: float | None = None) -> None:
        with self._condition:
            self._prune_locked()
            jobs = list(self._jobs)
            for job in jobs:
                self._readers[job] = self._readers.get(job, 0) + 1
        try:
            for job in jobs:
                self.wait(job, timeout=timeout)
        finally:
            with self._condition:
                for job in jobs:
                    self._release_locked(job)

    # -- event stream ------------------------------------------------------------

    def events(
        self, job_id: str, poll_s: float = 0.1, *, heartbeat: bool = False,
    ) -> Iterable[str]:
        """Yield SSE frames for a job until it reaches a terminal state."""
        with self._condition:
            self._prune_locked()
            if job_id not in self._jobs:
                raise KeyError(job_id)
            self._readers[job_id] = self._readers.get(job_id, 0) + 1
        seen = -1
        try:
            while True:
                with self._condition:
                    frames = [(seq, frame) for seq, frame in self._events[job_id] if seq > seen]
                    status = self._jobs[job_id]["status"]
                    if not frames and status == "running":
                        self._condition.wait(poll_s)
                if not frames and status == "running":
                    # Give the HTTP response a cancellation point even when a
                    # long-running job has no progress to report. Comments are
                    # ignored by EventSource and do not enter replay history.
                    if heartbeat:
                        yield ": keepalive\n\n"
                    continue
                for seq, frame in frames:
                    seen = seq
                    yield frame
                if status in {"succeeded", "failed", "cancelled"}:
                    return
        finally:
            with self._condition:
                self._release_locked(job_id)

    def _emit(self, job_id: str, payload: dict[str, object]) -> None:
        frame = json.dumps(payload, ensure_ascii=False, default=str)
        with self._condition:
            if job_id not in self._event_sequences:
                return
            sequence = self._event_sequences[job_id]
            self._event_sequences[job_id] = sequence + 1
            self._events[job_id].append((sequence, f"data: {frame}\n\n"))

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=False)
        self._blocking_pool.shutdown(wait=True, cancel_futures=False)
