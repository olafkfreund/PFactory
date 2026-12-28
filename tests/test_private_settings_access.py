"""Deployment settings, secrets and host actions need a deployment administrator.

Real app, real auth middleware, temporary SQLite. Route handlers are replaced by
a stub, so no test here installs, pulls, downloads or calls anything.
"""

# ruff: noqa: E402, I001, S105, PTH101, PTH102, PTH104, PTH106, PTH107, PTH208, PTH211
# (sys.path first; fake tokens; the os calls are what the link tests are about)
from __future__ import annotations

import asyncio
import base64
import contextlib
import inspect
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

_BACKEND = str(Path(__file__).resolve().parents[1] / "apps" / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from server import fs_guard
from server.config import get_settings
from server.crypto.kms import reset_backend_cache
from server.database import engine as db_engine
from server.database.engine import get_db
from server.database.models import (
    ApiKey,
    Base,
    DocsTargetConnection,
    LLMEndpoint,
    Organization,
    OrgMember,
    User,
)
from server.main import create_app
from server.mcp_remote import auth as mcp_remote_auth
from server.mcp_remote.auth import AuthenticatedKey
from server.pty import access as pty_access
from server.pty import manager as pty_manager
from server.pty import session as pty_session
from server.routes import api_keys as api_keys_routes
from server.routes import cli_accounts as cli_routes
from server.routes import docs_targets as docs_routes
from server.routes import insights as insights_routes
from server.routes import settings as settings_routes
from server.routes import terminal as terminal_routes
from server.routes.auth_routes import create_access_token
from server.rmux import bridge
from server.routes import llm_endpoints as llm_routes
from server.routes import project_authz
from server.routes import projects as projects_routes
from server.services import insights_providers
from server.services.project_workspace_service import clone_or_update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

SHARED = "fake-shared-token-1234"
S = "/api/settings"


def _r(method: str, *paths: str) -> list[tuple[str, str]]:
    return [(method, p) for p in paths]


ADMIN_ROUTES = [
    *_r("GET", f"{S}/token", f"{S}/api-profiles", f"{S}/claude-profiles"),
    *_r("GET", f"{S}/claude-profiles/best", f"{S}/ollama/models", f"{S}/openai-compat/models"),
    *_r("PUT", S, f"{S}/tab-state", f"{S}/api-profiles/{{profile_id}}"),
    *_r("PATCH", f"{S}/auto-switch", f"{S}/source-env", f"{S}/claude-profiles/{{profile_id}}"),
    *_r(
        "POST",
        f"{S}/reset",
        f"{S}/token/regenerate",
        f"{S}/api-key",
        f"{S}/retry-with-profile",
        f"{S}/usage-update",
        f"{S}/import-claude-credentials",
        f"{S}/claude-profiles",
        f"{S}/claude-profiles/active",
        f"{S}/claude-profiles/{{profile_id}}/initialize",
        f"{S}/claude-profiles/{{profile_id}}/start-oauth",
        f"{S}/claude-profiles/{{profile_id}}/complete-oauth",
        f"{S}/claude-profiles/{{profile_id}}/token",
        f"{S}/api-profiles",
        f"{S}/api-profiles/active",
        f"{S}/api-profiles/test",
        f"{S}/api-profiles/discover-models",
        f"{S}/openai-compat/test",
        f"{S}/ollama/test",
        f"{S}/ollama/pull",
        f"{S}/cli-accounts/{{cli}}/import",
        f"{S}/cli-accounts/{{cli}}/api-key",
        f"{S}/cli-accounts/{{cli}}/start-login",
        f"{S}/cli-accounts/{{cli}}/start-login-terminal",
        f"{S}/cli-accounts/{{cli}}/install",
        "/api/github/auth/start",
        "/api/github/cli/install",
        "/api/github/repos",
        "/api/ollama/install",
        "/api/ollama/pull",
        "/api/claude-code/install",
        "/api/updates/source/download",
        "/api/provider-runtimes/{name}/pin",
        "/api/provider-runtimes/{name}/update",
        "/api/cloud/assessments/run",
        "/api/llm-endpoints/test",
        "/api/llm-endpoints/{endpoint_id}/test",
        "/api/docs-targets/test",
        "/api/docs-targets/{target_id}/test",
        "/api/mcp/health",
        "/api/mcp/test-connection",
    ),
    *_r(
        "DELETE",
        f"{S}/claude-profiles/{{profile_id}}",
        f"{S}/api-profiles/{{profile_id}}",
        f"{S}/cli-accounts/{{cli}}",
        "/api/logs/",
        "/api/logs/{log_type}",
    ),
    *_r("GET", "/api/ollama/status", "/api/ollama/models", "/api/ollama/embedding-models"),
    *_r("GET", "/api/logs/", "/api/logs/{log_type}", "/api/logs/{log_type}/raw"),
    *_r("GET", "/api/logs/{log_type}/download", "/api/search", "/api/needs-you/count"),
    *_r("POST", "/api/github/persist-token", "/api/contract-events"),
    *_r("GET", "/api/github/auto-detect", "/api/github/auth/check", "/api/github/auth/status"),
    *_r("GET", "/api/github/user", "/api/github/repos", "/api/github/orgs"),
    *_r("POST", "/api/tasks/worktree/open-in-ide", "/api/tasks/worktree/open-in-terminal"),
    *_r("GET", "/api/contract-events/handbacks", "/api/contract-events/{correlation_key}"),
    *_r("GET", f"{S}/local-llm/detect", f"{S}/auth-status", "/api/mcp/detect"),
    *_r("GET", f"{S}/cli-accounts/detect", f"{S}/cli-accounts/{{cli}}/status"),
    *_r("POST", "/api/tasks/worktree/detect-tools"),
    # every terminal route: a terminal is a host shell
    *[(m, f"/api/terminals{r.path}") for r in terminal_routes.router.routes for m in r.methods],
]

# id -> (global role, oidc_sub, role in the OIDC default org)
USERS = {
    "plain": ("user", None, None),
    "local-admin": ("admin", None, None),
    "sso-owner": ("member", "sub-owner", "owner"),
    "sso-admin": ("member", "sub-admin", "admin"),
    "sso-member": ("member", "sub-member", "member"),
    # demoted at the identity provider: the global role is stale
    "sso-demoted": ("owner", "sub-demoted", "member"),
}
REFUSED = ["plain", "sso-member", "sso-demoted"]
ALLOWED = ["shared", "local-admin", "sso-owner", "sso-admin"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    for key, value in {
        "APP_OIDC_ENABLED": "true",
        "APP_OIDC_ISSUER_URL": "https://idp.invalid/realms/x",
        "APP_OIDC_CLIENT_ID": "x",
        "APP_OIDC_CLIENT_SECRET": "x",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("APP_OIDC_DEFAULT_ORG_SLUG", raising=False)
    cfg = get_settings()
    monkeypatch.setattr(cfg, "DISABLE_AUTH", False)
    monkeypatch.setattr(cfg, "API_TOKEN", SHARED)
    monkeypatch.setattr(cfg, "JWT_SECRET", "fake-jwt-secret-for-tests-only-0123456789")
    monkeypatch.setattr(cfg, "LEGACY_SHARED_TOKEN_FULL_ACCESS", True)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 't.db'}", poolclass=NullPool)
    session = async_sessionmaker(engine, expire_on_commit=False)
    tokens = {"shared": SHARED}

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session() as db:
            users = {}
            for uid, (role, sub, _) in USERS.items():
                users[uid] = User(
                    id=uid,
                    email=f"{uid}@example.test",
                    name=uid,
                    password_hash="x",  # noqa: S106
                    role=role,
                    oidc_sub=sub,
                )
                db.add(users[uid])
            await db.flush()
            db.add(Organization(id="def", name="D", slug="default", owner_id="sso-owner"))
            # every self-registered user owns an org; that must not count
            db.add(Organization(id="own", name="P", slug="personal", owner_id="plain"))
            await db.flush()
            for uid, (_, _, org_role) in USERS.items():
                if org_role:
                    db.add(OrgMember(org_id="def", user_id=uid, role=org_role))
                db.add(OrgMember(org_id="own", user_id=uid, role="owner"))
            await db.commit()
            for uid, user in users.items():
                tokens[uid] = create_access_token(user)

    asyncio.run(_seed())

    async def _db():
        async with session() as db:
            yield db

    app = create_app()
    app.dependency_overrides[get_db] = _db

    def auth(who: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {tokens[who]}"}

    return app, TestClient(app), auth, session


def _stub_handlers(app, wanted) -> None:
    found = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        keys = {(m, route.path) for m in route.methods} & set(wanted)
        if not keys:
            continue
        found |= keys
        if inspect.iscoroutinefunction(route.dependant.call):

            async def stub(**_kw):
                return JSONResponse({"ran": True})

        else:

            def stub(**_kw):
                return JSONResponse({"ran": True})

        route.dependant.call = stub
    assert found == set(wanted), sorted(set(wanted) - found)


def _call(client, method: str, path: str, headers):
    names = ("profile_id", "cli", "name", "endpoint_id", "target_id", "log_type")
    for name in (*names, "correlation_key", "terminal_id", "date"):
        path = path.replace(f"{{{name}}}", "x")
    return client.request(method, path, headers=headers, json={})


@pytest.mark.parametrize("who", REFUSED)
def test_non_admin_is_refused_on_every_route(env, who):
    app, client, auth, _ = env
    _stub_handlers(app, ADMIN_ROUTES)
    wrong = {
        (m, p): r.status_code
        for m, p in ADMIN_ROUTES
        if (r := _call(client, m, p, auth(who))).status_code != 403
    }
    assert not wrong


@pytest.mark.parametrize("who", ALLOWED)
def test_admin_is_allowed_on_every_route(env, who):
    app, client, auth, _ = env
    _stub_handlers(app, ADMIN_ROUTES)
    # 422 = past the check, then rejected for the empty body
    wrong = {
        (m, p): r.status_code
        for m, p in ADMIN_ROUTES
        if (r := _call(client, m, p, auth(who))).status_code not in (200, 422)
    }
    assert not wrong


def test_local_default_user_is_admin_when_auth_is_off(env, monkeypatch):
    app, client, _, _ = env
    monkeypatch.setattr(get_settings(), "DISABLE_AUTH", True)
    _stub_handlers(app, ADMIN_ROUTES)
    assert _call(client, "POST", "/api/claude-code/install", {}).status_code == 200


def test_owner_of_a_self_made_default_org_is_not_admin(env):
    app, client, auth, session = env

    async def _grab() -> None:
        async with session() as db:
            db.add(OrgMember(org_id="def", user_id="plain", role="owner"))
            await db.commit()

    asyncio.run(_grab())
    _stub_handlers(app, ADMIN_ROUTES)
    assert _call(client, "POST", f"{S}/reset", auth("plain")).status_code == 403


@pytest.mark.parametrize(("who", "expected"), [("plain", False), ("local-admin", True)])
def test_shell_session_needs_a_deployment_admin(env, monkeypatch, who, expected):
    """The websocket and session routes: owning the session and project is not enough."""
    _, _, _, session = env

    async def _in_project(*_a, **_kw) -> bool:
        return True

    monkeypatch.setattr(pty_access.engine, "async_session_factory", session)
    monkeypatch.setattr(pty_access, "project_ok", _in_project)
    shell = SimpleNamespace(owner_id=who, project_id="p")
    assert asyncio.run(pty_access.may_use({"id": who}, shell)) is expected


def _key(uid: str, *scopes: str, org: str = "def") -> dict:
    return {"id": uid, "api_key_id": "k", "org_id": org, "scopes": scopes}


@pytest.mark.parametrize(
    ("principal", "expected"),
    [
        (_key("local-admin", "api", "admin"), True),
        (_key("local-admin", "api"), False),
        (_key("local-admin", "api", "mcp:read"), False),
        (_key("sso-admin", "api", "admin"), True),
        (_key("sso-admin", "api", "admin", org="own"), False),
    ],
)
def test_api_key_needs_admin_scope_and_the_right_org(env, principal, expected):
    _, _, _, session = env

    async def _ask() -> bool:
        async with session() as db:
            return await project_authz.is_deployment_admin(principal, db)

    assert asyncio.run(_ask()) is expected


def test_deactivated_admin_is_refused(env):
    _, _, _, session = env

    async def _ask() -> bool:
        async with session() as db:
            (await db.get(User, "local-admin")).is_active = False
            return await project_authz.is_deployment_admin({"id": "local-admin"}, db)

    assert asyncio.run(_ask()) is False


@pytest.mark.parametrize("scopes", [("api", "task:write", "task:merge"), ("task:merge",)])
def test_task_merge_key_is_not_an_admin(env, scopes):
    _, _, _, session = env

    async def _ask() -> bool:
        async with session() as db:
            return await project_authz.is_deployment_admin(_key("local-admin", *scopes), db)

    assert asyncio.run(_ask()) is False


@pytest.mark.parametrize(("who", "role"), [("sso-demoted", "admin"), ("sso-admin", "off")])
def test_sso_user_is_judged_by_the_org_when_sso_is_off(env, monkeypatch, who, role):
    """A demoted SSO user keeps a stale global 'admin'; turning SSO off must not revive it."""
    _, _, _, session = env
    monkeypatch.setenv("APP_OIDC_ENABLED", "false")

    async def _ask() -> bool:
        async with session() as db:
            (await db.get(User, who)).role = "admin"
            return await project_authz.is_deployment_admin({"id": who}, db)

    assert asyncio.run(_ask()) is (role == "off")


def test_deactivated_sso_admin_is_refused(env):
    _, _, _, session = env

    async def _ask() -> bool:
        async with session() as db:
            (await db.get(User, "sso-admin")).is_active = False
            return await project_authz.is_deployment_admin({"id": "sso-admin"}, db)

    assert asyncio.run(_ask()) is False


def test_nobody_can_claim_the_sso_default_org_slug(env, monkeypatch):
    _, client, auth, _ = env
    monkeypatch.setenv("APP_OIDC_DEFAULT_ORG_SLUG", "company")

    made = client.post("/api/orgs", headers=auth("plain"), json={"name": "c", "slug": "company"})
    assert made.status_code == 201
    assert made.json()["slug"] != "company"
    renamed = client.put("/api/orgs/own", headers=auth("plain"), json={"slug": "company"})
    assert renamed.status_code == 409


def _stored(monkeypatch) -> list:
    stored = settings_routes.AppSettings(
        globalOpenAIApiKey="fake-openai-key",
        global_openai_api_key="fake-snake-key",
        githubToken="fake-camel-token",
        db_password="fake-password",  # noqa: S106
        WEBHOOK_SECRET="fake-secret",  # noqa: S106
        theme_note="plain",
    )
    saved: list = []
    monkeypatch.setattr(settings_routes, "load_app_settings", lambda: stored)
    monkeypatch.setattr(settings_routes, "save_app_settings", saved.append)
    return saved


UNDECLARED = ["global_openai_api_key", "githubToken", "db_password", "WEBHOOK_SECRET"]


def test_non_admin_gets_no_undeclared_setting(env, monkeypatch):
    _, client, auth, _ = env
    _stored(monkeypatch)

    body = client.get(S, headers=auth("plain")).json()

    assert not {*UNDECLARED, "theme_note"} & set(body)


def test_admin_sees_undeclared_secrets_masked_and_saving_keeps_them(env, monkeypatch):
    _, client, auth, _ = env
    saved = _stored(monkeypatch)

    body = client.get(S, headers=auth("shared")).json()
    assert {k: body[k] for k in UNDECLARED} == dict.fromkeys(UNDECLARED, "********")
    assert body["theme_note"] == "plain"

    reply = client.put(S, headers=auth("shared"), json=body)
    assert reply.status_code == 200
    assert reply.json()["githubToken"] == "********"
    assert saved[0].model_extra["global_openai_api_key"] == "fake-snake-key"
    assert saved[0].model_extra["githubToken"] == "fake-camel-token"


class _FakePty:
    """Stands in for the spawned shell; nothing is started."""

    def __init__(self):
        self.typed: list[str] = []
        self.pid = 0
        self.exitstatus = None

    def write(self, data):
        self.typed.append(data)

    def isalive(self):
        return False

    def terminate(self, force=False):
        pass

    def close(self, force=False):
        pass


@pytest.fixture
def shells(env, monkeypatch, tmp_path):
    """The real terminal handlers and PTY manager; only the process spawn is replaced."""
    _, _, _, session = env
    spawned: list[_FakePty] = []

    def _spawn(*_a, **_kw):
        spawned.append(_FakePty())
        return spawned[-1]

    manager = pty_manager.PTYManager()
    monkeypatch.setattr(pty_manager, "_pty_manager", manager)
    monkeypatch.setattr(pty_session, "PtyProcessUnicode", SimpleNamespace(spawn=_spawn))
    monkeypatch.setattr(pty_access.engine, "async_session_factory", session)
    monkeypatch.setattr(get_settings(), "PROJECTS_DATA_DIR", str(tmp_path))
    return (*env[1:3], manager, spawned)


@pytest.mark.parametrize("who", ALLOWED)
def test_admin_cleans_up_and_clears_sessions(shells, monkeypatch, tmp_path, who):
    client, auth, manager, _ = shells
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    manager.create_session(cwd=str(tmp_path))  # its fake process is already dead

    cleaned = client.post("/api/terminals/cleanup", headers=auth(who))
    assert (cleaned.status_code, cleaned.json()) == (200, {"cleaned": 1})
    assert client.delete("/api/terminals/sessions", headers=auth(who)).status_code == 200


@pytest.mark.parametrize("who", ALLOWED)
def test_admin_opens_a_terminal_outside_a_project(shells, who):
    client, auth, _, spawned = shells

    made = client.post("/api/terminals", headers=auth(who), json={})  # in $HOME

    assert made.status_code == 201, made.text
    tid = made.json()["id"]
    assert len(spawned) == 1
    assert client.get(f"/api/terminals/{tid}", headers=auth(who)).status_code == 200
    # another administrator's own shell reads as missing
    other = "local-admin" if who != "local-admin" else "sso-owner"
    assert client.get(f"/api/terminals/{tid}", headers=auth(other)).status_code == 404
    assert client.delete(f"/api/terminals/{tid}", headers=auth(who)).status_code == 204


@pytest.mark.parametrize("who", ALLOWED)
def test_admin_runs_the_cli_login_terminal(shells, monkeypatch, tmp_path, who):
    client, auth, _, spawned = shells
    monkeypatch.setattr(cli_routes, "_detect_cli_version", lambda _cli: "1.0.0")
    monkeypatch.setattr(cli_routes, "_poll_codex_token", lambda *_a: None)
    monkeypatch.setitem(cli_routes.CLI_CONFIG["codex"], "credentials_file", tmp_path / "auth.json")

    made = client.post(f"{S}/cli-accounts/codex/start-login-terminal", headers=auth(who))

    assert made.status_code == 200, made.text
    tid = made.json()["data"]["terminalId"]
    assert client.get(f"/api/terminals/{tid}", headers=auth(who)).status_code == 200
    deadline = time.monotonic() + 5
    while not spawned[0].typed and time.monotonic() < deadline:
        time.sleep(0.05)
    assert spawned[0].typed == ["codex auth login\n"]


def test_stored_secrets_are_masked(env, monkeypatch):
    _, client, auth, _ = env
    stored = settings_routes.AppSettings(globalOpenAIApiKey="fake-openai-key")
    monkeypatch.setattr(settings_routes, "load_app_settings", lambda: stored)

    body = client.get(S, headers=auth("plain")).json()
    assert body["globalOpenAIApiKey"] == "********"
    assert body["globalClaudeOAuthToken"] is None
    # the settings form saves what it read, so an administrator gets the value
    assert client.get(S, headers=auth("shared")).json()["globalOpenAIApiKey"] == "fake-openai-key"

    token = client.get(f"{S}/token", headers=auth("shared")).json()["token"]
    assert token == "****1234"


@pytest.mark.parametrize(
    ("who", "target", "expected"),
    [
        ("plain", "sso-member", 403),
        ("sso-member", "plain", 403),
        ("plain", "plain", 200),
        ("sso-admin", "plain", 200),
        ("shared", "plain", 200),
    ],
)
def test_gdpr_erasure_needs_self_or_admin(env, who, target, expected):
    _, client, auth, session = env
    r = client.post(f"/api/users/{target}/gdpr-erasure", headers=auth(who))
    assert r.status_code == expected, r.text

    async def _email() -> str:
        async with session() as db:
            return (await db.get(User, target)).email

    assert (asyncio.run(_email()) == f"{target}@example.test") == (expected == 403)


def test_gdpr_erasure_needs_an_active_account(env):
    _, client, auth, session = env

    async def _deactivate() -> None:
        async with session() as db:
            (await db.get(User, "plain")).is_active = False
            await db.commit()

    asyncio.run(_deactivate())
    r = client.post("/api/users/plain/gdpr-erasure", headers=auth("plain"))
    assert r.status_code in (401, 403), r.text


NEW_USER = {"email": "new@example.com", "name": "New", "password": "fake-password-123"}


def test_registration_needs_the_shared_token(env, monkeypatch):
    _, client, auth, _ = env
    url = "/api/auth/register"
    assert client.post(url, json=NEW_USER).status_code == 403
    assert client.post(url, json=NEW_USER, headers=auth("plain")).status_code == 403
    monkeypatch.setattr(get_settings(), "LEGACY_SHARED_TOKEN_FULL_ACCESS", False)
    assert client.post(url, json=NEW_USER, headers=auth("shared")).status_code == 403
    monkeypatch.setattr(get_settings(), "LEGACY_SHARED_TOKEN_FULL_ACCESS", True)
    assert client.post(url, json=NEW_USER, headers=auth("shared")).status_code == 201


SECRET_LINE = "fake-host-secret-9999"


@pytest.fixture
def host(env, tmp_path, monkeypatch):
    """A workspace, an empty project registry and a host folder holding a fake secret."""
    workspace = tmp_path / "ws"
    folder = workspace / "host"
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text(SECRET_LINE)
    monkeypatch.setenv("PROJECT_WORKSPACE_ROOT", str(workspace))
    monkeypatch.setattr(get_settings(), "PROJECTS_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    return (*env, folder)


def test_member_cannot_read_host_files_by_registering_their_folder(host):
    _, client, auth, _, folder = host
    body = {"path": str(folder), "name": "x"}

    added = client.post("/api/projects", headers=auth("plain"), json=body)
    read = client.get(
        "/api/files/read", headers=auth("plain"), params={"path": str(folder / "settings.json")}
    )

    assert added.status_code == 403, added.text
    assert SECRET_LINE not in read.text


@pytest.mark.parametrize("url", ["{folder}", "file://{folder}", "../host", "-u@h:x", "ssh://-oX/y"])
def test_git_url_that_reads_the_host_is_a_local_path(host, url):
    _, client, auth, _, folder = host

    got = client.post(
        "/api/projects", headers=auth("plain"), json={"gitUrl": url.format(folder=folder)}
    )

    assert got.status_code == 403, got.text


@pytest.mark.parametrize(
    "url", ["https://example.invalid/a/b.git", "ssh://git@example.invalid/a/b", "git@h.invalid:a/b"]
)
def test_remote_git_url_stays_open_to_members(url):
    async def _ask() -> None:
        await projects_routes.require_admin_for_local_source(
            {"id": "plain"}, projects_routes.ProjectCreate(gitUrl=url), None
        )

    asyncio.run(_ask())  # raises for a local source


def test_only_an_admin_repoints_a_project_to_a_local_path(host):
    _, client, auth, _, folder = host
    mine = folder.parent / "mine"
    mine.mkdir()
    added = client.post("/api/projects", headers=auth("local-admin"), json={"path": str(mine)})
    assert added.status_code == 201, added.text
    url = f"/api/projects/{added.json()['id']}"
    # the admin's project sits in the admin's org; make "plain" able to administer it
    with projects_routes.updating_projects() as registry:
        registry[added.json()["id"]]["org_id"] = "own"

    member = client.put(url, headers=auth("plain"), json={"path": str(folder)})

    assert member.status_code == 403, member.text
    assert "deployment administrator" in member.text


def test_mcp_key_of_a_member_cannot_register_a_local_path(host, monkeypatch):
    _, client, _, _, folder = host

    async def _key_of_plain(_header):
        return AuthenticatedKey(
            key_id="k", user_id="plain", org_id="own", scopes=("project:write", "api")
        )

    monkeypatch.setattr(mcp_remote_auth, "authenticate", _key_of_plain)

    got = client.post(
        "/api/mcp-stdio/projects",
        headers={"Authorization": "Bearer acw_fake"},
        json={"path": str(folder)},
    )

    assert got.status_code == 403, got.text
    assert "local path" in got.text


@pytest.mark.parametrize(
    ("method", "url", "key"),
    [
        ("POST", "/api/projects/scan", "basePath"),
        ("GET", "/api/files/discover", "base_path"),
        ("POST", "/api/git/init", "path"),
    ],
)
def test_host_folder_outside_a_project_needs_an_admin(host, method, url, key):
    _, client, auth, _, folder = host
    sent = {"params" if method == "GET" else "json": {key: str(folder)}}

    got = client.request(method, url, headers=auth("plain"), **sent)

    assert got.status_code == 404, got.text
    assert not (folder / ".git").exists()


def test_git_remote_outside_a_project_is_refused(host):
    _, client, auth, _, folder = host
    body = {"projectPath": str(folder), "repoFullName": "a/b"}

    got = client.post("/api/github/remote", headers=auth("plain"), json=body)

    assert got.status_code == 404, got.text


def test_cloned_repository_cannot_link_to_a_host_file(tmp_path):
    """The changelog and env routes open files by name, so a link would leave the clone."""
    secret = tmp_path / "secret"
    secret.write_text(SECRET_LINE)
    source = tmp_path / "source"
    source.mkdir()
    (source / "CHANGELOG.md").symlink_to(secret)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(source)]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "c", "--no-verify"]):
        subprocess.run([*git, *args], check=True)  # noqa: S603

    clone = asyncio.run(clone_or_update(str(source), slug="c", root=tmp_path / "ws"))

    assert SECRET_LINE not in (clone / "CHANGELOG.md").read_text()


def test_pull_into_an_older_clone_brings_no_link(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text(SECRET_LINE)
    source = tmp_path / "source"
    source.mkdir()
    (source / "README.md").write_text("r")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(source)]
    commit = [["add", "-A"], ["commit", "-qm", "c", "--no-verify"]]
    for args in (["init", "-q"], *commit):
        subprocess.run([*git, *args], check=True)  # noqa: S603
    old = tmp_path / "ws" / "c"
    subprocess.run(["git", "clone", "-q", str(source), str(old)], check=True)  # noqa: S603, S607
    (source / "CHANGELOG.md").symlink_to(secret)
    for args in commit:
        subprocess.run([*git, *args], check=True)  # noqa: S603

    clone = asyncio.run(clone_or_update(str(source), slug="c", root=tmp_path / "ws"))

    assert SECRET_LINE not in (clone / "CHANGELOG.md").read_text()


def test_shared_token_tests_a_stored_endpoint_and_docs_target(env, monkeypatch):
    _, client, auth, session = env
    monkeypatch.setenv("KMS_FERNET_KEY", base64.urlsafe_b64encode(b"f" * 32).decode())
    reset_backend_cache()

    async def _seed() -> None:
        async with session() as db:
            db.add(
                LLMEndpoint(
                    id="e",
                    user_id="plain",
                    label="n",
                    base_url="https://x.invalid",
                    default_model="m",
                )
            )
            db.add(
                DocsTargetConnection(
                    id="d",
                    user_id="plain",
                    label="n",
                    kind="backstage",
                    base_url="https://x.invalid",
                    api_token="fake",
                )
            )
            await db.commit()

    asyncio.run(_seed())
    monkeypatch.setattr(
        llm_routes, "_probe_models", lambda *_a: {"ok": True, "models": [], "message": "m"}
    )
    monkeypatch.setattr(docs_routes, "_probe", lambda *_a: {"ok": True, "message": "m"})

    stored = client.post("/api/llm-endpoints/e/test", headers=auth("shared"))
    other_admin = client.post("/api/llm-endpoints/e/test", headers=auth("local-admin"))
    missing = client.post("/api/docs-targets/nope/test", headers=auth("shared"))
    docs = client.post("/api/docs-targets/d/test", headers=auth("shared"))

    assert stored.status_code == 200, stored.text
    assert other_admin.status_code == 404  # ownership still binds a signed-in admin
    assert missing.status_code == 404, missing.text
    assert docs.status_code == 200, docs.text


def test_restricted_shared_token_is_nobody(env, monkeypatch):
    _, client, auth, _ = env
    monkeypatch.setattr(get_settings(), "LEGACY_SHARED_TOKEN_FULL_ACCESS", False)

    read = client.get(f"{S}/api-profiles", headers=auth("shared"))

    assert read.status_code == 401, read.text


@pytest.mark.parametrize(
    ("principal", "expected"),
    [
        ({**_key(None, "api", "admin"), "is_service": True}, False),
        (_key("local-admin", "api", "admin"), True),
    ],
)
def test_ownerless_service_key_is_not_an_admin(env, principal, expected):
    test_api_key_needs_admin_scope_and_the_right_org(env, principal, expected)


@pytest.mark.parametrize(("who", "typed"), [("plain", False), ("local-admin", True)])
def test_agent_console_input_needs_a_deployment_admin(env, monkeypatch, who, typed):
    assert bool(_console_input(env, monkeypatch, {"id": who})) is typed


@pytest.mark.parametrize("revoked", [False, True])
def test_agent_console_rechecks_a_personal_key(env, monkeypatch, revoked):
    principal = _key("local-admin", "admin")

    async def _again(_token):
        return None if revoked else principal

    monkeypatch.setattr(bridge, "_ws_acw_principal", _again)
    monkeypatch.setattr(bridge, "_ws_extract_token", lambda _ws: "acw_fake")

    assert bool(_console_input(env, monkeypatch, principal)) is not revoked


def _console_input(env, monkeypatch, principal) -> list[str]:
    _, _, _, session = env
    sent: list[str] = []
    state = SimpleNamespace(
        attached_connection_id=None,
        lock=asyncio.Lock(),
        spec_id="s",
        session_name="n",
        fifo_path=None,
    )

    class _Socket:
        def __init__(self):
            self.frames = [{"bytes": b"ls\n"}, {"type": "websocket.disconnect"}]

        async def accept(self):
            pass

        async def send_json(self, data):
            state.attached_connection_id = data["connection_id"]

        async def receive(self):
            return self.frames.pop(0)

        async def close(self, **_kw):
            pass

    async def _who(_ws):
        return principal

    async def _ok(*_a, **_kw):
        return None

    async def _idle(*_a, **_kw):
        await asyncio.sleep(5)
        yield b""

    async def _send(_name, payload):
        sent.append(payload)

    monkeypatch.setattr(pty_access.engine, "async_session_factory", session)
    monkeypatch.setattr(bridge, "authenticate_websocket", _who)
    monkeypatch.setattr(bridge, "authorize_project", _ok)
    monkeypatch.setattr(bridge, "_resolve_state_or_404", lambda *_a: state)
    monkeypatch.setattr(bridge, "_read_fifo_chunks", _idle)
    monkeypatch.setattr(bridge, "_project_of", lambda _s: "p")
    monkeypatch.setattr(
        bridge, "get_registry", lambda: SimpleNamespace(wrapper=SimpleNamespace(send_keys=_send))
    )
    monkeypatch.setattr(bridge, "async_session_factory", session)

    asyncio.run(bridge.agent_console_ws(_Socket(), "s"))
    return sent


def test_agent_console_attach_needs_a_deployment_admin():
    (route,) = [r for r in bridge.router.routes if r.path.endswith("/agent-console/attach")]

    assert project_authz.require_deployment_admin in [d.dependency for d in route.dependencies]


# ── Links already on disk ──────────────────────────────────────────

MARK = "fake-linked-secret-7777"
_P = "/api/projects/p"
_T = "/api/tasks/p:001-a"
_PF = "/api/pfactory/tasks/s1"


@pytest.fixture
def linked(env, tmp_path, monkeypatch):
    """A registered project, its task workspace, and a folder outside both."""
    monkeypatch.setenv("PROJECT_WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("PFACTORY_WORKSPACE_ROOT", str(tmp_path / "pf"))
    monkeypatch.setattr(get_settings(), "PROJECTS_DATA_DIR", str(tmp_path / "data"))
    repo, out = tmp_path / "ws" / "repo", tmp_path / "out"
    spec = tmp_path / "pf" / "workspaces" / "p" / "specs" / "s1"
    for folder in (repo / ".pfactory", spec, out, tmp_path / "data"):
        folder.mkdir(parents=True)
    (tmp_path / "data" / "projects.json").write_text(
        json.dumps({"p": {"id": "p", "name": "p", "path": str(repo)}})
    )
    (spec / "status.json").write_text('{"status": "triaged"}')
    for name, text in {
        "text": MARK,
        "json": json.dumps({"feature": MARK, "title": MARK, "k": MARK, "phases": MARK}),
        "env": f"GITHUB_TOKEN={MARK}\nLINEAR_TEAM_ID={MARK}\n",
    }.items():
        (out / name).write_text(text)

    def link(where: str, to: str, base: str = "repo") -> Path:
        at = (repo if base == "repo" else spec) / where
        at.parent.mkdir(parents=True, exist_ok=True)
        at.symlink_to(out / to if to != "." else out)
        return at

    _, client, auth, _ = env
    client = TestClient(env[0], raise_server_exceptions=False)

    def call(method: str, url: str, **kwargs):
        return client.request(method, url, headers=auth("shared"), **kwargs)

    return call, link, repo, spec, out, client, auth


READS = [
    ("repo", ".pfactory/specs/001-a/spec.md", "text", "POST", f"{_P}/changelog/specs"),
    ("repo", "CHANGELOG.md", "text", "GET", f"{_P}/changelog"),
    ("repo", ".pfactory/project_index.json", "json", "GET", f"{_P}/context"),
    ("repo", ".pfactory/.env", "env", "GET", f"{_P}/env"),
    ("repo", ".pfactory/specs/001-a/requirements.json", "json", "GET", _T),
    ("repo", ".pfactory/specs/001-a/task_logs.json", "json", "GET", f"{_T}/logs"),
    ("repo", ".pfactory/specs/001-a/qa_report.md", "text", "GET", f"{_T}/qa-report"),
    ("repo", "leak.txt", "text", "GET", "/api/files/read?path={repo}/leak.txt"),
    ("spec", "findings/triage_report.md", "text", "GET", f"{_PF}/triage-report.md"),
    ("spec", "context/tests_catalog.json", "json", "GET", f"{_PF}/catalog"),
]


@pytest.mark.parametrize(("base", "where", "to", "method", "url"), READS)
def test_link_out_of_a_project_is_not_read(linked, base, where, to, method, url):
    call, link, repo, *_ = linked
    (repo / ".pfactory" / "specs" / "001-a").mkdir(parents=True)
    link(where, to, base)
    body = {"taskIds": ["001-a"]} if method == "POST" else None

    r = call(method, url.format(repo=repo), json=body)

    assert MARK not in r.text, r.text


@pytest.mark.parametrize(
    ("method", "url"),
    [("GET", "/api/files/discover?base_path={repo}"), ("POST", "/api/projects/scan")],
)
def test_linked_folder_is_not_walked(linked, method, url):
    call, link, repo, _, out, *_ = linked
    (out / MARK / ".git").mkdir(parents=True)
    link("d", ".")
    body = {"basePath": str(repo), "maxDepth": 3} if method == "POST" else None

    r = call(method, url.format(repo=repo), json=body)

    assert r.status_code < 500, r.text
    assert MARK not in r.text, r.text


def test_evidence_stays_in_the_task_folder(linked):
    call, link, _, spec, out, *_ = linked
    (out / "shot.txt").write_text(MARK)
    link("findings/evidence/t1", ".", "spec")

    assert MARK not in call("GET", f"{_PF}/evidence/t1/shot.txt").text


def test_evidence_of_another_task_is_refused(linked):
    """Same project, so only the route's own check applies."""
    call, _, _, spec, *_ = linked
    other = spec.parent / "s2" / "findings"
    other.mkdir(parents=True)
    (other / "shot.txt").write_text(MARK)
    (spec / "findings" / "evidence").mkdir(parents=True)
    (spec / "findings" / "evidence" / "t1").symlink_to(other)

    assert MARK not in call("GET", f"{_PF}/evidence/t1/shot.txt").text


def test_log_stream_does_not_follow_a_link(linked, env, monkeypatch):
    _, link, _, _, out, client, _ = linked
    monkeypatch.setattr(db_engine, "async_session_factory", env[3])
    link("logs/planner.log", "text", "spec")
    seen = []
    with contextlib.suppress(Exception):
        with client.websocket_connect(f"{_PF}/logs/stream?token={SHARED}") as ws:
            seen.append(ws.receive_text())  # the first message is the whole tail

    assert MARK not in "".join(seen)


@pytest.mark.parametrize("name", ["outside", "linked", "absolute link", "dotdot"])
def test_merge_takes_only_plain_test_files_of_the_task(linked, name):
    call, link, _, spec, out, *_ = linked
    (spec / "findings").mkdir()
    (spec / "tests").mkdir()
    test_file = {
        "outside": str(out / "text"),
        "linked": "tests/leak.py",
        "absolute link": str(spec / "tests" / "leak.py"),
        "dotdot": "tests/../tests/ok.py",
    }[name]
    (spec / "tests" / "ok.py").write_text("def test_ok(): pass\n")
    link("tests/leak.py", "text", "spec")
    (spec / "findings" / "verdicts.json").write_text(
        json.dumps({"verdicts": [{"verdict": "accept", "test_file": test_file}]})
    )

    r = call("POST", f"{_PF}/merge", json={"target_branch": "b"})

    assert r.status_code == 400, r.text
    assert "task folder" in r.text


@pytest.mark.parametrize("absolute", [True, False])
def test_merge_takes_a_test_file_of_the_task(linked, absolute):
    """The evaluator is given absolute paths, so its verdicts may hold them."""
    call, _, _, spec, *_ = linked
    (spec / "findings").mkdir()
    (spec / "tests").mkdir()
    (spec / "tests" / "ok.py").write_text("def test_ok(): pass\n")
    test_file = str(spec / "tests" / "ok.py") if absolute else "tests/ok.py"
    (spec / "findings" / "verdicts.json").write_text(
        json.dumps({"verdicts": [{"verdict": "accept", "test_file": test_file}]})
    )

    r = call("POST", f"{_PF}/merge", json={"target_branch": "b"})

    assert r.status_code == 200, r.text
    assert "tests/ok.py" in r.text


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("PATCH", f"{_P}/env", {"linearTeamId": "changed"}),
        ("PATCH", f"{_P}/settings", {"model": "changed"}),
    ],
)
def test_env_write_does_not_follow_a_link(linked, method, url, body):
    call, link, _, _, out, *_ = linked
    link(".pfactory/.env", "env")
    before = (out / "env").read_text()

    call(method, url, json=body)

    assert (out / "env").read_text() == before


