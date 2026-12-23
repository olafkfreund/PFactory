"""RFC-0016 (#217): FOR-UPDATE admission against a REAL Postgres.

The cap-holds invariant is unit-tested against SQLite in
``tests/test_jobstore_state.py``, but the multi-replica race the convention
targets — two control-plane replicas racing for the last concurrency slot —
is only meaningful on Postgres, where ``SELECT ... FOR UPDATE`` provides
genuine row-level serialisation. This module drives many concurrent
``try_start`` grants through real connections and asserts the cap is never
exceeded.

Marked ``@pytest.mark.postgres`` + ``@pytest.mark.slow``; the
``postgres-acceptance`` CI job opts in with ``-m postgres`` and provides the
``TEST_POSTGRES_URL`` service container. Skips cleanly otherwise.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

_WEB = Path(__file__).parent.parent.parent / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.insert(0, str(_WEB))

pytestmark = [pytest.mark.postgres, pytest.mark.slow]

pytest.importorskip("asyncpg")

from server.jobstore import JobStateStore, SlotDenied  # noqa: E402
from server.jobstore.models import JobState  # noqa: E402


@pytest.fixture
def pg_schema(test_postgres_url):
    """Create the job_states table on the test Postgres; drop it after.

    Uses a unique-per-run table is overkill — the migration owns the real
    table name; here we create/drop just this model's table around the test so
    repeated runs start clean.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    async def _setup() -> None:
        eng = create_async_engine(test_postgres_url)
        async with eng.begin() as conn:
            await conn.run_sync(JobState.metadata.drop_all)
            await conn.run_sync(JobState.metadata.create_all)
        await eng.dispose()

    async def _teardown() -> None:
        eng = create_async_engine(test_postgres_url)
        async with eng.begin() as conn:
            await conn.run_sync(JobState.metadata.drop_all)
        await eng.dispose()

    asyncio.run(_setup())
    yield
    asyncio.run(_teardown())


def test_for_update_holds_cap_under_real_concurrency(test_postgres_url, pg_schema):
    cap = 3
    store = JobStateStore(database_url=test_postgres_url, max_concurrent=cap)
    assert store.supports_row_locking is True  # real FOR UPDATE on PG

    n = 16
    for i in range(n):
        store.upsert(f"j{i}", service_status="ingested")

    granted: list[str] = []
    denied: list[str] = []
    lock = threading.Lock()

    def worker(jid: str) -> None:
        try:
            store.try_start(jid)
            with lock:
                granted.append(jid)
        except SlotDenied:
            with lock:
                denied.append(jid)

    threads = [threading.Thread(target=worker, args=(f"j{i}",)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # The cap is NEVER exceeded — the core multi-replica guarantee.
    assert store.running_count() == cap
    assert len(granted) == cap
    assert len(denied) == n - cap


def test_double_start_same_job_is_safe(test_postgres_url, pg_schema):
    """Two concurrent grants of the SAME job_id consume exactly one slot."""
    store = JobStateStore(database_url=test_postgres_url, max_concurrent=5)
    store.upsert("dup", service_status="ingested")

    results: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            store.try_start("dup")
            with lock:
                results.append("ok")
        except SlotDenied:
            with lock:
                results.append("denied")

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Idempotent: the job is running exactly once regardless of the races.
    assert store.running_count() == 1


@pytest.mark.usefixtures("pg_schema")
def test_release_grant_is_conditional_on_postgres(test_postgres_url):
    """#1209: the release UPDATE matches ``admission.started_at`` in a real JSON column."""
    store = JobStateStore(database_url=test_postgres_url, max_concurrent=1)
    store.upsert("j", service_status="ingested")
    first = store.try_start("j")["admission"]["started_at"]
    assert store.release_grant("j", "not-this-grant", error="stale") is False
    assert store.release_grant("j", first, error="caller cancelled") is True
    assert store.get("j")["lifecycle_state"] == "failed"
    assert store.running_count() == 0

    second = store.try_start("j")["admission"]["started_at"]
    assert store.release_grant("j", first, error="stale") is False
    row = store.get("j")
    assert row["lifecycle_state"] == "running"
    assert row["admission"]["started_at"] == second
    store.close()


@pytest.mark.usefixtures("pg_schema")
def test_mirror_unless_running_on_postgres(test_postgres_url):
    """#1209: the edit's write is refused only while a run holds the row."""
    store = JobStateStore(database_url=test_postgres_url, max_concurrent=1)
    assert store.mirror_unless_running("j", service_status="ingested") is True  # created
    assert store.mirror_unless_running("j", service_status="processed") is True
    store.try_start("j")
    assert store.mirror_unless_running("j", service_status="ingested") is False
    assert store.get("j")["lifecycle_state"] == "running"
    store.close()


def _compete(monkeypatch, competitor, *, before_read: bool) -> None:
    """Run ``competitor`` around the edit's first row read, after its UPDATE."""
    real = AsyncSession.get

    async def get(self, *args, **kwargs):
        monkeypatch.setattr(AsyncSession, "get", real)
        if before_read:
            competitor()
        row = await real(self, *args, **kwargs)
        if not before_read:
            competitor()
        return row

    monkeypatch.setattr(AsyncSession, "get", get)


@pytest.mark.usefixtures("pg_schema")
def test_edit_write_after_a_competing_queued_insert_succeeds(test_postgres_url, monkeypatch):
    store = JobStateStore(database_url=test_postgres_url)
    other = JobStateStore(database_url=test_postgres_url)
    _compete(monkeypatch, lambda: other.upsert("j", service_status="processed"), before_read=True)
    assert store.mirror_unless_running("j", service_status="ingested") is True
    assert store.get("j")["service_status"] == "ingested"
    store.close()
    other.close()


@pytest.mark.usefixtures("pg_schema")
def test_create_loses_to_a_competing_insert_and_grant(test_postgres_url, monkeypatch):
    store = JobStateStore(database_url=test_postgres_url)
    other = JobStateStore(database_url=test_postgres_url)

    def insert_and_grant() -> None:
        other.upsert("j", service_status="ingested")
        other.try_start("j")

    _compete(monkeypatch, insert_and_grant, before_read=False)
    assert store.mirror_unless_running("j", service_status="ingested") is False
    assert store.get("j")["lifecycle_state"] == "running"
    store.close()
    other.close()
