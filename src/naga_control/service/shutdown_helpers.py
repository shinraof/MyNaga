"""Shutdown helper preserving ordered cleanup and error propagation."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

from naga_control.service.contracts import ServiceHardwareWorker
from naga_control.service.session_lifecycle import SessionLifecycle


async def run_service_shutdown(
    poll_task: asyncio.Task[None] | None,
    lock: asyncio.Lock,
    sessions: SessionLifecycle,
    worker: ServiceHardwareWorker,
    cleanup_tasks: set[asyncio.Task[None]],
    mark_stopped: Callable[[], None],
) -> Exception | None:
    """Stop poll loop, active session, hardware worker, and cleanup tasks, keeping first error."""
    error: Exception | None = None
    if poll_task is not None:
        poll_task.cancel()
        try:
            with contextlib.suppress(asyncio.CancelledError):
                await poll_task
        except Exception as exc:
            error = exc
    async with lock:
        try:
            await sessions.stop()
        except Exception as exc:
            error = error or exc
        mark_stopped()
        try:
            await worker.stop()
        except Exception as exc:
            error = error or exc
    if cleanup_tasks:
        results = await asyncio.gather(*tuple(cleanup_tasks), return_exceptions=True)
        error = error or next((item for item in results if isinstance(item, Exception)), None)
    return error