@pytest.mark.parametrize(
    ("where", "method", "url", "body"),
    [
        (
            "CHANGELOG.md",
            "POST",
            f"{_P}/changelog/save",
            {"content": "changed", "version": "1.0.0"},
        ),
        (
            ".pfactory/specs/001-a/requirements.json",
            "PATCH",
            _T,
            {"title": "t", "description": "changed"},
        ),
        (".pfactory/specs/001-a/test_plan.json", "POST", f"{_T}/recover", {}),
    ],
)
def test_file_write_does_not_follow_a_link(linked, where, method, url, body):
    call, link, repo, _, out, *_ = linked
    (repo / ".pfactory" / "specs" / "001-a").mkdir(parents=True)
    to = "json" if where.endswith(".json") else "text"
    link(where, to)
    before = (out / to).read_text()

    call(method, url, json=body)

    assert (out / to).read_text() == before


@pytest.mark.parametrize(
    ("where", "method", "url", "body"),
    [
        (
            ".pfactory/assets",
            "POST",
            f"{_P}/changelog/images",
            {"imageData": "aGVsbG8=", "filename": "a.png"},
        ),
        (".pfactory/insights", "POST", f"{_P}/insights/sessions", None),
    ],
)
def test_nothing_is_created_behind_a_linked_folder(linked, where, method, url, body):
    call, link, _, _, out, *_ = linked
    link(where, ".")
    before = sorted(p.name for p in out.rglob("*"))

    call(method, url, json=body)

    assert sorted(p.name for p in out.rglob("*")) == before


