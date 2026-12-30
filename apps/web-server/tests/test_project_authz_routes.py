"""Route-table authorization and contract matrix regression tests (#1099)."""

from __future__ import annotations

import ast
import asyncio
import dis
import inspect
import textwrap
import threading
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from plan.service import PlanServiceError
from server import auth
from server.config import get_settings
from server.database.engine import get_db
from server.database.models import Base, Organization, OrgMember, User
from server.main import create_app
from server.mcp_remote import auth as mcp_remote_auth, tools as mcp_remote_tools
from server.mcp_remote.auth import AuthenticatedKey
from server.mcp_remote.server import router as mcp_remote_router
from server.mcp_stdio import router as mcp_stdio_router
from server.mcp_stdio.auth import MCP_READ_SCOPE, require_acw_scope
from server.rmux import bridge as rmux_bridge
from server.routes import (
    files as files_routes,
    git as git_routes,
    pfactory_tasks as pfactory_tasks_routes,
    plan_meta,
    plan_pipeline as plan_pipeline_routes,
    project_authz,
    projects as projects_routes,
    tasks as tasks_routes,
)
from server.routes.project_authz import PlanAccessChecker, require_project_role
from server.services import project_paths
from server.websockets.task_access import AllTaskSocketAccess, TaskSocketAccess
from tools import git_writer

# Routes that need no guard, by the reason each is exempt. Read the handler before adding one.
_NON_PROJECT_GROUPS: dict[str, tuple[tuple[str, str], ...]] = {
    "public or pre-login: served without a session": (
        ("GET", "/.well-known/agent-skills/index.json"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/logout"),
        ("GET", "/api/auth/oidc/callback"),
        ("GET", "/api/auth/oidc/enabled"),
        ("GET", "/api/auth/oidc/login"),
        ("POST", "/api/auth/oidc/logout"),
        ("POST", "/api/auth/oidc/refresh"),
        ("POST", "/api/auth/refresh"),
        ("POST", "/api/auth/register"),
        ("GET", "/api/drain"),
        ("GET", "/api/health"),
        ("POST", "/api/logs/frontend"),
        ("GET", "/api/ready"),
        ("GET", "/metrics"),
    ),
    (
        "plan MCP transport: mcp_rpc checks the PFACTORY_MCP_SECRET bearer; a service "
        "principal by design (#977)"
    ): (("POST", "/mcp"),),
    "caller's own account: rows are selected by the authenticated user's id": (
        ("GET", "/api/auth/me"),
        ("GET", "/api/docs-targets"),
        ("POST", "/api/docs-targets"),
        ("DELETE", "/api/docs-targets/{target_id}"),
        ("GET", "/api/docs-targets/{target_id}"),
        ("PUT", "/api/docs-targets/{target_id}"),
        ("GET", "/api/email/accounts"),
        ("DELETE", "/api/email/accounts/{account_id}"),
        ("GET", "/api/email/auth/gmail/start"),
        ("GET", "/api/email/auth/outlook/start"),
        ("POST", "/api/email/test/{account_id}"),
        ("GET", "/api/keys"),
        ("POST", "/api/keys"),
        ("DELETE", "/api/keys/{key_id}"),
        ("GET", "/api/llm-endpoints"),
        ("POST", "/api/llm-endpoints"),
        ("DELETE", "/api/llm-endpoints/{endpoint_id}"),
        ("GET", "/api/llm-endpoints/{endpoint_id}"),
        ("PUT", "/api/llm-endpoints/{endpoint_id}"),
        ("GET", "/api/notifications"),
        ("POST", "/api/notifications/read-all"),
        ("GET", "/api/notifications/unread-count"),
        ("POST", "/api/notifications/{notification_id}/read"),
    ),
    "gmail_oauth_callback consumes one-time state to identify the initiating user": (
        ("GET", "/api/email/auth/gmail/callback"),
    ),
    "outlook_oauth_callback consumes one-time state to identify the initiating user": (
        ("GET", "/api/email/auth/outlook/callback"),
    ),
    "org-scoped: uses the caller's org memberships or an org role; no project named": (
        ("GET", "/api/audit/export"),
        ("GET", "/api/git-credentials"),
        ("POST", "/api/git-credentials"),
        ("DELETE", "/api/git-credentials/{cred_id}"),
        ("GET", "/api/orgs"),
        ("POST", "/api/orgs"),
        ("DELETE", "/api/orgs/{org_id}"),
        ("GET", "/api/orgs/{org_id}"),
        ("PUT", "/api/orgs/{org_id}"),
        ("GET", "/api/orgs/{org_id}/audit"),
        ("GET", "/api/orgs/{org_id}/members"),
        ("POST", "/api/orgs/{org_id}/members/invite"),
        ("DELETE", "/api/orgs/{org_id}/members/{user_id}"),
        ("PUT", "/api/orgs/{org_id}/members/{user_id}"),
        ("GET", "/api/test-credentials"),
        ("POST", "/api/test-credentials"),
        ("DELETE", "/api/test-credentials/{cred_id}"),
    ),
    "returns a fixed body and reads nothing": (
        ("GET", "/api/memory/databases"),
        ("POST", "/api/memory/test-connection"),
        ("POST", "/api/memory/test-graphiti"),
        ("POST", "/api/memory/validate-api-key"),
        ("GET", "/api/settings/source-env"),
        ("GET", "/api/settings/source-token-check"),
        ("GET", "/api/updates/source/check"),
        ("GET", "/api/updates/source/version"),
    ),
    "static catalog or feature flags; reads no stored row": (
        ("GET", "/api/capabilities"),
        ("GET", "/api/mcp-stdio/plan/meta/categories"),
        ("GET", "/api/plan/meta/categories"),
        ("GET", "/api/plan/meta/providers"),
        ("GET", "/api/plan/meta/registry"),
        ("GET", "/api/plan/meta/templates"),
        ("GET", "/api/skills/categories"),
        ("GET", "/api/skills/list"),
        ("GET", "/api/skills/search"),
        ("GET", "/api/skills/suggest"),
        ("GET", "/api/skills/{category}/{skill_name}"),
    ),
    "stateless parser: returns the parsed upload or text and stores nothing": (
        ("POST", "/api/plan/ingest"),
        ("POST", "/api/plan/ingest-text"),
    ),
    "deployment settings and provider accounts: one store per deployment; names no project": (
        ("GET", "/api/email/credentials-status"),
        ("GET", "/api/settings/auto-switch"),
        ("GET", "/api/settings/claude-credentials-exist"),
        ("GET", "/api/settings/tab-state"),
    ),
    "server host tools and runtimes: describes the server host; names no project": (
        ("GET", "/api/claude-code/version"),
        ("GET", "/api/github/cli/check"),
        ("GET", "/api/github/copilot/config"),
        ("GET", "/api/github/models"),
        ("GET", "/api/github/token"),
        ("GET", "/api/ollama/installed"),
        ("GET", "/api/provider-runtimes"),
    ),
    "deployment memory backend: reports its config or probes values given in the request": (
        ("GET", "/api/memory/infrastructure"),
    ),
    "deployment-wide cloud and visual-inspection run stores; names no project": (
        ("GET", "/api/cloud/assessment"),
        ("GET", "/api/cloud/assessments"),
        ("GET", "/api/cloud/assessments/{assessment_id}"),
        ("GET", "/api/cloud/assessments/{assessment_id}/download/{kind}"),
        ("GET", "/api/visual-inspections"),
        ("GET", "/api/visual-inspections/{run_id}"),
        ("GET", "/api/visual-inspections/{run_id}/download/{kind}"),
    ),
    "MCP transport: authenticates the acw key; authorization is per tool call": (
        ("POST", "/api/mcp-remote/messages/"),
        ("GET", "/api/mcp-remote/sse"),
    ),
}

NON_PROJECT_ROUTES: dict[tuple[str, str], str] = {
    route: reason for reason, routes in _NON_PROJECT_GROUPS.items() for route in routes
}

_PROJECT_PARAMS = frozenset({"project_id", "projectId", "task_id", "spec_id"})

# These name a project or task and authorize it inside the handler. A new route of
# this shape needs a guard dependency instead.
_IN_HANDLER_PARAM_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("PATCH", "/api/mcp-stdio/projects/{project_id}/plan-sources"),
        ("GET", "/api/mcp-stdio/tasks/{task_id}"),
        ("POST", "/api/mcp-stdio/tasks/{task_id}/approve-plan"),
        ("GET", "/api/mcp-stdio/tasks/{task_id}/logs"),
        ("POST", "/api/mcp-stdio/tasks/{task_id}/recover"),
        ("POST", "/api/mcp-stdio/tasks/{task_id}/start"),
        ("GET", "/api/mcp-stdio/tasks/{task_id}/status"),
        ("POST", "/api/mcp-stdio/tasks/{task_id}/stop"),
        ("POST", "/api/mcp-stdio/tasks/{task_id}/worktree/create-pr"),
        ("GET", "/api/mcp-stdio/tasks/{task_id}/worktree/diff"),
        ("POST", "/api/mcp-stdio/tasks/{task_id}/worktree/merge"),
        ("POST", "/api/tasks/{spec_id}/agent-console/detach"),
    }
)

