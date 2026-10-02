"""Cooperative cancellation for long streaming passes.

A depth-profile RAW is hundreds of MB and a single streaming pass runs for tens of
seconds, so ``QThread.requestInterruption()`` on its own does nothing: nothing in
the pass ever asks whether it should stop. The pipelines are UI-free by repository
rule, so cancellation is expressed as a plain zero-argument callable that the
caller supplies -- workers pass ``self.isInterruptionRequested``.

Cancellation unwinds via :class:`AnalysisCancelled` rather than a sentinel return
value, so a partially accumulated result can never be mistaken for a complete one.
Callers are expected to catch it and report "cancelled", not "failed".
"""
from __future__ import annotations

from collections.abc import Callable

CancelCheck = Callable[[], bool]
ProgressCallback = Callable[[float], None]


class AnalysisCancelled(RuntimeError):
    """Raised inside a streaming pass when the caller asked it to stop."""


def raise_if_cancelled(should_cancel: CancelCheck | None) -> None:
    """Abort the current pass if ``should_cancel`` says so.

    Safe to call in a tight loop: a ``None`` check costs nothing, and the callable
    is only invoked when one was supplied.
    """
    if should_cancel is not None and should_cancel():
        raise AnalysisCancelled("analysis cancelled")


def cancellable_progress(
    should_cancel: CancelCheck | None,
    forward: ProgressCallback | None = None,
) -> ProgressCallback | None:
    """Turn an existing ``progress_cb`` hook into a cancellation point.

    Several pipelines already invoke a progress callback once per chunk or cycle
    but have no cancel parameter. Wrapping the callback reuses that existing hook
    instead of threading a new argument through every signature.

    Returns ``None`` when there is nothing to do, so callers can pass the result
    straight through to a ``progress_cb=`` parameter.
    """
    if should_cancel is None and forward is None:
        return None

    def _callback(fraction: float) -> None:
        raise_if_cancelled(should_cancel)
        if forward is not None:
            forward(fraction)

    return _callback