def test_delete_does_not_reach_behind_a_link(linked):
    call, link, _, _, out, *_ = linked
    (out / "001-a").mkdir()
    (out / "001-a" / "spec.md").write_text(MARK)
    link(".pfactory/specs", ".")

    call("DELETE", _T)

    assert (out / "001-a" / "spec.md").exists()


CHANGES = {
    "open": lambda d, _: (d / "f").read_text(),
    "listdir": lambda d, _: os.listdir(d),
    "scandir": lambda d, _: list(os.scandir(d)),
    "remove": lambda d, _: os.remove(d / "f"),
    "rmdir": lambda d, _: os.rmdir(d / "sub"),
    "mkdir": lambda d, _: os.mkdir(d / "new"),
    "chmod": lambda d, _: os.chmod(d / "f", 0o600),
    "rename": lambda d, here: os.rename(here, d / "moved"),
    "link": lambda d, here: os.link(here, d / "hard"),
    "symlink": lambda d, here: os.symlink(here, d / "soft"),
    "truncate": lambda d, _: os.truncate(d / "f", 0),
    "rmtree": lambda d, _: shutil.rmtree(d / "sub"),
}


@pytest.mark.parametrize("change", CHANGES)
def test_every_file_call_of_a_request_is_checked(linked, change):
    _, link, repo, _, out, *_ = linked
    (out / "f").write_text("x")
    (out / "sub").mkdir()
    (repo / "mine").write_text("x")
    link("d", ".")
    before = sorted(p.name for p in out.iterdir())

    token = fs_guard._IN_REQUEST.set(True)
    try:
        with pytest.raises(PermissionError, match="leaves its project"):
            CHANGES[change](repo / "d", repo / "mine")
    finally:
        fs_guard._IN_REQUEST.reset(token)

    assert sorted(p.name for p in out.iterdir()) == before


