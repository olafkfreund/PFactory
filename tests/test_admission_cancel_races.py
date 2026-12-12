"""Cancellation races in the durable admission path (#1199)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any

import pytest

from plan.service import PlanService
from tests.test_ingest_approved import _ingest_async, job_store  # noqa: F401 - fixture

JobStoreFactory = Callable[..., tuple[Any, list[str]]]


def test_cancel_after_grant_before_worker_start_keeps_the_ticket(
    monkeypatch: pytest.MonkeyPatch,
    job_store: JobStoreFactory,  # noqa: F811
) -> None:
    """Cap 1: a caller cancelled after the grant, before its worker thread starts,
    leaves the ticket running until the review ends."""
    from server.jobstore import SlotDenied

    jobs, ids = job_store(1)
    service = PlanService(job_store=jobs)
    release = threading.Event()

    def review(_self: PlanService, *_a: Any, **_k: Any) -> tuple[None, bool]:
        assert release.wait(10)
        return None, True

    monkeypatch.setattr(PlanService, "ingest_approved", review)
    real_to_thread = asyncio.to_thread
    held: list[int] = []

    async def scenario() -> None:
        submitted, gate = asyncio.Event(), asyncio.Event()

        async def gated(func: Callable[..., Any], /, *a: Any, **k: Any) -> Any:
            # A worker thread that was requested but has not started yet.
            if getattr(func, "__name__", "") == "_review" and not held:
                held.append(1)
                submitted.set()
                await gate.wait()
            return await real_to_thread(func, *a, **k)

        monkeypatch.setattr(asyncio, "to_thread", gated)
        task = asyncio.ensure_future(_ingest_async(service))
        try:
            await asyncio.wait_for(submitted.wait(), 10)  # granted, thread not started
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            ticket = jobs.get(ids[0])
            assert ticket is not None and ticket["lifecycle_state"] == "running", ticket
            assert jobs.running_count() == 1
            await real_to_thread(jobs.upsert, "other", service_status="ingested")
            with pytest.raises(SlotDenied):
                await real_to_thread(jobs.try_start, "other")
        finally:
            gate.set()
            release.set()
            await asyncio.gather(*list(service._detached_runs), return_exceptions=True)

    asyncio.run(scenario())
    assert jobs.get(ids[0]) is None
    assert jobs.running_count() == 0
