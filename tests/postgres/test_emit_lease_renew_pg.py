"""A renewal waiting for a PostgreSQL row lock must respect lease expiry."""

import asyncio
from contextlib import closing

import pytest

pytest.importorskip("asyncpg")

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from server.jobstore import PlanSessionStore
from tests.postgres.test_plan_session_store import pg_schema  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.slow]


@pytest.mark.usefixtures("pg_schema")
async def test_renewal_blocked_until_after_expiry(test_postgres_url):
    engine = create_async_engine(test_postgres_url)
    try:
        with closing(PlanSessionStore(database_url=test_postgres_url)) as store:
            assert (
                store.upsert("claim", payload="{}", seq=0, tenant_id=None, expected_version=0) == 1
            )
            async with engine.begin() as locker:
                assert store.acquire_emit_lease("claim", "A", 2)
                await locker.execute(
                    text(
                        "SELECT session_id FROM plan_sessions WHERE session_id = 'claim' FOR UPDATE"
                    )
                )
                renewal = asyncio.create_task(
                    asyncio.to_thread(store.renew_emit_lease, "claim", "A", 60)
                )
                # Confirm the renewal reached the row while its lease was still live.
                async with asyncio.timeout(5):
                    while not await locker.scalar(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                            "WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
                        )
                    ):
                        if renewal.done():
                            pytest.fail(
                                f"Renewal finished before waiting for the lock: {renewal.result()}"
                            )
                        await asyncio.sleep(0.02)
                assert await locker.scalar(
                    text(
                        "SELECT emit_lease_until >= clock_timestamp() FROM plan_sessions "
                        "WHERE session_id = 'claim'"
                    )
                )
                await asyncio.sleep(3)
            assert await renewal is False
            assert store.acquire_emit_lease("claim", "B", 60)
    finally:
        await engine.dispose()