def test_link_inside_the_same_project_still_works(linked):
    call, _, repo, spec, *_ = linked
    (repo / "real.json").write_text(json.dumps({"k": MARK}))
    (repo / "near").symlink_to("real.json")
    (spec / "context").mkdir()
    (spec / "context" / "tests_catalog.json").symlink_to(repo / "real.json")  # task -> project

    assert MARK in call("GET", f"/api/files/read?path={repo}/near").text
    assert MARK in call("GET", f"{_PF}/catalog").text


def test_the_git_folder_is_not_read_through_the_files_api(linked):
    """``.git/config`` can hold a remote's token."""
    call, _, repo, *_ = linked
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text(MARK)
    (repo / "alias").symlink_to(".git/config")
    for path in (".git/config", "alias"):
        assert MARK not in call("GET", f"/api/files/read?path={repo}/{path}").text
        assert MARK not in call("GET", f"/api/files/serve?path={repo}/{path}&root={repo}").text
    assert "config" not in call("GET", f"/api/files/list?path={repo}/.git").text


@pytest.mark.parametrize("before", ["", "../repo/"])
def test_dots_after_a_link_do_not_hide_it(linked, before):
    """``..`` counts from the link's target, so the path as text says nothing."""
    call, _, repo, _, out, *_ = linked
    deep = out / "a" / "b" / "c" / "d"  # deeper than the project in the workspace root
    deep.mkdir(parents=True)
    (repo / "deep").symlink_to(deep)

    path = f"{repo}/{before}deep/../../../../text"
    assert Path(path).read_text() == MARK  # outside a request nothing is checked
    assert fs_guard.leaves_project(path)
    assert fs_guard.leaves_project(f"{repo}/{before}deep/..")
    assert MARK not in call("GET", f"/api/files/read?path={path}").text


