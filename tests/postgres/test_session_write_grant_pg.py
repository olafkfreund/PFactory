"""A granted session write locks the job row until it commits (#1238)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

pytest.importorskip("asyncpg")

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from plan import service
from server.jobstore import JobStateStore, PlanSessionStore
from server.jobstore.models import JobState
from tests.postgres.test_plan_session_store import pg_schema  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.slow, pytest.mark.usefixtures("pg_schema")]

PLAN = "Add refunds.\n\n## Acceptance Criteria\n- refunds work\n"
LOCK_JOB = text("SELECT job_id FROM job_states WHERE job_id = :sid FOR UPDATE")
LOCK_SESSION = text("SELECT session_id FROM plan_sessions WHERE session_id = :sid FOR UPDATE")
REGRANT = text(
    "UPDATE job_states SET admission = "
    "jsonb_set(admission::jsonb, '{started_at}', '\"newer\"')::json WHERE job_id = :sid"
)
BLOCKED_BY = text("SELECT pid FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")


class Case:
    """One stored session whose job row this test's context was granted."""

    def __init__(self, svc: service.PlanService, sid: str, db: AsyncConnection) -> None:
        self.svc, self.sid, self.db = svc, sid, db

    def stored(self) -> tuple[str, int]:
        row = self.svc._session_store.get(self.sid)
        assert row is not None
        return row

    def write(self) -> asyncio.Task[None]:
        session = self.svc.get(self.sid)
        session.status = "written"
        return asyncio.create_task(asyncio.to_thread(self.svc._upsert_session, session))


async def _pid(conn: AsyncConnection) -> int:
    return int(await conn.scalar(text("SELECT pg_backend_pid()")) or 0)


async def _waiter(watch: AsyncConnection, blocker: int, task: asyncio.Task) -> int:
    """The backend waiting for *blocker*; fails if *task* ends without waiting."""
    async with asyncio.timeout(10):
        while not (pid := await watch.scalar(BLOCKED_BY, {"pid": blocker})):
            assert not task.done(), "it did not wait for the lock"
            await asyncio.sleep(0.02)
    return int(pid)


@asynccontextmanager
async def _case(url: str) -> AsyncIterator[tuple[Case, AsyncConnection, AsyncConnection]]:
    engine = create_async_engine(url)
    table = JobState.__table__
    async with engine.begin() as conn:
        await conn.run_sync(table.drop, checkfirst=True)
        await conn.run_sync(table.create)
    jobs, sessions = JobStateStore(database_url=url), PlanSessionStore(database_url=url)
    token = service._RUN_GRANT.set(None)
    try:
        svc = service.PlanService(persist=False, job_store=jobs, session_store=sessions)
        sid = (await asyncio.to_thread(svc.ingest_text, PLAN, title="Refunds")).session_id
        await asyncio.to_thread(jobs.mirror_unless_running, sid, service_status="queued")
        grant = await asyncio.to_thread(jobs.try_start, sid)
        service._RUN_GRANT.set((sid, grant["admission"]["started_at"]))
        async with engine.connect() as locker, engine.connect() as watch:
            await watch.execution_options(isolation_level="AUTOCOMMIT")
            yield Case(svc, sid, locker), locker, watch
    finally:
        service._RUN_GRANT.reset(token)
        await asyncio.to_thread(sessions.close)
        await asyncio.to_thread(jobs.close)
        async with engine.begin() as conn:
            await conn.run_sync(table.drop, checkfirst=True)
        await engine.dispose()


@pytest.mark.parametrize("regranted", [True, False])
async def test_write_waits_for_the_job_row_and_reads_it_again(test_postgres_url, regranted):
    async with _case(test_postgres_url) as (case, locker, watch):
        before = case.stored()
        await locker.execute(LOCK_JOB, {"sid": case.sid})
        write = case.write()
        await _waiter(watch, await _pid(locker), write)
        if regranted:
            await locker.execute(REGRANT, {"sid": case.sid})
        await locker.commit()

        if regranted:
            with pytest.raises(service.StaleSessionError):
                await write
            assert case.stored() == before
        else:
            await write
            assert case.stored()[1] == before[1] + 1


async def test_write_keeps_the_job_row_until_it_commits(test_postgres_url):
    async with _case(test_postgres_url) as (case, locker, watch):
        before = case.stored()
        await locker.execute(LOCK_SESSION, {"sid": case.sid})
        write = case.write()
        writer = await _waiter(watch, await _pid(locker), write)

        async def regrant() -> int:
            engine = create_async_engine(test_postgres_url)
            async with engine.begin() as conn:
                await conn.execute(REGRANT, {"sid": case.sid})
                version = case.stored()[1]
            await engine.dispose()
            return version

        newer = asyncio.create_task(regrant())
        await _waiter(watch, writer, newer)
        assert case.stored() == before
        await locker.commit()

        await write
        assert await newer == before[1] + 1  # the write landed before the new grant
