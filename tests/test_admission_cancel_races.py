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
    from server.jobstore import SlotDenied  # noqa: PLC0415 - path set by job_store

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


def _blocking_try_start(
    jobs: Any,
) -> tuple[threading.Event, threading.Event, threading.Event]:
    """Make ``jobs.try_start`` grant for real, then block until released."""
    real = jobs.try_start
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def blocking(job_id: str, *a: Any, **k: Any) -> Any:
        try:
            out = real(job_id, *a, **k)
            entered.set()
            assert release.wait(30)
            return out
        finally:
            finished.set()

    jobs.try_start = blocking
    return entered, release, finished


def _track_release(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """An event set once ``_release_cancelled_grant`` has been entered."""
    in_release = asyncio.Event()
    real_release = PlanService._release_cancelled_grant

    async def tracked(store: Any, session_id: str, grant: asyncio.Future[Any]) -> None:
        in_release.set()
        await real_release(store, session_id, grant)

    monkeypatch.setattr(PlanService, "_release_cancelled_grant", staticmethod(tracked))
    return in_release


def test_second_cancel_while_releasing_the_grant_frees_the_slot(
    monkeypatch: pytest.MonkeyPatch,
    job_store: JobStoreFactory,  # noqa: F811
) -> None:
    """A caller cancelled during the grant, and again during the release, still
    has its granted slot released when the grant returns."""
    jobs, _ids = job_store(1)
    entered, release, finished = _blocking_try_start(jobs)
    service = PlanService(job_store=jobs)
    jobs.upsert("job-1199", service_status="ingested")
    ran: list[int] = []

    async def scenario() -> None:
        in_release = _track_release(monkeypatch)
        task = asyncio.ensure_future(
            service._durable_admit("job-1199", operation=lambda: ran.append(1))
        )
        try:
            assert await asyncio.to_thread(entered.wait, 30)
            task.cancel()  # lands on the shielded grant wait
            await asyncio.wait_for(in_release.wait(), 30)
            task.cancel()  # lands while the release waits for the grant
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(finished.wait, 30)
        await asyncio.gather(*list(service._detached_runs), return_exceptions=True)

    asyncio.run(scenario())
    row = jobs.get("job-1199")
    assert not ran
    assert jobs.running_count() == 0, row
    assert row["service_status"] == "failed", row


def test_twice_cancelled_artifact_review_leaves_no_ticket(
    monkeypatch: pytest.MonkeyPatch,
    job_store: JobStoreFactory,  # noqa: F811
) -> None:
    """The ticket delete waits for a pending release, so the late ``failed``
    write cannot create the ticket row again."""
    jobs, ids = job_store(1)
    entered, release, finished = _blocking_try_start(jobs)
    service = PlanService(job_store=jobs)
    monkeypatch.setattr(PlanService, "ingest_approved", lambda *_a, **_k: pytest.fail("ran"))
    real_wait = asyncio.wait
    real_delete = jobs.delete

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        deleted, drop_waiting = asyncio.Event(), asyncio.Event()

        def delete(job_id: str, *a: Any, **k: Any) -> Any:
            out = real_delete(job_id, *a, **k)
            loop.call_soon_threadsafe(deleted.set)
            return out

        async def waiting(fs: Any, **k: Any) -> Any:
            drop_waiting.set()
            return await real_wait(fs, **k)

        jobs.delete = delete
        in_release = _track_release(monkeypatch)
        task = asyncio.ensure_future(_ingest_async(service))
        try:
            assert await asyncio.to_thread(entered.wait, 30)
            task.cancel()
            await asyncio.wait_for(in_release.wait(), 30)
            monkeypatch.setattr(asyncio, "wait", waiting)
            task.cancel()
            first = [asyncio.ensure_future(e.wait()) for e in (deleted, drop_waiting)]
            _done, pending = await asyncio.wait_for(
                real_wait(first, return_when=asyncio.FIRST_COMPLETED), 30
            )
            for fut in pending:
                fut.cancel()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(finished.wait, 30)
        await asyncio.gather(*list(service._detached_runs), return_exceptions=True)

    asyncio.run(scenario())
    assert jobs.get(ids[0]) is None
    assert jobs.running_count() == 0