def test_dots_after_a_link_inside_the_project_work(linked):
    _, _, repo, *_ = linked
    (repo / "a" / "b").mkdir(parents=True)
    (repo / "a" / "mine").write_text("x")
    (repo / "near").symlink_to(repo / "a" / "b")

    assert not fs_guard.leaves_project(f"{repo}/near/../mine")


def test_guard_holds_in_an_unregistered_workspace(linked, tmp_path):
    _, link, _, _, out, *_ = linked
    clone = tmp_path / "ws" / "orphan"
    clone.mkdir()
    (clone / "l").symlink_to(out / "text")

    assert fs_guard.leaves_project(str(clone / "l"))
    assert not fs_guard.leaves_project(str(out / "text"))


@pytest.mark.parametrize(("who", "shown"), [("plain", False), ("shared", True)])
def test_provider_login_is_shown_to_an_admin_only(linked, monkeypatch, who, shown):
    *_, client, auth = linked
    info = SimpleNamespace(to_dict=lambda: {"name": "claude", "authMethod": f"OAuth ({MARK})"})

    async def _detect():
        return [info]

    async def _member():
        return {"id": who}

    monkeypatch.setattr(insights_providers, "detect_all_providers", _detect)
    client.app.dependency_overrides[_provider_gate()] = _member

    r = client.get(f"{_P}/insights/providers", headers=auth(who))

    assert r.status_code == 200, r.text
    assert (MARK in r.text) is shown


