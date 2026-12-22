"""Check OIDC email binding and the callback's refusal response."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from server.database import Base, User
from server.database.engine import get_db
from server.database.models import OidcRefreshSession
from server.oidc.provisioning import OIDCBindRefused, jit_provision_user
from server.routes import auth_routes, oidc_routes
from server.routes.oidc_routes import OIDC_BIND_REFUSED_DETAIL

EMAIL = "local@example.com"
SUB = "incoming-subject"
OTHER_SUB = "existing-subject"
LOCAL_HASH = "local-password-hash"


@asynccontextmanager
async def _session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            yield db
    finally:
        await engine.dispose()


async def _seed_user(
    db: AsyncSession, sub: str | None = None, password_hash: str = LOCAL_HASH
) -> str:
    user = User(email=EMAIL, name="Local", oidc_sub=sub, password_hash=password_hash)
    db.add(user)
    await db.commit()
    return user.id


async def _assert_only_user(
    db: AsyncSession, user_id: str, sub: str | None, password_hash: str
) -> None:
    rows = await db.execute(select(User.id, User.email, User.oidc_sub, User.password_hash))
    assert rows.tuples().all() == [(user_id, EMAIL, sub, password_hash)]


def test_verified_email_binds_local_account_and_clears_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="server")

    async def run() -> None:
        async with _session() as db:
            user_id = await _seed_user(db)
            user = await jit_provision_user(
                db, {"sub": SUB, "email": EMAIL, "email_verified": True}
            )
            assert user.id == user_id
            await _assert_only_user(db, user_id, SUB, "")

    asyncio.run(run())
    # The fresh database makes this bind create the default org and the membership row too.
    assert caplog.records
    assert all(EMAIL not in record.getMessage() for record in caplog.records)


def test_bind_is_not_committed_before_the_callback_commits() -> None:
    async def run() -> None:
        async with _session() as db:
            user_id = await _seed_user(db)
            await jit_provision_user(db, {"sub": SUB, "email": EMAIL, "email_verified": True})
            await db.rollback()  # what a failed refresh-session insert leads to
            await _assert_only_user(db, user_id, None, LOCAL_HASH)

    asyncio.run(run())


@pytest.mark.parametrize(
    "claims",
    [{}, *({"email_verified": value} for value in (False, None, "true", "True", 1))],
    ids=["missing", "false", "null", "string-true", "string-True", "integer-one"],
)
def test_unverified_email_refuses_bind(claims: dict[str, object]) -> None:
    async def run() -> None:
        async with _session() as db:
            user_id = await _seed_user(db)
            with pytest.raises(OIDCBindRefused, match=r"^email not verified$"):
                await jit_provision_user(db, {"sub": SUB, "email": EMAIL, **claims})
            await _assert_only_user(db, user_id, None, LOCAL_HASH)

    asyncio.run(run())


def test_verified_email_cannot_rebind_existing_subject() -> None:
    async def run() -> None:
        async with _session() as db:
            user_id = await _seed_user(db, OTHER_SUB)
            with pytest.raises(OIDCBindRefused, match=r"^account already linked$"):
                await jit_provision_user(db, {"sub": SUB, "email": EMAIL, "email_verified": True})
            await _assert_only_user(db, user_id, OTHER_SUB, LOCAL_HASH)

    asyncio.run(run())


def test_subject_match_ignores_email_claim_changes() -> None:
    async def run() -> None:
        async with _session() as db:
            user_id = await _seed_user(db, SUB)
            user = await jit_provision_user(db, {"sub": SUB, "email": "changed@example.com"})
            assert user.id == user_id
            await _assert_only_user(db, user_id, SUB, LOCAL_HASH)

    asyncio.run(run())


def test_new_account_does_not_require_verified_email() -> None:
    async def run() -> None:
        async with _session() as db:
            user = await jit_provision_user(db, {"sub": SUB, "email": EMAIL})
            await _assert_only_user(db, user.id, SUB, "")

    asyncio.run(run())


def test_callback_refusals_return_identical_responses(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(oidc_routes, "is_oidc_enabled", lambda: True)
    monkeypatch.setattr(oidc_routes, "get_oauth_client", lambda: SimpleNamespace(oidc=object()))
    authorize = AsyncMock()
    monkeypatch.setattr(oidc_routes, "authorize_access_token", authorize)
    cache_put = Mock()
    monkeypatch.setattr(oidc_routes, "cache_put", cache_put)
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.DEBUG, logger="server")

    async def call_callback(existing_sub: str | None, verified: bool, reason: str) -> bytes:
        async with _session() as db:
            user_id = await _seed_user(db, existing_sub)
            authorize.return_value = {
                "userinfo": {"sub": SUB, "email": EMAIL, "email_verified": verified}
            }

            async def override_db() -> AsyncIterator[AsyncSession]:
                yield db

            app = FastAPI()
            app.include_router(oidc_routes.router)
            app.dependency_overrides[get_db] = override_db
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                response = await client.get("/api/auth/oidc/callback?code=test&state=test")

            assert response.status_code == 403
            assert response.json() == {"detail": OIDC_BIND_REFUSED_DETAIL}
            assert "set-cookie" not in response.headers
            assert any(
                record.name == oidc_routes.__name__
                and record.levelno == logging.WARNING
                and reason in record.getMessage()
                and SUB in record.getMessage()
                for record in caplog.records
            )
            await _assert_only_user(db, user_id, existing_sub, LOCAL_HASH)
            assert (await db.scalars(select(OidcRefreshSession))).all() == []
            body: bytes = response.content
            return body

    async def run() -> None:
        unverified = await call_callback(None, False, "email not verified")
        linked = await call_callback(OTHER_SUB, True, "account already linked")
        assert unverified == linked

    asyncio.run(run())
    assert all(EMAIL not in record.getMessage() for record in caplog.records)
    cache_put.assert_not_called()


def test_local_login_against_bound_account_is_401(monkeypatch: pytest.MonkeyPatch) -> None:
    # passlib 1.7.4 can't load bcrypt 5 (hash and verify both raise), so use a built-in scheme.
    monkeypatch.setattr(auth_routes, "pwd_context", CryptContext(schemes=["sha256_crypt"]))

    async def run() -> None:
        async with _session() as db:
            await _seed_user(db, password_hash=auth_routes.pwd_context.hash("pw"))
            body = auth_routes.LoginRequest(email=EMAIL, password="pw")  # noqa: S106
            assert (await auth_routes.login(body, db=db)).access_token
            await jit_provision_user(db, {"sub": SUB, "email": EMAIL, "email_verified": True})
            with pytest.raises(HTTPException) as excinfo:
                await auth_routes.login(body, db=db)
            assert excinfo.value.status_code == 401
            assert excinfo.value.detail == "Invalid email or password"

    asyncio.run(run())


def test_local_refresh_token_stops_at_bind() -> None:
    async def run() -> None:
        async with _session() as db:
            user = await db.get(User, await _seed_user(db))
            assert user is not None
            body = auth_routes.RefreshRequest(refresh_token=auth_routes._create_refresh_token(user))
            assert (await auth_routes.refresh(body, db=db)).access_token
            await jit_provision_user(db, {"sub": SUB, "email": EMAIL, "email_verified": True})
            with pytest.raises(HTTPException) as excinfo:
                await auth_routes.refresh(body, db=db)
            assert excinfo.value.status_code == 401
            # A token the SSO login issued (it carries a jti) is refused here too (#1196).
            sso = auth_routes.RefreshRequest(
                refresh_token=oidc_routes._create_refresh_token(user, jti="any")
            )
            with pytest.raises(HTTPException) as excinfo:
                await auth_routes.refresh(sso, db=db)
            assert excinfo.value.status_code == 401

    asyncio.run(run())


def test_local_refresh_refuses_a_linked_account(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="server")
    user_id = ""

    async def run() -> None:
        nonlocal user_id
        async with _session() as db:
            user_id = await _seed_user(db, sub=SUB, password_hash="")
            user = await db.get(User, user_id)
            assert user is not None
            db.add(
                OidcRefreshSession(
                    user_id=user.id,
                    jti="live",
                    oidc_sub=SUB,
                    expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
                )
            )
            await db.commit()
            live = oidc_routes._create_refresh_token(user, jti="live")
            tokens = {
                # No OidcRefreshSession row: the SSO session was revoked.
                "revoked": oidc_routes._create_refresh_token(user, jti="revoked"),
                "local": auth_routes._create_refresh_token(user),
                "live": live,
            }
            for name, token in tokens.items():
                with pytest.raises(HTTPException) as excinfo:
                    await auth_routes.refresh(
                        auth_routes.RefreshRequest(refresh_token=token), db=db
                    )
                assert excinfo.value.status_code == 401, name
                assert "/api/auth/oidc/refresh" in excinfo.value.detail, name

            # The inactive check comes first, so an inactive linked account keeps its answer.
            user.is_active = False
            await db.commit()
            with pytest.raises(HTTPException) as excinfo:
                await auth_routes.refresh(auth_routes.RefreshRequest(refresh_token=live), db=db)
            assert excinfo.value.status_code == 401
            assert excinfo.value.detail == "User not found or inactive"

    asyncio.run(run())
    refused = [r.getMessage() for r in caplog.records if "#1196" in r.getMessage()]
    assert len(refused) == 3
    assert all(user_id in message for message in refused)
    assert all(EMAIL not in record.getMessage() for record in caplog.records)