# The method that runs a class guard's check; every other checker class uses ``check``.
_CHECK_METHOD: dict[object, str] = {TaskSocketAccess: "connect", AllTaskSocketAccess: "connect"}


def _dependencies(dependant: Dependant) -> Iterator[Dependant]:
    for dep in dependant.dependencies:
        yield dep
        yield from _dependencies(dep)


def _dependency_guard(route: APIRoute | APIWebSocketRoute, *, admin: bool = True) -> bool:
    """Whether a dependency guards what this route names, not just any project."""
    path_params = set(route.param_convertors)
    required = path_params & _PROJECT_PARAMS or path_params
    for dep in _dependencies(route.dependant):
        if admin and dep.call is project_authz.require_deployment_admin:
            return True
        authorized = project_authz.dependency_guard_params(dep.call)
        named = required or {field.alias for field in (*dep.query_params, *dep.body_params)}
        if authorized & named:
            return True
    return False


def _route_is_guarded(route: APIRoute | APIWebSocketRoute) -> bool:
    return _dependency_guard(route) or route.endpoint in project_authz.ENDPOINT_GUARDS


def _needs_dependency(route: APIRoute | APIWebSocketRoute) -> bool:
    return (
        isinstance(route, APIRoute)
        and bool(_PROJECT_PARAMS & set(route.param_convertors))
        and not _dependency_guard(route)
    )


def _resolve(node: ast.expr, names: dict[str, Any]) -> Any:
    """The global that ``name`` or ``module.name`` refers to, else None."""
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        module = names.get(node.value.id)
        return getattr(module, node.attr, None) if inspect.ismodule(module) else None
    return None


def _checked_class(call: ast.Call, built: dict[str, ast.expr], names: dict[str, Any]) -> Any:
    """The guard class whose check method ``call`` runs on an instance, else None."""
    if not isinstance(call.func, ast.Attribute):
        return None
    owner = call.func.value
    if isinstance(owner, ast.Name):
        built_by = built.get(owner.id)
    else:
        built_by = owner.func if isinstance(owner, ast.Call) else None
    cls = _resolve(built_by, names) if built_by else None
    if isinstance(cls, type) and call.func.attr == _CHECK_METHOD.get(cls, "check"):
        return cls
    return None