def _provider_gate():
    route = next(r for r in insights_routes.router.routes if getattr(r, "path", "") == "/providers")
    return route.dependencies[0].dependency


# ── API keys on organisation and account routes ────────────────────

_ORG_WRITES = [
    ("POST", "/api/orgs/def/members/invite", {"email": "plain@example.test", "role": "admin"}),
    ("PUT", "/api/orgs/def/members/plain", {"role": "admin"}),
    ("DELETE", "/api/orgs/def/members/sso-member", None),
    ("PUT", "/api/orgs/def", {"name": "changed"}),
    ("DELETE", "/api/orgs/def", None),
    ("POST", "/api/orgs", {"name": "another"}),
    ("DELETE", "/api/keys/nope", None),
    ("POST", "/api/users/sso-owner/gdpr-erasure", None),
    ("GET", "/api/orgs/def/audit", None),
    ("GET", "/api/audit/export?org_id=def", None),
]


def _issue_key(monkeypatch, session, uid: str, scopes: str, org: str) -> dict[str, str]:
    """A real personal key in the test database, read by the real middleware."""
    raw = f"acw_fake-{uid}-{org}"

    async def _add() -> None:
        async with session() as db:
            db.add(
                ApiKey(
                    id="k",
                    name="k",
                    user_id=uid,
                    org_id=org,
                    key_hash=api_keys_routes._store_key_hash(raw),
                    scopes=scopes,
                )
            )
            await db.commit()

    async def _db():
        async with session() as db:
            yield db

    asyncio.run(_add())
    # The middleware calls it directly. Another test file re-imports server.database, so the
    # module the app bound and the one imported late can differ.
    monkeypatch.setattr(db_engine, "get_db", _db)
    monkeypatch.setattr("server.database.engine.get_db", _db)
    return {"Authorization": f"Bearer {raw}"}


