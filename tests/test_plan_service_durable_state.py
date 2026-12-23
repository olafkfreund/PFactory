"""RFC-0016 (#217): PlanService integration with the durable job-state store.

These tests exercise the wiring in ``plan.service`` itself (no SQLAlchemy):

  - in-memory fallback when DATABASE_URL is unset (and the not-multi-replica
    -safe warning is logged),
  - that the service mirrors every lifecycle transition into the durable store
    when one is configured,
  - that ``process_async`` grants a slot via the store's FOR-UPDATE
    ``try_start`` when a durable store is present.

A lightweight in-process fake store stands in for the real SQLAlchemy-backed
``JobStateStore`` so this module stays in the dependency-light backend suite.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import sys
import threading
import time

import pytest

from plan.service import EmitInProgressError, PlanService


class FakeStore:
    """In-process stand-in for ``server.jobstore.JobStateStore``.

    Mirrors the contract the service depends on: ``upsert`` records the latest
    native status + payload per job; ``try_start`` flips a row to running under
    a cap, raising ``SlotDenied`` when full (the service queues + retries);
    ``heartbeat`` renews a running row's lease (#300) and records the calls so
    the renewal path can be asserted.
    """

    class SlotDenied(RuntimeError):
        pass

    def __init__(self, max_concurrent: int = 4) -> None:
        self.rows: dict[str, dict] = {}
        self.max_concurrent = max_concurrent
        self._lock = threading.Lock()
        self.upsert_calls: list[tuple[str, str]] = []
        self.heartbeats: list[str] = []
        self.grants = 0

    def upsert(self, job_id, *, service_status, **kw):
        with self._lock:
            row = self.rows.setdefault(job_id, {})
            row["service_status"] = service_status
            row.update(kw)
            self.upsert_calls.append((job_id, service_status))
            return row

    def running_count(self) -> int:
        return sum(1 for r in self.rows.values() if r.get("service_status") == "processing")

    def try_start(self, job_id, *, capped=True):
        with self._lock:
            row = self.rows.setdefault(job_id, {})
            if row.get("service_status") == "processing":
                return {**row, "granted": False}
            running = sum(1 for r in self.rows.values() if r.get("service_status") == "processing")
            if capped and self.max_concurrent > 0 and running >= self.max_concurrent:
                raise FakeStore.SlotDenied("cap reached")
            row["service_status"] = "processing"
            self.grants += 1
            row["admission"] = {"started_at": f"grant-{self.grants}"}
            return {**row, "granted": True}

    def get(self, job_id):
        with self._lock:
            row = self.rows.get(job_id)
            if row is None:
                return None
            running = row.get("service_status") == "processing"
            return {**row, "lifecycle_state": "running" if running else "other"}

    def mirror_unless_running(
        self, job_id, *, service_status, only_over=None, holder=None, **kw
    ) -> bool:
        """Write (or create) the row unless another grant holds it (#1209, #1223)."""
        with self._lock:
            row = self.rows.setdefault(job_id, {})
            stamp = (row.get("admission") or {}).get("started_at")
            if holder != stamp if holder else row.get("service_status") == "processing":
                return False
            if only_over is not None and row.get("service_status") != only_over:
                return False
            row.update({k: v for k, v in kw.items() if v is not None})
            row["service_status"] = service_status
            self.upsert_calls.append((job_id, service_status))
            return True

    def release_grant(self, job_id, started_at, *, error) -> bool:
        """Fail the row only while the grant stamped ``started_at`` owns it (#1209)."""
        with self._lock:
            row = self.rows.get(job_id, {})
            owned = (
                bool(started_at) and (row.get("admission") or {}).get("started_at") == started_at
            )
            if row.get("service_status") != "processing" or not owned:
                return False
            row.update(service_status="failed", error=error)
            return True

    def heartbeat(self, job_id, *, ttl_seconds=None, holder=None) -> bool:
        """Renew a running row's lease; False when there is nothing running."""
        with self._lock:
            self.heartbeats.append(job_id)
            return self.rows.get(job_id, {}).get("service_status") == "processing"


@pytest.fixture(autouse=True)
def _patch_slotdenied(monkeypatch):
    """Stand in for the lazily-imported ``server.jobstore`` module.

    ``_durable_admit`` imports ``SlotDenied`` (so the queue-and-retry path
    catches the fake's exception type) and ``lease_heartbeat_interval`` (#300)
    lazily; both must resolve here. The interval is large so the renewal task
    never fires mid-test — the renewal path has its own test below.
    """
    import sys
    import types

    mod = types.ModuleType("server")
    sub = types.ModuleType("server.jobstore")
    sub.SlotDenied = FakeStore.SlotDenied
    sub.lease_heartbeat_interval = lambda: 3600.0
    mod.jobstore = sub
    monkeypatch.setitem(sys.modules, "server", mod)
    monkeypatch.setitem(sys.modules, "server.jobstore", sub)
    # A real plan store has no job rows to match the fake one's (#1238).
    monkeypatch.setattr("plan.service._resolve_session_store", lambda: None)
    yield


_SOFTWARE_PLAN = """# Refund API
Add a REST API endpoint to the payments microservice with auth and a Kubernetes
Helm deploy.
## Acceptance Criteria
- User can request a refund through the API
- Refunds are written to the audit log
- The endpoint requires a valid JWT
"""


def _ingest(svc: PlanService):
    return svc.ingest_text(_SOFTWARE_PLAN, title="Refund API")


# ── in-memory fallback ───────────────────────────────────────────────────────


def test_in_memory_fallback_when_database_url_unset(monkeypatch, caplog):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with caplog.at_level(logging.WARNING):
        svc = PlanService(persist=False)
    assert svc._job_store is None
    # the warning must name the multi-replica hazard
    assert any("multi-replica" in r.message.lower() for r in caplog.records)
    # the service still works fully in-memory
    session = _ingest(svc)
    assert svc.get(session.session_id).status == "ingested"


def test_explicit_store_overrides_auto_resolution(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    assert svc._job_store is store


# ── lifecycle is mirrored to the durable store ───────────────────────────────


def test_ingest_mirrors_initial_row(monkeypatch):
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    session = _ingest(svc)
    assert session.session_id in store.rows
    assert store.rows[session.session_id]["service_status"] == "ingested"


def test_process_mirrors_terminal_transition(monkeypatch):
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    session = _ingest(svc)
    svc.process(session.session_id, external_runner=lambda p, e: [])
    # the final mirrored status reflects the processed state
    assert store.rows[session.session_id]["service_status"] == "processed"


def test_reject_mirrors_failed_with_reason(monkeypatch):
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    session = _ingest(svc)
    svc.process(session.session_id, external_runner=lambda p, e: [])
    svc.reject(session.session_id, approver="me", feedback="no")
    row = store.rows[session.session_id]
    assert row["service_status"] == "rejected"
    assert row.get("error")  # a reason was carried


# ── process_async grants a slot via the durable store ────────────────────────


@pytest.mark.asyncio
async def test_process_async_uses_durable_admission(monkeypatch):
    store = FakeStore(max_concurrent=4)
    svc = PlanService(persist=False, job_store=store)
    session = _ingest(svc)
    # ingest mirrored ingested; clear the call log to isolate the admit path
    store.upsert_calls.clear()
    result = await svc.process_async(session.session_id, external_runner=lambda p, e: [])
    assert result.status == "processed"
    # try_start flipped the row to running ('processing') before process() ran;
    # the terminal mirror then moved it to 'processed'.
    assert store.rows[session.session_id]["service_status"] == "processed"


@pytest.mark.asyncio
async def test_process_async_queues_when_cap_full(monkeypatch):
    """A full cap makes process_async WAIT (queue), not error."""
    store = FakeStore(max_concurrent=1)
    svc = PlanService(persist=False, job_store=store)
    # occupy the only slot with a foreign job
    store.try_start("foreign-running")
    session = _ingest(svc)

    import asyncio

    task = asyncio.create_task(
        svc.process_async(session.session_id, external_runner=lambda p, e: [])
    )
    # give the admit loop a few backoff cycles; it must still be queued
    await asyncio.sleep(0.15)
    assert not task.done()

    # free the slot -> the queued job proceeds to completion
    store.rows["foreign-running"]["service_status"] = "emitted"
    result = await asyncio.wait_for(task, timeout=5.0)
    assert result.status == "processed"


# ── the lease is renewed while process() runs (#300) ─────────────────────────


@pytest.mark.asyncio
async def test_durable_admit_renews_the_lease_while_processing(monkeypatch):
    """A long plan must keep its lease alive, or the reclaimer kills it.

    The renewal runs on the event loop (which the off-loop worker keeps free),
    so a plan that takes many heartbeat intervals is never mistaken for a dead
    owner.
    """
    import sys

    sys.modules["server.jobstore"].lease_heartbeat_interval = lambda: 0.01
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    session = _ingest(svc)

    real_process = svc.process

    def slow_process(sid, **kw):
        time.sleep(0.2)  # ~20 heartbeat intervals
        return real_process(sid, **kw)

    monkeypatch.setattr(svc, "process", slow_process)
    await svc.process_async(session.session_id, external_runner=lambda p, e: [])

    assert store.heartbeats, "the lease was never renewed during a long plan"
    assert all(j == session.session_id for j in store.heartbeats)


@pytest.mark.asyncio
async def test_renew_lease_stops_when_the_row_is_no_longer_running():
    """No lease to renew -> the task retires instead of spinning forever."""
    store = FakeStore()
    store.upsert("gone", service_status="emitted")  # terminal: heartbeat -> False
    await asyncio.wait_for(PlanService._renew_lease(store, "gone", 0.01), timeout=2)
    assert store.heartbeats == ["gone"]


@pytest.mark.asyncio
async def test_renew_lease_survives_a_store_hiccup():
    """A transient DB error must not kill a healthy run (best-effort renewal)."""

    class Flaky(FakeStore):
        def heartbeat(self, job_id, *, ttl_seconds=None, holder=None):
            self.heartbeats.append(job_id)
            raise RuntimeError("connection reset")

    store = Flaky()
    task = asyncio.create_task(PlanService._renew_lease(store, "j", 0.01))
    await asyncio.sleep(0.05)
    assert not task.done(), "a renewal hiccup must not end the renewal loop"
    task.cancel()
    assert len(store.heartbeats) >= 1


# ── cancelled caller keeps the lease alive until the worker ends (#1168) ─────


async def _wait_until(predicate, *, step: float = 0.005) -> None:
    for _ in range(2000):  # 10s: a cold first run exceeds 2s on a loaded host
        if predicate():
            return
        await asyncio.sleep(step)
    raise AssertionError("timed out waiting for condition")


@pytest.mark.asyncio
async def test_cancelled_caller_keeps_renewing_until_the_worker_ends():
    """Cancelling the caller must not stop lease renewal while the thread runs (#1168)."""
    sys.modules["server.jobstore"].lease_heartbeat_interval = lambda: 0.01
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    release = threading.Event()

    def op():
        release.wait(timeout=5.0)
        return "done"

    try:
        task = asyncio.create_task(svc._durable_admit("j", operation=op))
        await _wait_until(lambda: len(store.heartbeats) >= 1)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not release.is_set()

        count_after_cancel = len(store.heartbeats)
        await asyncio.sleep(0.06)
        assert len(store.heartbeats) > count_after_cancel, (
            "lease renewal stopped while the worker thread was still running"
        )

        release.set()
        await _wait_until(lambda: not svc._detached_runs)
        # Allow any in-flight heartbeat thread call to land before taking the baseline.
        await asyncio.sleep(0.1)
        count_after_done = len(store.heartbeats)
        await asyncio.sleep(0.06)
        assert len(store.heartbeats) == count_after_done, (
            "lease renewal kept firing after the worker thread ended"
        )
    finally:
        release.set()


@pytest.mark.asyncio
async def test_cancelled_caller_operation_ends_its_own_row():
    """A cancelled caller's worker still ends its own row on completion (#1168, #1115)."""
    sys.modules["server.jobstore"].lease_heartbeat_interval = lambda: 0.01
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    release = threading.Event()

    def op():
        release.wait(timeout=5.0)
        store.rows.pop("j", None)  # an operation owns its row's end state (#1115)
        return "done"

    try:
        task = asyncio.create_task(svc._durable_admit("j", operation=op))
        await _wait_until(lambda: len(store.heartbeats) >= 1)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not release.is_set()

        release.set()
        await _wait_until(lambda: not svc._detached_runs)
        assert "j" not in store.rows  # nothing written after the operation ended it
    finally:
        release.set()


@pytest.mark.asyncio
async def test_cancelled_caller_still_records_failure(caplog):
    """A cancelled caller's failing worker leaves no row and no unretrieved logs (#1168, #1115)."""
    sys.modules["server.jobstore"].lease_heartbeat_interval = lambda: 0.01
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    release = threading.Event()

    def op():
        release.wait(timeout=5.0)
        store.rows.pop("j", None)  # an operation owns its row's end state (#1115)
        raise RuntimeError("boom")

    with caplog.at_level(logging.WARNING, logger="asyncio"):
        try:
            task = asyncio.create_task(svc._durable_admit("j", operation=op))
            await _wait_until(lambda: len(store.heartbeats) >= 1)

            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not release.is_set()

            release.set()
            await _wait_until(lambda: not svc._detached_runs)
            assert "j" not in store.rows  # no failed row recreated after the delete
            await asyncio.sleep(0)
            gc.collect()
            assert not any(
                "exception was never retrieved" in record.getMessage().lower()
                for record in caplog.records
            )
        finally:
            release.set()


@pytest.mark.asyncio
async def test_cancelled_caller_process_failure_still_records_failed(monkeypatch):
    """Without an operation, a cancelled caller's failing process() still marks failed (#1168)."""
    sys.modules["server.jobstore"].lease_heartbeat_interval = lambda: 0.01
    store = FakeStore()
    svc = PlanService(persist=False, job_store=store)
    release = threading.Event()

    def process(session_id, **_kw):
        release.wait(timeout=5.0)
        raise RuntimeError("boom")

    monkeypatch.setattr(svc, "process", process)
    try:
        task = asyncio.create_task(svc._durable_admit("j"))
        await _wait_until(lambda: len(store.heartbeats) >= 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        await _wait_until(lambda: not svc._detached_runs)
        assert store.rows["j"]["service_status"] == "failed"
    finally:
        release.set()


class BlockingGrantStore(FakeStore):
    def __init__(self, outcome="grant"):
        super().__init__()
        self.outcome = outcome
        self.entered = threading.Event()
        self.release = threading.Event()

    def try_start(self, job_id):
        self.entered.set()
        assert self.release.wait(timeout=5.0)
        if self.outcome == "denied":
            raise self.SlotDenied("cap reached")
        if self.outcome == "error":
            raise RuntimeError("grant failed")
        return super().try_start(job_id)


async def _cancel_during_grant(store):
    svc = PlanService(persist=False, job_store=store)
    ran = threading.Event()
    try:
        task = asyncio.create_task(svc._durable_admit("j", operation=ran.set))
        await _wait_until(store.entered.is_set)
        task.cancel()
        store.release.set()
        (result,) = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
        assert isinstance(result, asyncio.CancelledError)
        assert not ran.is_set()
    finally:
        store.release.set()


@pytest.mark.asyncio
async def test_cancelled_during_grant_releases_the_slot():
    store = BlockingGrantStore()
    await _cancel_during_grant(store)
    await _wait_until(lambda: "j" in store.rows)
    assert store.rows["j"]["service_status"] == "failed"
    assert "#1188" in store.rows["j"]["error"]


@pytest.mark.asyncio
async def test_cancelled_during_denied_grant_writes_nothing():
    store = BlockingGrantStore("denied")
    await _cancel_during_grant(store)
    assert not store.upsert_calls


@pytest.mark.asyncio
async def test_cancelled_second_caller_leaves_the_running_job():
    store = BlockingGrantStore()
    store.rows["j"] = {"service_status": "processing"}
    await _cancel_during_grant(store)
    assert store.rows["j"]["service_status"] == "processing"
    assert not store.upsert_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["grant", "release"])
async def test_cancelled_grant_errors_still_raise_cancelled(failure, monkeypatch, caplog):
    store = BlockingGrantStore("error" if failure == "grant" else "grant")
    if failure == "release":

        def fail_release(*_args, **_kwargs):
            raise RuntimeError("release failed")

        monkeypatch.setattr(store, "release_grant", fail_release)
    with caplog.at_level(logging.WARNING, logger="plan.service"):
        await _cancel_during_grant(store)
    assert any(r.name == "plan.service" and r.levelno == logging.WARNING for r in caplog.records)


# ── one run per job; a cancelled grant frees only its own slot (#1209) ───────


class AnswerInFlightStore(FakeStore):
    """The first grant is committed, but its answer has not reached the caller yet."""

    def __init__(self) -> None:
        super().__init__()
        self.committed = threading.Event()
        self.release = threading.Event()

    def try_start(self, job_id):
        result = super().try_start(job_id)
        if result["granted"] and self.grants == 1:
            self.committed.set()
            assert self.release.wait(timeout=5.0)
        return result


@pytest.mark.asyncio
async def test_second_caller_of_a_running_job_is_refused():
    """A caller told the job already runs starts no second run (#1209)."""
    store = AnswerInFlightStore()
    svc = PlanService(persist=False, job_store=store)
    ran = threading.Event()
    try:
        first = asyncio.create_task(svc._durable_admit("j", operation=lambda: None))
        await _wait_until(store.committed.is_set)
        first.cancel()  # cancelled while its granted answer is in flight
        with pytest.raises(EmitInProgressError, match="already being processed"):
            await asyncio.wait_for(svc._durable_admit("j", operation=ran.set), 5)
        assert not ran.is_set()
        assert store.rows["j"]["service_status"] == "processing"  # the first grant still holds
        store.release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        await _wait_until(lambda: store.rows["j"]["service_status"] == "failed")
        assert "#1188" in store.rows["j"]["error"]
    finally:
        store.release.set()


@pytest.mark.asyncio
async def test_cancelled_grant_leaves_a_later_grant_of_the_row_alone():
    """The release fails the row only while its own grant still owns it (#1209)."""
    store = AnswerInFlightStore()
    svc = PlanService(persist=False, job_store=store)
    try:
        first = asyncio.create_task(svc._durable_admit("j", operation=lambda: None))
        await _wait_until(store.committed.is_set)
        first.cancel()
        # The row was reclaimed and granted again before the first release ran.
        store.rows["j"]["admission"] = {"started_at": "a-later-grant"}
        store.release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        await _wait_until(lambda: not svc._detached_runs)
        assert store.rows["j"]["service_status"] == "processing"
        assert "error" not in store.rows["j"]
    finally:
        store.release.set()


@pytest.mark.asyncio
async def test_edit_during_a_run_is_refused_and_not_saved():
    """An edit must not mirror ``ingested`` over a running row (#1209)."""
    store = FakeStore(max_concurrent=4)
    svc = PlanService(persist=False, job_store=store)
    session = _ingest(svc)
    sid = session.session_id
    entered, finish = threading.Event(), threading.Event()

    def runner(_plan, _epic):
        entered.set()
        assert finish.wait(timeout=5.0)
        return []

    try:
        run = asyncio.create_task(svc.process_async(sid, external_runner=runner))
        await _wait_until(entered.is_set)
        with pytest.raises(EmitInProgressError, match="being processed"):
            svc.update_plan(sid, title="Edited during the run")
        assert store.rows[sid]["service_status"] == "processing"  # the slot is still held
        with pytest.raises(EmitInProgressError):  # so a second process is refused too
            await asyncio.wait_for(svc.process_async(sid, external_runner=runner), 5)
    finally:
        finish.set()
    assert (await run).status == "processed"
    assert svc.get(sid).plan.title == "Refund API"
    svc.update_plan(sid, title="Edited after the run")  # allowed once the run ended
    assert svc.get(sid).plan.title == "Edited after the run"