def _called_guards(fn: Any, seen: set[Any]) -> set[object]:
    """Guards ``fn`` calls, directly or through other ``server`` functions."""
    # shortcut: misses calls made only inside a nested function; follow those when a
    # handler first needs it.
    if fn in seen or not inspect.isfunction(fn):
        return set()
    seen.add(fn)
    try:
        nodes = list(ast.walk(ast.parse(textwrap.dedent(inspect.getsource(fn)))))
    except (OSError, TypeError, SyntaxError):
        return set()
    names = {
        i.argval: fn.__globals__.get(i.argval)
        for i in dis.get_instructions(fn)
        if i.opname == "LOAD_GLOBAL"
    }
    built = {
        target.id: node.value.func
        for node in nodes
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    awaited = {
        id(inner) for node in nodes if isinstance(node, ast.Await) for inner in ast.walk(node)
    }
    found: set[object] = set()
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        target = _checked_class(node, built, names)
        called = getattr(target, _CHECK_METHOD.get(target, "check")) if target else None
        if called is None:
            called = _resolve(node.func, names)
            if not inspect.isfunction(called) or not called.__module__.startswith("server."):
                continue
            target = called
        # A coroutine that nothing awaits never runs its check.
        if inspect.iscoroutinefunction(called) and id(node) not in awaited:
            continue
        if target is called:
            found |= _called_guards(called, seen)
        if project_authz.is_project_guard(target):
            found.add(target)
    return found


@cache
def _handler_guards(endpoint: Any) -> frozenset[object]:
    return frozenset(_called_guards(endpoint, set()))


def _runs(route: APIRoute | APIWebSocketRoute, guard: object) -> bool:
    if isinstance(guard, type) and any(
        isinstance(dep.call, guard) for dep in _dependencies(route.dependant)
    ):
        return True
    return guard in _handler_guards(route.endpoint)


def _runs_a_guard(route: APIRoute | APIWebSocketRoute) -> list[str]:
    return sorted(
        getattr(guard, "__name__", repr(guard))
        for guard in project_authz._PROJECT_GUARDS
        if _runs(route, guard)
    )


def test_route_guard_detection_needs_a_guard_for_the_route() -> None:
    app = FastAPI()

    @app.get("/unguarded")
    def unguarded() -> dict[str, bool]:
        # require_project_role is named here but never called.
        return {"ok": True}

    @app.get("/scope-only", dependencies=[Depends(require_acw_scope(MCP_READ_SCOPE))])
    def scope_only() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/reference-only")
    def reference_only() -> dict[str, bool]:
        unused = require_project_role
        return {"ok": bool(unused)}

    @app.get("/tasks/{task_id}", dependencies=[Depends(project_authz.require_project_access())])
    def project_guard_on_task(task_id: str) -> dict[str, str]:
        return {"task": task_id}

    @app.get("/constructor-only")
    def constructor_only(
        _: object = Depends(project_authz.ProjectAccessChecker),
    ) -> None:
        return None

    @app.get(
        "/admin/tasks/{task_id}", dependencies=[Depends(project_authz.require_deployment_admin)]
    )
    def admin_task(task_id: str) -> dict[str, str]:
        return {"task": task_id}

    @app.get("/undeclared")
    async def undeclared() -> None:
        await require_project_role(None, None, "viewer", db=cast(Any, None))

    @app.get("/built-never-checked")
    def built_never_checked() -> None:
        PlanAccessChecker("member")

    @app.get("/built-and-checked")
    async def built_and_checked() -> None:
        await PlanAccessChecker("member").check(None, None, cast(Any, None))

    @app.get("/never-awaited")
    async def never_awaited() -> None:
        cast(Any, require_project_role(None, None, "viewer", db=cast(Any, None)))
        cast(Any, PlanAccessChecker("member").check(None, None, cast(Any, None)))

    @app.get("/through-module")
    async def through_module() -> None:
        await project_authz.require_project_role(None, None, "viewer", db=cast(Any, None))
        await project_authz.PlanAccessChecker("member").check(None, None, cast(Any, None))

    class Loose(project_authz.ProjectAccessChecker):
        async def __call__(self) -> None:  # type: ignore[override]
            return None

    @app.get("/loose/{project_id}", dependencies=[Depends(Loose("viewer"))])
    async def loose() -> None:
        return None

    routes = {route.path: route for route in app.routes if isinstance(route, APIRoute)}
    credited = [
        path
        for path in (
            "/unguarded",
            "/scope-only",
            "/reference-only",
            "/tasks/{task_id}",
            "/constructor-only",
            "/loose/{project_id}",
        )
        if _route_is_guarded(routes[path])
    ]
    assert not credited, f"Credited without a guard for the route: {credited}"

    admin = routes["/admin/tasks/{task_id}"]
    assert _route_is_guarded(admin)
    assert not _dependency_guard(admin, admin=False)

    assert not _runs_a_guard(routes["/reference-only"])
    assert _runs_a_guard(routes["/undeclared"]) == ["require_project_role"]
    assert not _runs_a_guard(routes["/built-never-checked"])
    assert _runs_a_guard(routes["/built-and-checked"]) == ["PlanAccessChecker"]
    assert not _runs_a_guard(routes["/never-awaited"])
    assert _runs_a_guard(routes["/through-module"]) == ["PlanAccessChecker", "require_project_role"]


def test_guarded_by_rejects_unregistered_guards() -> None:
    def unregistered() -> None:
        return None

    with pytest.raises(ValueError, match="registered project guards"):
        project_authz.guarded_by()
    with pytest.raises(ValueError, match="registered project guards"):
        project_authz.guarded_by(unregistered)
    assert project_authz.is_project_guard(project_authz.require_deployment_admin)


def test_every_non_public_route_and_websocket_wires_project_authorization() -> None:
    """Every route has a fitting guard dependency, a checked ``guarded_by`` or an exemption."""
    app = create_app()
    app.include_router(rmux_bridge.router)
    # create_app() mounts this only when the remote MCP server is enabled.
    app.include_router(mcp_remote_router)

    seen: set[tuple[str, str]] = set()
    guarded: set[tuple[str, str]] = set()
    unguarded: set[tuple[str, str]] = set()
    needs_dependency: set[tuple[str, str]] = set()
    undeclared: dict[tuple[str, str], list[str]] = {}
    idle: list[tuple[str, str]] = []

    other: set[tuple[str, str]] = set()
    for route in app.routes:
        if not isinstance(route, (APIRoute, APIWebSocketRoute)):
            other.add((type(route).__name__, getattr(route, "path", "")))
            continue
        methods = route.methods if isinstance(route, APIRoute) else {"WS"}
        keys = {(method, route.path) for method in methods}
        seen |= keys
        # Per route: two handlers may share a method and path.
        if _route_is_guarded(route):
            guarded |= keys
        else:
            unguarded |= keys
        if _needs_dependency(route):
            needs_dependency |= keys
        declared = project_authz.ENDPOINT_GUARDS.get(route.endpoint, ())
        if not all(_runs(route, guard) for guard in declared):
            idle.extend(keys)
        ran = _runs_a_guard(route)
        if ran and not declared and not _dependency_guard(route, admin=False):
            undeclared.update(dict.fromkeys(keys, ran))

    # The walk cannot look for a guard on a mount or a plain route, so each is named here:
    # the built frontend and FastAPI's own pages (the docs only with DEBUG on).
    pages = ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc")
    not_looked_at = other - {("Mount", ""), *(("Route", page) for page in pages)}
    assert not not_looked_at, f"Routes the walk cannot check: {sorted(not_looked_at)}"

    listed = set(NON_PROJECT_ROUTES)
    assert not unguarded - listed, (
        f"Routes with no guard and no reason: {sorted(unguarded - listed)}"
    )
    assert needs_dependency == _IN_HANDLER_PARAM_ROUTES, (
        f"Routes naming a project or task need a guard dependency: "
        f"{sorted(needs_dependency ^ _IN_HANDLER_PARAM_ROUTES)}"
    )
    assert not idle, f"A declared guard is never run: {sorted(idle)}"
    assert not undeclared, f"Handlers run a guard they do not declare: {undeclared}"

    assert not listed - seen, f"Stale exemptions: {sorted(listed - seen)}"
    assert not listed & guarded, f"Guarded routes still listed: {sorted(listed & guarded)}"
    assert not [key for key in listed if any(f"{{{p}}}" in key[1] for p in _PROJECT_PARAMS)]
    assert sum(map(len, _NON_PROJECT_GROUPS.values())) == len(listed), "Listed under two reasons"

    assert len(guarded) >= 200
    assert {
        ("WS", "/ws/tasks/{task_id}/logs"),
        ("WS", "/ws/tasks/{task_id}/progress"),
        ("WS", "/ws/terminal/{terminal_id}"),
        ("WS", "/ws/events"),
        ("WS", "/api/pfactory/tasks/{spec_id}/logs/stream"),
        ("WS", "/api/tasks/{spec_id}/agent-console/ws"),
    } <= guarded


def test_mcp_stdio_and_remote_tool_tables_enforce_project_authorization() -> None:
    # 1. Remote MCP tools: every tool in get_tool_definitions() must be in _SCOPE_FOR_TOOL
    # and dispatch_tool_call must route through _authorize_call or _visible_project_ids.
    tool_defs = mcp_remote_tools.get_tool_definitions()
    tool_names = {d["name"] for d in tool_defs}
    assert tool_names == set(mcp_remote_tools._SCOPE_FOR_TOOL.keys())
    dispatch_globals = mcp_remote_tools.dispatch_tool_call.__globals__
    dispatch_source = textwrap.dedent(inspect.getsource(mcp_remote_tools.dispatch_tool_call))
    dispatch_calls = {
        node.func.id
        for node in ast.walk(ast.parse(dispatch_source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "_authorize_call" in dispatch_calls
    assert any(
        instruction.argval == "_authorize_call"
        and dispatch_globals["_authorize_call"] is mcp_remote_tools._authorize_call
        for instruction in dis.get_instructions(mcp_remote_tools.dispatch_tool_call)
    )
    assert mcp_remote_tools._SCOPE_FOR_TOOL["pfactory.merge_pr"] == "task:merge"

    # 2. Stdio MCP proxy routes: every non-meta route in mcp_stdio.router must enforce
    # project / plan authorization and require an acw_ scope dependency.
    stdio_routes = [r for r in mcp_stdio_router.routes if isinstance(r, APIRoute)]
    assert len(stdio_routes) >= 20
    for route in stdio_routes:
        if route.path == "/api/mcp-stdio/plan/meta/categories":
            continue
        assert _route_is_guarded(route), f"MCP stdio route {route.path} lacks project guard"
        assert any(
            getattr(dep.call, "__module__", "") == "server.mcp_stdio.auth"
            and getattr(dep.call, "__name__", "") == "_check"
            for dep in route.dependant.dependencies
        ), f"MCP stdio route {route.path} lacks scoped key dependency"


def _seed_workspace_and_projects(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, Any]]:
    repo_a, repo_b = tmp_path / "workspace" / "proj-a", tmp_path / "workspace" / "proj-b"
    for repo in (repo_a, repo_b):
        spec_dir = repo / ".pfactory" / "specs" / "001-demo"
        spec_dir.mkdir(parents=True)
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        (spec_dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        (spec_dir / "requirements.json").write_text(
            '{"title": "Demo", "description": "Desc"}', encoding="utf-8"
        )
    ws_root = tmp_path / "pf_workspaces"
    for pid, sid in (("proj-a", "spec-a"), ("proj-b", "spec-b")):
        sdir = ws_root / "workspaces" / pid / "specs" / sid
        sdir.mkdir(parents=True)
        (sdir / "status.json").write_text(
            f'{{"task_id": "{sid}", "status": "completed", "phase": "done"}}',
            encoding="utf-8",
        )
    projects_data: dict[str, Any] = {
        "proj-a": {
            "name": "Project A",
            "path": str(repo_a),
            "org_id": "org-a",
            "repo": "org-a/repo-a",
            "created_at": "2026-01-01T00:00:00",
            "updated_at": "2026-01-01T00:00:00",
        },
        "proj-b": {
            "name": "Project B",
            "path": str(repo_b),
            "org_id": "org-b",
            "repo": "org-b/repo-b",
            "created_at": "2026-01-01T00:00:00",
            "updated_at": "2026-01-01T00:00:00",
        },
    }
    return repo_a, repo_b, ws_root, projects_data


@pytest.fixture
def matrix_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(get_settings(), "DISABLE_AUTH", False)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'matrix.db'}")
    session_local = async_sessionmaker(engine, expire_on_commit=False)
    repo_a, repo_b, ws_root, projects_data = _seed_workspace_and_projects(tmp_path)

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_local() as db:
            for uid in ("owner-a", "admin-a", "member-a", "viewer-a", "member-b", "outsider"):
                db.add(User(id=uid, email=f"{uid}@example.test", password_hash="x"))  # noqa: S106
            await db.flush()
            db.add(Organization(id="org-a", name="Org A", slug="org-a", owner_id="owner-a"))
            db.add(Organization(id="org-b", name="Org B", slug="org-b", owner_id="member-b"))
            await db.flush()
            for org_id, uid, role in (
                ("org-a", "owner-a", "owner"),
                ("org-a", "admin-a", "admin"),
                ("org-a", "member-a", "member"),
                ("org-a", "viewer-a", "viewer"),
                ("org-b", "member-b", "member"),
            ):
                db.add(OrgMember(org_id=org_id, user_id=uid, role=role))
            await db.commit()

    asyncio.run(_seed())

    monkeypatch.setenv("PFACTORY_WORKSPACE_ROOT", str(ws_root))
    monkeypatch.setattr(get_settings(), "PROJECTS_DATA_DIR", str(tmp_path))
    project_paths.save_projects(projects_data)
    monkeypatch.setattr(files_routes, "confine_to_project", lambda p: Path(p).resolve())
    monkeypatch.setattr(files_routes, "confine_to_workspace", lambda p: Path(p).resolve())
    monkeypatch.setattr(
        project_authz,
        "get_settings",
        lambda: SimpleNamespace(DISABLE_AUTH=False, RBAC_ENFORCE_TASK_ROUTES=True),
    )

    async def _noop_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(project_authz, "_audit_denial", _noop_audit)

    app = FastAPI()
    app.include_router(projects_routes.router, prefix="/api/projects")
    app.include_router(tasks_routes.router, prefix="/api/tasks")
    app.include_router(files_routes.router, prefix="/api/files")
    app.include_router(git_routes.router, prefix="/api/git")
    app.include_router(pfactory_tasks_routes.router, prefix="/api/pfactory/tasks")
    app.include_router(plan_pipeline_routes.router)
    app.include_router(plan_meta.router)
    app.include_router(mcp_stdio_router)

    async def _override_db() -> Any:
        async with session_local() as db:
            yield db

    app.dependency_overrides[get_db] = _override_db

    principals: dict[str, dict[str, Any]] = {
        "owner-a": {"id": "owner-a"},
        "admin-a": {"id": "admin-a"},
        "member-a": {"id": "member-a"},
        "viewer-a": {"id": "viewer-a"},
        "member-b": {"id": "member-b"},
        "outsider": {"id": "outsider"},
        "owner-a-mcp-read": {
            "id": "owner-a",
            "api_key_id": "k-read",
            "org_id": "org-a",
            "scopes": ("mcp:read",),
        },
        "viewer-a-project-write": {
            "id": "viewer-a",
            "api_key_id": "k-viewer",
            "org_id": "org-a",
            "scopes": ("project:write",),
        },
        "owner-a-task-write": {
            "id": "owner-a",
            "api_key_id": "k-write",
            "org_id": "org-a",
            "scopes": ("task:write",),
        },
        "owner-a-foreign-key": {
            "id": "owner-a",
            "api_key_id": "k-foreign",
            "org_id": "org-b",
            "scopes": ("api",),
        },
        "org-a-admin-key": {
            "id": None,
            "api_key_id": "k-admin",
            "org_id": "org-a",
            "scopes": ("admin",),
        },
        "org-a-service-key": {
            "id": None,
            "api_key_id": "k-service",
            "org_id": "org-a",
            "scopes": ("project:write",),
        },
        "org-a-service-read": {
            "id": None,
            "api_key_id": "k-service-read",
            "org_id": "org-a",
            "scopes": ("project:read",),
        },
        "legacy": {"id": "default", "is_service": True},
    }

    @app.middleware("http")
    async def _inject_user(request: Request, call_next: Any) -> Any:
        key = request.headers.get("X-Principal", "owner-a")
        request.state.user = principals.get(key)
        return await call_next(request)

    yield TestClient(app), repo_a, repo_b
    asyncio.run(engine.dispose())


def test_contract_matrix_roles_and_scope_ceiling(matrix_env: Any) -> None:
    client, _, _ = matrix_env

    # 1. Unknown project -> 404
    assert (
        client.get("/api/projects/unknown", headers={"X-Principal": "owner-a"}).status_code == 404
    )

    # 2. Non-member project -> 404 (identical to unknown project)
    assert client.get("/api/projects/proj-b", headers={"X-Principal": "owner-a"}).status_code == 404
    assert (
        client.get("/api/projects/proj-a", headers={"X-Principal": "outsider"}).status_code == 404
    )
    assert (
        client.get(
            "/api/projects/proj-a", headers={"X-Principal": "owner-a-foreign-key"}
        ).status_code
        == 404
    )

    # 3. viewer on viewer route -> 200; viewer on member route -> 403
    assert (
        client.get("/api/projects/proj-a", headers={"X-Principal": "viewer-a"}).status_code == 200
    )
    assert (
        client.post(
            "/api/projects/proj-a/initialize", headers={"X-Principal": "viewer-a"}
        ).status_code
        == 403
    )

    # 4. member on member route -> 200; member on admin route -> 403
    assert (
        client.post(
            "/api/projects/proj-a/initialize", headers={"X-Principal": "member-a"}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/api/projects/proj-a/settings",
            json={"disabledPlanSources": {"adapters": ["aws"], "connectors": []}},
            headers={"X-Principal": "member-a"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/projects/proj-a/settings",
            json={"mainBranch": "main"},
            headers={"X-Principal": "member-a"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/projects/proj-a/settings",
            json={"mainBranch": "main"},
            headers={"X-Principal": "admin-a"},
        ).status_code
        == 200
    )

    # 5. owner grant + mcp:read token scope -> effective viewer (200 on read, 403 on write)
    assert (
        client.get("/api/projects/proj-a", headers={"X-Principal": "owner-a-mcp-read"}).status_code
        == 200
    )
    assert (
        client.post(
            "/api/projects/proj-a/initialize", headers={"X-Principal": "owner-a-mcp-read"}
        ).status_code
        == 403
    )

    # 6. owner grant + task:write token scope -> effective member (200 on member, 403 on admin)
    assert (
        client.post(
            "/api/projects/proj-a/initialize", headers={"X-Principal": "owner-a-task-write"}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/api/projects/proj-a/settings",
            json={"mainBranch": "main"},
            headers={"X-Principal": "owner-a-task-write"},
        ).status_code
        == 403
    )


def test_filtered_lists_and_indirect_paths(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_a, repo_b = matrix_env

    # 1. Filtered GET /api/projects
    proj_a_list = client.get("/api/projects", headers={"X-Principal": "viewer-a"}).json()
    assert [p["id"] for p in proj_a_list] == ["proj-a"]
    proj_b_list = client.get("/api/projects", headers={"X-Principal": "member-b"}).json()
    assert [p["id"] for p in proj_b_list] == ["proj-b"]
    assert client.get("/api/projects", headers={"X-Principal": "outsider"}).json() == []

    # 2. Filtered GET /api/tasks
    tasks_a = client.get("/api/tasks", headers={"X-Principal": "viewer-a"}).json()["tasks"]
    assert {t["project_id"] for t in tasks_a} == {"proj-a"}
    assert client.get("/api/tasks", headers={"X-Principal": "outsider"}).json()["tasks"] == []

    # 3. Indirect path: /api/files/read
    file_a = str(repo_a / "README.md")
    file_b = str(repo_b / "README.md")
    assert (
        client.get(
            "/api/files/read", params={"path": file_a}, headers={"X-Principal": "viewer-a"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/files/read", params={"path": file_b}, headers={"X-Principal": "viewer-a"}
        ).status_code
        == 404
    )

    # 4. Indirect bare spec_id: /api/pfactory/tasks and /api/pfactory/tasks/{spec_id}
    pf_list = client.get("/api/pfactory/tasks", headers={"X-Principal": "viewer-a"}).json()
    assert [t["spec_id"] for t in pf_list["tasks"]] == ["spec-a"]
    assert (
        client.get("/api/pfactory/tasks/spec-a", headers={"X-Principal": "viewer-a"}).status_code
        == 200
    )
    assert (
        client.get("/api/pfactory/tasks/spec-b", headers={"X-Principal": "viewer-a"}).status_code
        == 404
    )
    assert (
        client.post(
            "/api/pfactory/tasks/spec-a/dismiss", headers={"X-Principal": "viewer-a"}
        ).status_code
        == 403
    )

    # 5. Plan sessions list filtering & session access: /api/plan/sessions
    s_a = SimpleNamespace(
        session_id="plan-a",
        repo="org-a/repo-a",
        project_id="proj-a",
        tenant_id=None,
        model_dump=lambda: {"session_id": "plan-a", "repo": "org-a/repo-a"},
        board_state=lambda: "ingested",
    )
    s_b = SimpleNamespace(
        session_id="plan-b",
        repo="org-b/repo-b",
        project_id="proj-b",
        tenant_id=None,
        model_dump=lambda: {"session_id": "plan-b", "repo": "org-b/repo-b"},
        board_state=lambda: "ingested",
    )
    s_mismatched = SimpleNamespace(
        session_id="plan-mismatched",
        repo="org-a/repo-a",
        project_id="proj-b",
        tenant_id=None,
        model_dump=lambda: {"session_id": "plan-mismatched"},
    )
    monkeypatch.setattr(plan_pipeline_routes, "plan_version", lambda _s: "v")  # fake sessions
    sessions_map = {"plan-a": s_a, "plan-b": s_b, "plan-mismatched": s_mismatched}

    class _FakePlanService:
        def org_stamps(self) -> dict[str, str]:
            return {"plan-a": "org-a", "plan-b": "org-b", "plan-mismatched": "org-a"}

        def session_org(
            self, session: Any, _resolve: Any, stamps: dict[str, str] | None = None
        ) -> str | None:
            return (stamps or self.org_stamps()).get(session.session_id)

        def list_sessions(self, *, keep: Any = None, **_kw: Any) -> list[dict[str, Any]]:
            return [s.model_dump() for s in sessions_map.values() if keep is None or keep(s)]

        def get(self, session_id: str) -> Any:
            if session_id not in sessions_map:
                raise PlanServiceError("not found")
            return sessions_map[session_id]

    monkeypatch.setattr(plan_pipeline_routes, "SERVICE", _FakePlanService())
    listed_plans = client.get("/api/plan/sessions", headers={"X-Principal": "viewer-a"}).json()
    assert [s["session_id"] for s in listed_plans["sessions"]] == ["plan-a"]
    assert (
        client.get("/api/plan/sessions/plan-a", headers={"X-Principal": "viewer-a"}).status_code
        == 200
    )
    assert (
        client.get("/api/plan/sessions/plan-b", headers={"X-Principal": "viewer-a"}).status_code
        == 404
    )


def _as_deployment_admin(monkeypatch: pytest.MonkeyPatch, module: Any) -> None:
    """Local paths need a deployment admin (test_private_settings_access.py)."""

    async def yes(*_args: Any) -> bool:
        return True

    monkeypatch.setattr(module, "is_deployment_admin", yes)


def test_project_registration_requires_member_and_rejects_foreign_overlap(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as_deployment_admin(monkeypatch, projects_routes)  # this test is about project membership
    client, repo_a, repo_b = matrix_env
    monkeypatch.setattr(projects_routes, "confine_to_workspace", lambda p: Path(p).resolve())
    fresh = repo_a.parent / "fresh"
    body = {"path": str(fresh)}
    for principal in ("viewer-a", "owner-a-mcp-read", "outsider"):
        response = client.post("/api/projects", json=body, headers={"X-Principal": principal})
        assert response.status_code == 403
    assert not fresh.exists()
    hidden = client.post(
        "/api/projects",
        json={"path": str(repo_b / "nested")},
        headers={"X-Principal": "member-a"},
    )
    assert hidden.status_code == 404
    assert not (repo_b / "nested").exists()
    created = client.post("/api/projects", json=body, headers={"X-Principal": "member-a"})
    assert created.status_code == 201
    nested = client.post(
        "/api/projects",
        json={"path": str(repo_a / "package")},
        headers={"X-Principal": "member-a"},
    )
    assert nested.status_code == 201
    listed = client.get(
        "/api/files/list",
        params={"path": str(repo_a)},
        headers={"X-Principal": "member-a"},
    )
    assert "package" in {entry["name"] for entry in listed.json()["entries"]}
    assert (
        client.get("/api/projects/proj-a", headers={"X-Principal": "org-a-service-key"}).status_code
        == 200
    )
    assert (
        client.get("/api/projects/proj-b", headers={"X-Principal": "org-a-service-key"}).status_code
        == 404
    )
    assert (
        client.get(
            "/api/projects/proj-a", headers={"X-Principal": "org-a-service-read"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/projects",
            json={"path": str(repo_a / "read-only")},
            headers={"X-Principal": "org-a-service-read"},
        ).status_code
        == 403
    )


def test_local_mode_can_register_nested_project_in_existing_checkout(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_a, _ = matrix_env
    local = SimpleNamespace(DISABLE_AUTH=True, RBAC_ENFORCE_TASK_ROUTES=True)
    monkeypatch.setattr(project_authz, "get_settings", lambda: local)
    monkeypatch.setattr(projects_routes, "get_settings", lambda: local)
    monkeypatch.setattr(projects_routes, "confine_to_workspace", lambda p: Path(p).resolve())
    response = client.post(
        "/api/projects",
        json={"path": str(repo_a / "local-package")},
        headers={"X-Principal": "legacy"},
    )
    assert response.status_code == 201
    listed = client.get(
        "/api/files/list",
        params={"path": str(repo_a)},
        headers={"X-Principal": "legacy"},
    )
    assert "local-package" in {entry["name"] for entry in listed.json()["entries"]}


def test_project_settings_redacted_for_viewer(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = matrix_env
    projects = project_paths.load_projects()
    projects["proj-a"]["settings"] = {"gitToken": "sample-sensitive-value", "mainBranch": "dev"}
    monkeypatch.setattr(project_paths, "load_projects", lambda: projects)
    monkeypatch.setattr(projects_routes, "load_projects", lambda: projects)
    viewer = client.get("/api/projects/proj-a", headers={"X-Principal": "viewer-a"})
    admin = client.get("/api/projects/proj-a", headers={"X-Principal": "admin-a"})
    assert viewer.status_code == admin.status_code == 200
    assert "gitToken" not in viewer.json()["settings"]
    assert admin.json()["settings"]["gitToken"] == "sample-sensitive-value"


def test_project_env_redacts_credentials_for_viewer(matrix_env: Any) -> None:
    client, repo_a, _ = matrix_env
    env = repo_a / ".pfactory" / ".env"
    env.write_text("GIT_TOKEN=sample-sensitive-value\nOPENAI_API_KEY=sample-sensitive-value\n")
    viewer = client.get("/api/projects/proj-a/env", headers={"X-Principal": "viewer-a"})
    admin = client.get("/api/projects/proj-a/env", headers={"X-Principal": "admin-a"})
    assert viewer.status_code == admin.status_code == 200
    assert "gitToken" not in viewer.json()["data"]
    assert "openaiApiKey" not in viewer.json()["data"]["graphitiProviderConfig"]
    assert admin.json()["data"]["gitToken"] == "sample-sensitive-value"


def test_project_update_hides_foreign_path_before_existence(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as_deployment_admin(monkeypatch, projects_routes)  # this test is about project membership
    client, _, repo_b = matrix_env
    monkeypatch.setattr(projects_routes, "confine_to_workspace", lambda p: Path(p).resolve())
    for path in (repo_b / "present", repo_b / "missing"):
        response = client.put(
            "/api/projects/proj-a",
            json={"path": str(path)},
            headers={"X-Principal": "admin-a"},
        )
        assert (response.status_code, response.json()) == (404, {"detail": "Project not found"})


@pytest.mark.parametrize(
    ("git_url", "settings"),
    [
        ("https://github.com/team/private.git", {"gitProvider": "github"}),
        (
            "https://gitlab.example/team/private.git",
            {
                "gitProvider": "gitlab",
                "gitBaseUrl": "https://gitlab.example",
            },
        ),
    ],
)
def test_clone_rejects_foreign_repo_identity_before_git(
    matrix_env: Any,
    monkeypatch: pytest.MonkeyPatch,
    git_url: str,
    settings: dict[str, str],
) -> None:
    client, _, _ = matrix_env
    projects = project_paths.load_projects()
    projects["repo-only"] = {
        "path": "",
        "repo": "team/private",
        "org_id": "org-b",
        "settings": settings,
    }
    monkeypatch.setattr(projects_routes, "load_projects", lambda: projects)

    async def must_not_clone(**_kw: Any) -> None:
        pytest.fail("clone reached before authorization")

    monkeypatch.setattr(projects_routes, "clone_or_update", must_not_clone)
    response = client.post(
        "/api/projects",
        json={"git_url": git_url},
        headers={"X-Principal": "member-a"},
    )
    assert (response.status_code, response.json()) == (404, {"detail": "Project not found"})


def test_file_routes_hide_nested_project_and_env(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_a, _ = matrix_env
    nested = repo_a / "nested"
    nested.mkdir()
    (nested / "private.txt").write_text("private", encoding="utf-8")
    (repo_a / ".env").write_text("FAKE_VALUE=sample", encoding="utf-8")
    projects = project_paths.load_projects()
    projects["nested"] = {"path": str(nested), "org_id": "org-b"}
    monkeypatch.setattr(project_paths, "load_projects", lambda: projects)
    listed = client.get(
        "/api/files/list",
        params={"path": str(repo_a), "show_hidden": "true"},
        headers={"X-Principal": "viewer-a"},
    )
    assert listed.status_code == 200
    assert {entry["name"] for entry in listed.json()["entries"]}.isdisjoint({"nested", ".env"})
    hidden = client.get(
        "/api/files/serve",
        params={"root": str(repo_a), "path": str(nested / "private.txt")},
        headers={"X-Principal": "viewer-a"},
    )
    assert hidden.status_code == 404
    secret = client.get(
        "/api/files/read",
        params={"path": str(repo_a / ".env")},
        headers={"X-Principal": "viewer-a"},
    )
    assert secret.status_code == 404


def test_spec_merge_rejects_foreign_repo_dir(matrix_env: Any, tmp_path: Path) -> None:
    client, _, repo_b = matrix_env
    spec_dir = tmp_path / "pf_workspaces" / "workspaces" / "proj-a" / "specs" / "spec-a"
    (spec_dir / "findings").mkdir()
    (spec_dir / "tests").mkdir()
    (spec_dir / "tests" / "test_demo.py").write_text("assert True\n", encoding="utf-8")
    (spec_dir / "findings" / "verdicts.json").write_text(
        '{"verdicts":[{"verdict":"accept","test_file":"tests/test_demo.py"}]}',
        encoding="utf-8",
    )
    response = client.post(
        "/api/pfactory/tasks/spec-a/merge",
        json={"repo_dir": str(repo_b), "target_branch": "main"},
        headers={"X-Principal": "owner-a"},
    )
    assert response.status_code == 404


def test_spec_merge_authorized_route_offloads_writer(
    matrix_env: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_a, _ = matrix_env
    spec_dir = tmp_path / "pf_workspaces" / "workspaces" / "proj-a" / "specs" / "spec-a"
    (spec_dir / "findings").mkdir()
    (spec_dir / "tests").mkdir()
    (spec_dir / "tests" / "test_demo.py").write_text("assert True\n")
    (spec_dir / "findings" / "verdicts.json").write_text(
        '{"verdicts":[{"verdict":"accept","test_file":"tests/test_demo.py"}]}'
    )
    seen: list[str] = []

    def writer(_request: Any, *, dry_run: bool) -> Any:
        seen.append(threading.current_thread().name)
        return SimpleNamespace(
            ok=True, dry_run=dry_run, committed_paths=(), commit_sha="", argv_log=(), error=None
        )

    monkeypatch.setattr(git_writer, "write_tests_to_branch", writer)
    response = client.post(
        "/api/pfactory/tasks/spec-a/merge",
        json={"repo_dir": str(repo_a), "target_branch": "main"},
        headers={"X-Principal": "member-a"},
    )
    assert response.status_code == 200
    assert seen and seen[0].startswith("asyncio_")


def test_plan_intake_hides_foreign_and_unknown_repo_equally(matrix_env: Any) -> None:
    client, _, _ = matrix_env
    responses = [
        client.post(
            "/api/plan/sessions/ingest-text",
            json={"text": "sample", "repo": repo},
            headers={"X-Principal": "member-a"},
        )
        for repo in ("org-b/repo-b", "unknown/new")
    ]
    assert (responses[0].status_code, responses[0].json()) == (404, {"detail": "Project not found"})
    assert responses[1].status_code == 400  # Intake reached content validation.


def test_emit_binds_canonical_repo_and_allows_unbound_legacy_session(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = matrix_env
    session = SimpleNamespace(
        project_id=None,
        repo="github:org-a/repo-a",
        tenant_id=None,
        model_dump=lambda: {"session_id": "plan-one"},
        board_state=lambda: "approved",
    )
    emitted: list[str | None] = []

    class Service:
        def get(self, _id: str) -> Any:
            return session

        def emit(self, _id: str, **_kw: Any) -> Any:
            emitted.append(_kw["repo"])
            return session

        def emit_contract(self, _id: str, **_kw: Any) -> Any:
            return session

    async def no_docs(*_args: Any) -> None:
        return None

    monkeypatch.setattr(plan_pipeline_routes, "plan_version", lambda _s: "v")  # fake sessions
    monkeypatch.setattr(plan_pipeline_routes, "SERVICE", Service())
    monkeypatch.setattr(plan_pipeline_routes, "_session_org", lambda *_a: "org-a")
    monkeypatch.setattr(plan_pipeline_routes, "_load_docs_connections", no_docs)
    route = "/api/plan/sessions/plan-one"
    assert (
        client.post(
            f"{route}/emit",
            json={"repo": "org-a/repo-a"},
            headers={"X-Principal": "member-a"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"{route}/emit",
            json={"repo": "https://github.com/org-a/repo-a.git"},
            headers={"X-Principal": "member-a"},
        ).status_code
        == 200
    )
    assert emitted[-1] == "org-a/repo-a"
    session.repo = None
    assert (
        client.post(
            f"{route}/emit",
            json={"repo": "org-a/repo-a"},
            headers={"X-Principal": "legacy"},
        ).status_code
        == 200
    )
    session.project_id = "proj-a"
    assert (
        client.post(
            f"{route}/emit-contract",
            json={"repo": "org-b/repo-b", "project_id": "proj-a"},
            headers={"X-Principal": "legacy"},
        ).status_code
        == 404
    )
    session.project_id = None
    session.repo = "org-a/repo-a"
    assert (
        client.post(
            f"{route}/emit-contract",
            json={"project_id": "proj-b"},
            headers={"X-Principal": "legacy"},
        ).status_code
        == 404
    )


@pytest.mark.parametrize("repo", ["group/proj", "gitlab:group/proj"])
def test_from_issue_accepts_gitlab_repo_on_configured_host(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    client, _, _ = matrix_env
    projects = project_paths.load_projects()
    projects["proj-a"]["repo"] = "group/proj"
    projects["proj-a"]["settings"] = {
        "gitProvider": "gitlab",
        "gitBaseUrl": "https://gitlab.example",
    }
    monkeypatch.setattr(project_paths, "load_projects", lambda: projects)
    monkeypatch.setattr(projects_routes, "load_projects", lambda: projects)
    response = client.post(
        "/api/plan/sessions/from-issue",
        json={
            "provider": "gitlab",
            "repo": repo,
            "issue_number": 7,
            "title": "Issue",
            "body": "# Issue\n## Acceptance Criteria\n- Works\n",
            "auto_start_stage": False,
        },
        headers={"X-Principal": "member-a"},
    )
    assert response.status_code == 200, response.json()

    mismatch = client.post(
        "/api/plan/sessions/from-issue",
        json={
            "provider": "github",
            "repo": "https://gitlab.example/group/proj",
            "issue_number": 8,
            "body": "# Issue\n## Acceptance Criteria\n- Works\n",
            "auto_start_stage": False,
        },
        headers={"X-Principal": "member-a"},
    )
    assert mismatch.status_code == 400


def test_git_init_unregistered_path_requires_org_member(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_a, _ = matrix_env
    monkeypatch.setenv("PROJECT_WORKSPACE_ROOT", str(repo_a.parent))
    unregistered = repo_a.parent / "unregistered"
    unregistered.mkdir()
    response = client.post(
        "/api/git/init",
        json={"path": str(unregistered)},
        headers={"X-Principal": "viewer-a"},
    )
    assert response.status_code == 403
    assert not (unregistered / ".git").exists()


def test_git_init_rejects_foreign_checkout_before_git(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_a, repo_b = matrix_env
    monkeypatch.setenv("PROJECT_WORKSPACE_ROOT", str(repo_a.parent))
    monkeypatch.setattr(git_routes, "load_projects", project_paths.load_projects)

    def must_not_run(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("git reached before authorization")

    monkeypatch.setattr(git_routes, "run_git_command", must_not_run)
    for path in (repo_b / "nested", repo_a.parent):
        response = client.post(
            "/api/git/init",
            json={"path": str(path)},
            headers={"X-Principal": "member-a"},
        )
        assert (response.status_code, response.json()) == (404, {"detail": "Project not found"})


def test_git_init_offloads_git_for_org_member(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _as_deployment_admin(monkeypatch, git_routes)  # this test is about project membership
    client, repo_a, _ = matrix_env
    unregistered = repo_a.parent / "new-checkout"
    unregistered.mkdir()
    monkeypatch.setenv("PROJECT_WORKSPACE_ROOT", str(repo_a.parent))
    monkeypatch.setattr(git_routes, "load_projects", project_paths.load_projects)
    threads: list[str] = []

    def git_command(_args: Any, _path: Any) -> dict[str, Any]:
        threads.append(threading.current_thread().name)
        return {"success": True}

    monkeypatch.setattr(git_routes, "run_git_command", git_command)
    response = client.post(
        "/api/git/init",
        json={"path": str(unregistered)},
        headers={"X-Principal": "member-a"},
    )
    assert response.status_code == 200
    assert len(threads) == 3 and all(name.startswith("asyncio_") for name in threads)


def test_scan_and_discover_hide_foreign_and_missing_roots(
    matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, repo_b = matrix_env
    monkeypatch.setattr(projects_routes, "confine_to_workspace", lambda p: Path(p).resolve())
    missing = repo_b.parent / "missing"
    for path in (repo_b, missing):
        scan = client.post(
            "/api/projects/scan",
            json={"basePath": str(path)},
            headers={"X-Principal": "member-a"},
        )
        discover = client.get(
            "/api/files/discover",
            params={"base_path": str(path)},
            headers={"X-Principal": "member-a"},
        )
        assert (scan.status_code, scan.json()) == (404, {"detail": "Project not found"})
        assert (discover.status_code, discover.json()) == (404, {"detail": "Project not found"})


def test_terminal_launcher_needs_project_admin(matrix_env: Any) -> None:
    client, repo_a, _ = matrix_env
    response = client.post(
        "/api/tasks/worktree/open-in-terminal",
        json={"worktreePath": str(repo_a), "terminal": "ghostty"},
        headers={"X-Principal": "member-a"},
    )
    assert response.status_code == 403


def test_insights_task_creation_passes_authorized_principal(matrix_env: Any) -> None:
    client, _, _ = matrix_env
    response = client.post(
        "/api/projects/proj-a/insights/create-task",
        json={"title": "New task", "description": "Do the work"},
        headers={"X-Principal": "member-a"},
    )
    assert response.status_code == 200
    assert response.json()["success"] is True


def test_legacy_shared_token_full_access_toggle(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    settings = SimpleNamespace(
        DISABLE_AUTH=False,
        API_TOKEN="legacy-shared-secret",  # noqa: S106
        LEGACY_SHARED_TOKEN_FULL_ACCESS=True,
    )
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "_try_decode_jwt", lambda _t: None)

    app = FastAPI()
    app.add_middleware(auth.TokenAuthMiddleware)

    @app.get("/api/probe")
    async def _probe(request: Request) -> dict[str, Any]:
        user = getattr(request.state, "user", None)
        return {"is_service": bool(user and user.get("is_service"))}

    client = TestClient(app)
    headers = {"Authorization": "Bearer legacy-shared-secret"}

    # True -> warns and grants is_service=True full access
    resp = client.get("/api/probe", headers=headers)
    assert resp.status_code == 200
    assert resp.json() == {"is_service": True}
    assert "DEPRECATED: legacy shared token used" in caplog.text

    # False -> rejects legacy shared token with 401
    settings.LEGACY_SHARED_TOKEN_FULL_ACCESS = False
    resp_rejected = client.get("/api/probe", headers=headers)
    assert resp_rejected.status_code == 401


# The only fitting guard of these routes reads the raw request, so the walk above
# credits it by declaration; the refusal itself is proven here.
@pytest.mark.parametrize(
    ("url", "body"),
    [
        ("/api/tasks", {"project_id": "proj-a", "title": "t", "description": "d"}),
        ("/api/projects", {"path": "unused"}),
        ("/api/mcp-stdio/projects", {"path": "unused"}),
    ],
)
def test_raw_request_guard_refuses_viewer(
    url: str, body: dict[str, str], matrix_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = matrix_env

    async def authenticate(_header: str) -> AuthenticatedKey:
        return AuthenticatedKey(
            key_id="k-viewer",
            user_id="viewer-a",
            org_id="org-a",
            scopes=frozenset({"project:write"}),
        )

    async def reached_handler(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("the dependency let the viewer through to the handler")

    monkeypatch.setattr(mcp_remote_auth, "authenticate", authenticate)
    # create_task repeats the check with the same reply; only the dependency may refuse.
    monkeypatch.setattr(tasks_routes, "require_project_role", reached_handler)
    response = client.post(
        url,
        json=body,
        headers={"X-Principal": "viewer-a-project-write", "Authorization": "Bearer acw_test"},
    )

    assert response.status_code == 403, response.text
    # The checker's own words: a later check in the handler also answers 403.
    assert response.json()["detail"] == "Requires member role on project"