@pytest.mark.parametrize(("method", "url", "body"), _ORG_WRITES)
@pytest.mark.parametrize(("scopes", "org"), [("api,project:read", "def"), ("api,admin", "own")])
def test_narrow_key_changes_no_account_or_org(env, monkeypatch, scopes, org, method, url, body):
    # where the path names no org, the key must be the default org's
    _, client, _, session = env
    headers = _issue_key(monkeypatch, session, "sso-owner", scopes, org)

    r = client.request(method, url, headers=headers, json=body)

    assert r.status_code == 403, r.text
    assert "API key" in r.text, r.text


@pytest.mark.parametrize(
    ("who", "scopes", "org", "url", "expected"),
    [
        ("sso-owner", "api,admin", "def", "/api/orgs/def", 200),
        ("sso-owner", "api,project:read", "def", "/api/orgs/def", 200),
        ("sso-owner", "api,admin", "def", "/api/orgs/own", 403),
    ],
)
def test_key_reads_its_own_org_only(env, monkeypatch, who, scopes, org, url, expected):
    _, client, _, session = env
    r = client.get(url, headers=_issue_key(monkeypatch, session, who, scopes, org))
    assert r.status_code == expected, r.text


def test_admin_key_still_manages_the_default_org(env, monkeypatch):
    _, client, _, session = env
    headers = _issue_key(monkeypatch, session, "sso-owner", "api,admin", "def")

    r = client.put("/api/orgs/def/members/plain", headers=headers, json={"role": "admin"})
    missing = client.put("/api/orgs/def/members/nobody", headers=headers, json={"role": "admin"})

    assert r.status_code != 403, r.text
    assert missing.status_code == 404, missing.text


def test_mcp_proxy_does_not_read_behind_a_link(linked, env, monkeypatch):
    _, link, _, _, _, client, _ = linked
    link(".pfactory/specs/001-a/requirements.json", "json")
    monkeypatch.setattr(db_engine, "async_session_factory", env[3])
    headers = _issue_key(monkeypatch, env[3], "sso-owner", "api,admin,mcp:read", "def")
    # which project the key may see is not under test
    monkeypatch.setattr(sys.modules["server.mcp_stdio.router"], "_authorize_key", _allow)

    r = client.get("/api/mcp-stdio/tasks/p:001-a", headers=headers)

    assert r.status_code in (200, 500), r.text  # reached the route, not an auth refusal
    assert MARK not in r.text, r.text


async def _allow(*_a, **_kw):
    return None
