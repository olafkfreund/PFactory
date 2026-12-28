"""Two servers that start at once both come up (#1325)."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from server import config
from server.database import engine as engine_mod
from server.database.models import Base, Organization, OrgMember, User

_CREATED = "Created default user for auth-disabled mode"


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncEngine:
    """The empty database that ``init_db`` uses, with login switched off."""
    db = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'race.db'}")
    settings = SimpleNamespace(MIGRATIONS_AUTO_APPLY=True, DISABLE_AUTH=True)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(engine_mod, "engine", db)
    monkeypatch.setattr(engine_mod, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(engine_mod, "_alembic_upgrade_head_sync", lambda: None)
    monkeypatch.setattr(engine_mod, "async_session_factory", async_sessionmaker(db))
    return db


async def _create_tables(db: AsyncEngine) -> None:
    async with db.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def _counts() -> list[int]:
    async with engine_mod.async_session_factory() as session:
        return [
            (await session.execute(select(func.count()).select_from(model))).scalar_one()
            for model in (User, Organization, OrgMember)
        ]


def test_the_second_server_takes_the_rows_of_the_first(
    db: AsyncEngine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    plain = engine_mod.async_session_factory

    class _Raced(AsyncSession):
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            """The first look finds no user; then the other server is done."""
            result = await super().execute(*args, **kwargs)
            if engine_mod.async_session_factory is not plain:
                monkeypatch.setattr(engine_mod, "async_session_factory", plain)
                await engine_mod._seed_default_user()
            return result

    async def _boot() -> list[int]:
        await _create_tables(db)
        raced = async_sessionmaker(db, class_=_Raced)
        monkeypatch.setattr(engine_mod, "async_session_factory", raced)
        await engine_mod.init_db()
        counts = await _counts()
        await db.dispose()
        return counts

    with caplog.at_level("INFO"):
        assert asyncio.run(_boot()) == [1, 1, 1]
    assert engine_mod.async_session_factory is plain
    assert caplog.messages.count(_CREATED) == 1  # only by the server that did


def test_a_second_start_adds_nothing(db: AsyncEngine) -> None:
    async def _boot() -> list[int]:
        await _create_tables(db)
        await engine_mod.init_db()
        await engine_mod.init_db()
        counts = await _counts()
        await db.dispose()
        return counts

    assert asyncio.run(_boot()) == [1, 1, 1]


def test_a_clash_that_stays_still_stops_the_start(db: AsyncEngine) -> None:
    async def _boot() -> None:
        await _create_tables(db)
        async with engine_mod.async_session_factory() as session:
            session.add(User(id="u1", email="default@localhost", password_hash=""))
            await session.commit()
        try:
            await engine_mod.init_db()
        finally:
            await db.dispose()

    with pytest.raises(IntegrityError):
        asyncio.run(_boot())
