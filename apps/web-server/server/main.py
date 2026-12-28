"""
PFactory Web Server - FastAPI Application.

Main entry point for the web server that provides:
- REST API for project/task management
- WebSocket endpoints for real-time streaming
- Static file serving for the React SPA
"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import ModuleType
from typing import cast

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.status import HTTP_404_NOT_FOUND
from starlette.types import Receive, Scope, Send

from . import env_bootstrap  # noqa: F401  — loads .env into os.environ first
from .auth import TokenAuthMiddleware
from .config import get_settings
from .crypto.kms import enforce_kms_safety
from .database.engine import async_session_factory, init_db
from .database.models import Organization
from .fs_guard import RequestFsGuard
from .logging_config import setup_logging
from .routes import (
    api_keys,
    audit,
    auth_routes,
    auto_fix,
    capabilities,
    cli_accounts as cli_accounts_routes,
    cloud,
    context,
    docs_targets,
    email,
    execution,
    files,
    git,
    git_credentials,
    github,
    llm_endpoints as llm_endpoints_routes,
    logs as logs_routes,
    mcp,
    mcp_rpc,
    notifications,
    organizations,
    projects,
    provider_runtimes,
    search,
    settings as settings_routes,
    skills,
    target_credentials,
    tasks,
    terminal,
    visual_inspection,
    well_known,
)
from .routes.project_authz import resolve_default_org_id
from .services import project_paths
from .services.plan_sources import resolve_disabled_sources
from .services.skills_service import init_skills_service
from .websockets import (
    events as events_ws,
    logs as logs_ws,
    progress as progress_ws,
    terminal as terminal_ws,
)

# v3.0.2 — logging is configured INSIDE create_app() (was at module
# level until v3.0.1). Module-level setup_logging() was an import-
# side-effect that clobbered pytest's caplog handler whenever this
# module was imported during a test session, breaking ~7 unrelated
# stdlib-logging tests. Importing is still not side-effect free:
# ``app = create_app()`` below runs at import, logging setup included.
logger = logging.getLogger(__name__)


def _stamp_legacy_projects(org_id: str | None, has_default_org: bool) -> None:
    """Repair the file registry once, serialized across startup replicas."""
    path = project_paths.get_projects_file()
    with project_paths.locked_projects_file(path):
        if not path.exists():
            return
        try:
            projects = json.loads(path.read_text())
            if not isinstance(projects, dict) or any(
                not isinstance(project, dict) for project in projects.values()
            ):
                raise ValueError("project registry must contain project objects")
        except (OSError, UnicodeError, ValueError) as exc:
            logger.error("project.org_backfill_invalid_registry error=%s", type(exc).__name__)
            return
        unstamped = [
            pid
            for pid, project in projects.items()
            if not project.get("org_id")
            or (project.get("org_id") == "default" and not has_default_org)
        ]
        if not org_id:
            for pid in unstamped:
                logger.warning("project.org_unassigned project_id=%s", pid)
            return
        if not unstamped:
            return
        for pid in unstamped:
            projects[pid]["org_id"] = org_id
        project_paths.write_project_registry(path, projects)
        for pid in unstamped:
            logger.info("project.org_backfilled project_id=%s org_id=%s", pid, org_id)


async def backfill_project_orgs() -> None:
    if not project_paths.get_projects_file().exists():
        return
    try:
        async with async_session_factory() as db:
            org_id = await resolve_default_org_id(db)
            has_default_org = (
                await db.execute(select(Organization.id).where(Organization.id == "default"))
            ).scalar_one_or_none() is not None
    except (SQLAlchemyError, RuntimeError) as exc:
        logger.warning("project.org_backfill_db_unavailable error=%s", type(exc).__name__)
        return
    await asyncio.to_thread(_stamp_legacy_projects, org_id, has_default_org)


# Every top-level server prefix in create_app() (MCP/OAuth clients probe /mcp and /.well-known).
_NO_SPA_FALLBACK = (
    "/api",
    "/ws",
    "/mcp",
    "/.well-known",
    "/metrics",
    "/assets",
    "/openapi.json",
    "/docs",
    "/redoc",
)


def _wants_spa_shell(path: str) -> bool:
    """True when a 404 under the catch-all mount should serve ``index.html``.

    The SPA owns its client-side routes. Before #1108, a direct GET returned
    FastAPI's JSON 404, so a task link could not be shared, bookmarked, or
    reloaded. A path is a client route when it is not a server-owned prefix
    and its last segment carries no file extension.
    """
    if any(path == p or path.startswith(f"{p}/") for p in _NO_SPA_FALLBACK):
        return False
    return "." not in path.rsplit("/", 1)[-1]


class SPAStaticFiles(StaticFiles):
    """Serve SPA assets and client routes with the existing cache policy.

    The shell must revalidate so browsers do not keep running an old bundle
    after an upgrade (SSO fix); hashed assets may be cached indefinitely.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1000})
            return
        await super().__call__(scope, receive, send)

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != HTTP_404_NOT_FOUND or not _wants_spa_shell(
                scope.get("path") or ""
            ):
                raise
            response = await super().get_response("index.html", scope)
        content_type = response.headers.get("content-type", "")
        if content_type.startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        elif "/assets/" in (scope.get("path") or ""):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


async def _start_ws_relay() -> ModuleType:
    """Start the cross-pod WebSocket relay (#804); return the module for shutdown."""
    # The lifespan calls this only after the schema has settled. Failure to
    # start must not be fatal: a pod that cannot reach Postgres for
    # LISTEN/NOTIFY still has to serve HTTP and deliver events to its own
    # directly-connected clients.
    from .websockets import relay  # noqa: PLC0415
    from .websockets._dispatch import dispatch as relay_dispatch  # noqa: PLC0415

    try:
        await relay.start_listener(relay_dispatch)
    except Exception:  # noqa: BLE001 — relay is best-effort, the server must still boot (#804)
        logger.warning("WebSocket relay failed to start; running without cross-pod fan-out")
    else:
        if relay._listener_task is None:
            logger.info("WebSocket relay inert (no DATABASE_URL)")
        else:
            # `is_connected()` (not `_listener_task is not None`, which is
            # true whether connected or still retrying) is the honest answer
            # here (#804 fix 7) — and the honest answer, checked this early,
            # is very likely still False: `start_listener` only SCHEDULES the
            # connect, it doesn't wait for it (#804 fix 8's no-op window).
            # That isn't a bug in this log line, it's what's true at this
            # instant; an operator debugging "events aren't arriving on pod
            # B" should call `relay.is_connected()` again later, not read
            # this one boot-time line as a health check.
            logger.info(
                "WebSocket relay listener scheduled; connected=%s so far "
                "(connect races startup, so False here is normal)",
                relay.is_connected(),
            )
    return relay


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: PLR0915 - startup and shutdown own the background tasks
    """Application lifespan handler for startup/shutdown."""
    # Every serving process (also a uvicorn reload worker): same-uid agents must not read
    # our secrets via /proc/<pid>/environ. Fails closed (Factory#3737).
    from core.process_hardening import require_non_dumpable  # noqa: PLC0415

    require_non_dumpable()
    settings = get_settings()

    # Startup
    logger.info("Starting PFactory Web Server...")
    logger.info(f"Backend path: {settings.BACKEND_PATH}")
    logger.info(f"Projects data dir: {settings.PROJECTS_DATA_DIR}")

    # Ensure data directory exists
    Path(settings.PROJECTS_DATA_DIR).mkdir(parents=True, exist_ok=True)

    # Auto-configure autoBuildPath if the backend directory exists
    # (enables project initialization without manual settings configuration)
    backend_path = Path(settings.BACKEND_PATH)
    if backend_path.exists():
        from .routes.settings import load_app_settings, save_app_settings

        app_settings = load_app_settings()
        if not app_settings.autoBuildPath:
            app_settings.autoBuildPath = str(backend_path)
            save_app_settings(app_settings)
            logger.info(f"Auto-configured autoBuildPath: {backend_path}")

    # Initialize database (creates tables if needed)
    await init_db()
    await backfill_project_orgs()

    # #774: SERVICE was built when the routes were imported, before the
    # migrations above; give it the shared session store now, in this boot.
    from plan.service import SERVICE, PlanService, attach_stores_after_migrations  # noqa: PLC0415

    await asyncio.to_thread(attach_stores_after_migrations)
    cast(PlanService, SERVICE).set_disabled_sources_resolver(resolve_disabled_sources)

    relay = await _start_ws_relay()

    # Initialize skills service singleton once at startup
    init_skills_service()
    logger.info("SkillsService initialized")

    # Liveness watchdog driver (#95): periodically flag silent stages as
    # `stalled`. OFF by default; opt in with APP_LIVENESS_SWEEP_ENABLED.
    app.state.liveness_sweep_task = None
    if settings.LIVENESS_SWEEP_ENABLED:
        from .background.liveness_sweep import liveness_sweep_loop

        app.state.liveness_sweep_task = asyncio.create_task(
            liveness_sweep_loop(
                settings.LIVENESS_SWEEP_INTERVAL_SECONDS,
                settings.LIVENESS_SWEEP_DEADLINE_SECONDS,
            )
        )
        logger.info(
            "Liveness sweep enabled (every %ss, deadline %ss)",
            settings.LIVENESS_SWEEP_INTERVAL_SECONDS,
            settings.LIVENESS_SWEEP_DEADLINE_SECONDS,
        )

    # RFC-0024: runtime invariants. Companions register on import; the timer
    # runs the non-critical checks (critical ones back /api/ready).
    from factory_invariants import registry as invariant_registry  # noqa: PLC0415

    from .background.invariants import invariant_loop, load_companions  # noqa: PLC0415

    load_companions()
    app.state.invariant_task = None
    if invariant_registry.enabled:
        app.state.invariant_task = asyncio.create_task(
            invariant_loop(settings.INVARIANTS_PERIOD_SECONDS)
        )
        logger.info("Invariant timer enabled (every %ss)", settings.INVARIANTS_PERIOD_SECONDS)

    app.state.stale_ingest_sweep_task = None
    if settings.STALE_INGEST_TTL_HOURS > 0:
        from .background.stale_ingest_sweep import stale_ingest_sweep_loop  # noqa: PLC0415

        app.state.stale_ingest_sweep_task = asyncio.create_task(
            stale_ingest_sweep_loop(settings.STALE_INGEST_TTL_HOURS * 3600)
        )
        logger.info("Stale ingest sweep enabled (TTL %sh)", settings.STALE_INGEST_TTL_HOURS)

    app.state.stage_poller_task = None
    if settings.ISSUE_STAGES_ENABLED and settings.STAGE_POLLER_ENABLED:
        from .background.stage_poller import stage_poller_loop  # noqa: PLC0415

        app.state.stage_poller_task = asyncio.create_task(
            stage_poller_loop(settings.STAGE_POLLER_INTERVAL_SECONDS)
        )
        logger.info(
            "Stage poller enabled (every %ss)",
            settings.STAGE_POLLER_INTERVAL_SECONDS,
        )

    from .background.delegation_follow import following  # noqa: PLC0415

    async with following(settings.DELEGATION_FOLLOW_INTERVAL_MINUTES) as follow_task:
        app.state.delegation_follow_task = follow_task
        yield

    # Shutdown
    await relay.stop_listener()
    stage_poller_task = getattr(app.state, "stage_poller_task", None)
    if stage_poller_task is not None:
        stage_poller_task.cancel()
        with suppress(asyncio.CancelledError):
            await stage_poller_task

    invariant_task = getattr(app.state, "invariant_task", None)
    if invariant_task is not None:
        invariant_task.cancel()
        with suppress(asyncio.CancelledError):
            await invariant_task

    stale_ingest_sweep_task = getattr(app.state, "stale_ingest_sweep_task", None)
    if stale_ingest_sweep_task is not None:
        stale_ingest_sweep_task.cancel()
        with suppress(asyncio.CancelledError):
            await stale_ingest_sweep_task

    sweep_task = getattr(app.state, "liveness_sweep_task", None)
    if sweep_task is not None:
        sweep_task.cancel()
        try:
            await sweep_task
        except asyncio.CancelledError:
            pass

    logger.info("Shutting down PFactory Web Server...")


def _read_app_version() -> str:
    """Return the canonical package version.

    Reads ``apps/backend/__init__.py``'s ``__version__`` — that's the
    file bump-version.js updates on every release. We deliberately
    don't ``from apps.backend import __version__`` because the
    web-server's PYTHONPATH doesn't reliably include the repo root in
    every install layout (especially the container image). Reading
    the file via a relative path keeps it robust.
    """
    import re
    from pathlib import Path

    backend_init = Path(__file__).resolve().parents[2] / "backend" / "__init__.py"
    try:
        content = backend_init.read_text(encoding="utf-8")
        match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', content)
        if match:
            return match.group(1)
    except OSError:
        pass
    return "0.0.0-unknown"


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    # #774: before any route import builds SERVICE, which predates the boot
    # migrations; the replica guard runs after them, in the lifespan hook.
    # `plan` resolves via the sys.path entry routes.mcp_rpc adds on import.
    from plan.service import defer_replica_guard  # noqa: PLC0415

    defer_replica_guard()

    settings = get_settings()

    # v3.0.2 — stdlib logging configured here (was module-level
    # in v3.0.0/v3.0.1; see note at the top of this file).
    setup_logging(log_level="DEBUG" if settings.DEBUG else "INFO")

    # Epic #26 P6 (wired in v3.0.2) — structlog JSON-to-stdout logging.
    # Configured here so every log line emitted during create_app() +
    # lifespan startup is JSON-formatted from the very first event.
    # Idempotent: re-calling overrides the processor chain wholesale.
    from .observability import configure_structlog

    configure_structlog(level="DEBUG" if settings.DEBUG else "INFO")

    # Version comes from apps/backend/__init__.py — the canonical source
    # of truth that bump-version.js updates on every release. Reading it
    # at runtime avoids the v3.0.0/v3.0.1 drift where main.py's
    # hardcoded "1.0.0" lagged behind the actual package version.
    _app_version = _read_app_version()

    app = FastAPI(
        title="PFactory Web API",
        description="Web API for PFactory — self-hosted AI task management + agent orchestration",
        version=_app_version,
        lifespan=lifespan,
        docs_url="/docs" if settings.DEBUG else None,
        redoc_url="/redoc" if settings.DEBUG else None,
    )

    # Add CORS middleware.
    # CORS guard (issue #128): a wildcard origin ("*") combined with
    # allow_credentials=True is forbidden by the CORS spec and is a credential-
    # leak footgun — browsers ignore the combination, but a permissive server
    # config should never advertise it. Strip any wildcard from the configured
    # origins before enabling credentialed CORS.
    cors_origins = [o for o in settings.CORS_ORIGINS if o != "*"]
    if cors_origins != list(settings.CORS_ORIGINS):
        logger.warning(
            "Stripped wildcard ('*') CORS origin: it is incompatible with "
            "allow_credentials=True (issue #128). Configure explicit origins "
            "via APP_CORS_ORIGINS."
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Add token auth middleware
    app.add_middleware(TokenAuthMiddleware)

    # Epic #26 P3 — SessionMiddleware powers authlib's PKCE-verifier +
    # state round-trip between /api/auth/oidc/login and /callback. The
    # secret is the JWT secret (already a strong process secret).
    # Cookie is scoped to the OIDC routes via SameSite=Lax + HTTP-only.
    from starlette.middleware.sessions import SessionMiddleware

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.JWT_SECRET,
        session_cookie="aif_oidc_session",
        max_age=600,  # 10 min — enough to complete the OIDC redirect dance
        same_site="lax",
        https_only=False,  # operator's reverse-proxy adds Secure
    )

    # Epic #26 P6 (wired in v3.0.2) — CorrelationIdMiddleware. Added
    # LAST so it's the outermost layer: it sets the X-Request-ID
    # contextvar BEFORE TokenAuth runs (so 401-rejected requests still
    # carry the ID in their response, which auditors rely on to trace
    # failed auth attempts).
    from .observability import CorrelationIdMiddleware, install_httpx_propagation

    app.add_middleware(CorrelationIdMiddleware)
    # outermost: every request's file access stays inside its project
    app.add_middleware(RequestFsGuard)
    # Patch httpx clients to forward the correlation ID on outbound
    # calls. Idempotent.
    install_httpx_propagation()

    # Auth routes (prefix defined in router: /api/auth)
    app.include_router(auth_routes.router)

    # Epic #26 P3 — OIDC SSO routes (prefix defined in router: /api/auth/oidc).
    # Endpoints return 404 when APP_OIDC_ENABLED isn't set, so this is a
    # no-op for installations that haven't configured an IdP.
    from .routes import oidc_routes

    app.include_router(oidc_routes.router)

    # Organization routes (prefix defined in router: /api/orgs)
    app.include_router(organizations.router)

    # API key management (prefix defined in router: /api/keys)
    app.include_router(api_keys.router)

    # Git credentials for portal-managed clone auth (epic #82 PR-C)
    app.include_router(git_credentials.router)

    # Test-target credentials for "log in then test" (#107)
    app.include_router(target_credentials.router)

    # Provider runtime version manager (#121)
    app.include_router(provider_runtimes.router)
    app.include_router(cloud.router)
    app.include_router(visual_inspection.router)

    # Audit log routes (prefix defined in router: /api/orgs)
    app.include_router(audit.router)

    # Epic #26 P5.3 — /api/audit/export streaming + P5.5 GDPR erasure.
    app.include_router(audit.export_router)
    from .routes import gdpr as gdpr_routes

    app.include_router(gdpr_routes.router)

    # Notification routes (prefix defined in router: /api/notifications)
    app.include_router(notifications.router)

    # Include API routers
    app.include_router(projects.router, prefix="/api/projects", tags=["Projects"])
    # Execution routes also under /api/tasks for frontend compatibility.
    # Order matters (#825): mounted after tasks.router, its GET /{task_id}
    # caught GET /running. Starlette takes the first full match.
    app.include_router(execution.router, prefix="/api/tasks", tags=["Task Execution"])
    app.include_router(tasks.router, prefix="/api/tasks", tags=["Tasks"])
    # PFactory portal endpoints (Task 9 / #10) — read-only over the
    # PFactory workspace filesystem at ~/.pfactory/workspaces/.
    from .routes import pfactory_tasks as pfactory_tasks_routes

    app.include_router(
        pfactory_tasks_routes.router,
        prefix="/api/pfactory/tasks",
        tags=["PFactory Tasks"],
    )

    # Plan Factory — intake channels + the planning pipeline (issues #4, #20).
    from .routes import (
        contract_events as contract_events_routes,
        plan_intake as plan_intake_routes,
        plan_meta as plan_meta_routes,
        plan_pipeline as plan_pipeline_routes,
    )

    app.include_router(plan_intake_routes.router)
    app.include_router(plan_pipeline_routes.router)
    app.include_router(plan_meta_routes.router)

    from plan.service import SessionStoreError  # noqa: PLC0415

    @app.exception_handler(SessionStoreError)
    async def _session_store_failed(_request: Request, exc: SessionStoreError) -> JSONResponse:
        # #1246: the plan was not saved; no route turns this into a 4xx.
        return JSONResponse(status_code=503, content={"detail": exc.client_message})

    # Inbound RFC-0001 completion events from AIFactory/TFactory (#65 child 9).
    app.include_router(contract_events_routes.router)

    app.include_router(settings_routes.router, prefix="/api/settings", tags=["Settings"])
    app.include_router(cli_accounts_routes.router, prefix="/api/settings", tags=["CLI Accounts"])
    app.include_router(llm_endpoints_routes.router)
    app.include_router(docs_targets.router)
    app.include_router(files.router, prefix="/api/files", tags=["Files"])
    app.include_router(terminal.router, prefix="/api/terminals", tags=["Terminals"])

    # Email OAuth + account management routes (prefix defined in router: /api/email)
    app.include_router(email.router)

    # GitHub routes
    app.include_router(github.router, prefix="/api/github", tags=["GitHub"])

    # Capability discovery (Epic #44 R2) — always mounted; the frontend
    # consults this on load to know whether to render the Live Agent
    # Console tab.  The router already declares its own prefix.
    app.include_router(capabilities.router, tags=["Capabilities"])

    # RFC-0019 section 3.4 — public agent-skills manifest at
    # /.well-known/agent-skills/index.json. Unauthenticated (see the
    # TokenAuthMiddleware PUBLIC_PATHS entry): agents enumerate the fleet's
    # capabilities before they hold a token. Must be included BEFORE the
    # SPAStaticFiles mount at "/" below, which otherwise swallows the path.
    app.include_router(well_known.router)

    app.include_router(search.router, tags=["Search"])
    app.include_router(mcp.router)

    # PFactory MCP server — planning-context tools over POST /mcp (epic #87 /
    # #89). JSON-RPC 2.0; Bearer PFACTORY_MCP_SECRET. Lets the Copilot cloud
    # agent (and AIFactory/TFactory) retrieve epic/requirements/decomposition/
    # task-contract/review-status during implementation.
    app.include_router(mcp_rpc.router)

    # Remote HTTP+SSE MCP server (Epic #50 / Issue #83) — opt-in via
    # PFACTORY_MCP_REMOTE_ENABLED=true.  Exposes the PFactory task
    # control plane to non-Claude MCP clients (Cursor, Continue.dev,
    # custom scripts).
    from . import mcp_remote

    if mcp_remote.is_enabled():
        from .mcp_remote.server import router as mcp_remote_router

        app.include_router(mcp_remote_router)
        logger.info("Remote MCP server enabled — mounted at /api/mcp-remote")

    # Stdio MCP control-plane proxy (Issue #154).
    # acw_-keyed proxy in front of the operations the stdio MCP exercises,
    # so enterprise installs can hand each laptop a scoped key instead of
    # the host-wide admin token. Legacy admin token still works as a wildcard
    # so v1.0 single-user deployments are unaffected — always mounted.
    from .mcp_stdio import router as mcp_stdio_router

    app.include_router(mcp_stdio_router)
    logger.info("Stdio MCP proxy mounted at /api/mcp-stdio")

    # Auto-Fix routes (multi-provider polling backing useAutoFix.ts).
    # Endpoints live under /api/projects/{id}/auto-fix/* so they match
    # the per-project nesting the frontend already follows.
    app.include_router(auto_fix.router, prefix="/api/projects", tags=["Auto-Fix"])

    # Git and utility routes
    app.include_router(git.router, prefix="/api/git", tags=["Git"])
    app.include_router(git.ollama_router, prefix="/api/ollama", tags=["Ollama"])
    app.include_router(git.claude_code_router, prefix="/api/claude-code", tags=["Claude Code"])
    app.include_router(git.mcp_router, prefix="/api/mcp", tags=["MCP"])
    app.include_router(git.updates_router, prefix="/api/updates", tags=["Updates"])

    # Memory infrastructure routes
    app.include_router(context.router, prefix="/api/memory", tags=["Memory"])

    # Logs viewing routes
    app.include_router(logs_routes.router, prefix="/api/logs", tags=["Logs"])

    # Skills knowledge base routes
    app.include_router(skills.router, prefix="/api/skills", tags=["Skills"])

    # Include WebSocket routers
    app.include_router(logs_ws.router, tags=["WebSocket"])
    app.include_router(progress_ws.router, tags=["WebSocket"])
    app.include_router(terminal_ws.router, tags=["WebSocket"])
    app.include_router(events_ws.router, tags=["WebSocket"])

    # Epic #44 R1 — rmux Live Agent Console (opt-in).  Only mount when
    # PFACTORY_RMUX_ENABLED=true; otherwise the agent-console routes
    # are 404 and the JS frontend hides the Live Console tab.  Bank
    # pilot image (WITH_RMUX=false) cannot reach this code anyway —
    # the rmux/ package imports break at module load when the
    # bundled binary isn't present.
    from .rmux import is_rmux_enabled

    if is_rmux_enabled():
        from .rmux import console_router

        app.include_router(console_router)
        logger.info("[main] rmux Live Agent Console enabled — bridge router mounted")

    # Epic #26 P6 (wired in v3.0.2) — Prometheus /metrics. Called
    # AFTER all routers are mounted so the instrumentator can derive
    # cardinality-capped `handler` labels from FastAPI's route table.
    # Optional METRICS_SCRAPE_TOKEN bearer gate is read from env at
    # install time.
    from .observability import install_metrics

    install_metrics(app)

    # Factory#516 — OTLP distributed tracing. Also after the routers, so
    # FastAPI instrumentation sees the full route table. A no-op unless
    # OTEL_EXPORTER_OTLP_ENDPOINT is set, which it is only in-cluster, so
    # tests and local runs pay nothing. When it IS set, init_tracing()
    # proves the endpoint and credential with one empty export before it
    # claims to be enabled — see observability/tracing.py.
    # Deferred like install_metrics above, and for the same reason:
    # create_app() is the only caller and the module pulls the OTel SDK,
    # which must not be an import-time cost of `import server.main`.
    from .observability import init_tracing  # noqa: PLC0415

    init_tracing(app)

    # Health check endpoint (no auth required)
    @app.get("/api/health")
    async def health_check():
        from .provider_health import provider_credential_health

        return {
            "status": "healthy",
            "version": app.version,
            # Provider-credential config pre-flight (#109) — booleans only, no
            # secrets; CFactory surfaces it as a provider-auth health tile.
            "provider_auth": provider_credential_health(),
        }

    # Readiness: critical runtime invariants (RFC-0024). Public, like /api/health.
    @app.get("/api/ready")
    async def readiness_check() -> JSONResponse:
        from .background.invariants import readiness  # noqa: PLC0415

        failing = await readiness()
        if failing:
            return JSONResponse(
                status_code=503, content={"status": "not ready", "failing": failing}
            )
        return JSONResponse(content={"status": "ready"})

    # Drain: preStop polls this until the pod holds no run lease and no running
    # agent process (factory-gitops#303, #922).
    @app.get("/api/drain")
    async def drain_check() -> JSONResponse:
        from .services import agent_service, run_leases  # noqa: PLC0415

        held = sum(not t.done() for t in run_leases._WATCHERS.values())
        # The module global, not get_agent_service(): a probe must not build the service.
        svc = agent_service._agent_service
        if svc is not None:
            held += sum(p.returncode is None for p in svc.running_tasks.values())
        return JSONResponse(status_code=503 if held else 200, content={"held": held})

    # Mount static files for SPA (if build directory exists).
    static_dir = Path(__file__).parent.parent / "static"
    if static_dir.exists():
        app.mount("/", SPAStaticFiles(directory=str(static_dir), html=True), name="static")
    else:
        # Placeholder for development
        @app.get("/")
        async def root():
            return {
                "message": "PFactory Web Server",
                "docs": "/docs",
                "note": "Frontend not built yet. Run 'npm run build' in apps/frontend-web/",
            }

    return app


# Create the app instance
app = create_app()


# Add Bearer token auth to OpenAPI schema so Swagger UI shows the Authorize button
def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    openapi_schema.setdefault("components", {})["securitySchemes"] = {
        "BearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "JWT access token or legacy API token",
        }
    }
    openapi_schema["security"] = [{"BearerAuth": []}]
    app.openapi_schema = openapi_schema
    return openapi_schema


app.openapi = custom_openapi


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()

    # AIFactory#1290: never come up pretending to encrypt. A selected KMS
    # backend that cannot be constructed would silently write credentials in
    # PLAINTEXT to the JSON stores.
    enforce_kms_safety()

    # Build uvicorn config
    uvicorn_config = {
        "app": "server.main:app",
        "host": settings.HOST,
        "port": settings.PORT,
        "reload": settings.DEBUG,
    }

    # Add SSL if enabled
    if settings.SSL_ENABLED:
        uvicorn_config["ssl_certfile"] = settings.SSL_CERTFILE
        uvicorn_config["ssl_keyfile"] = settings.SSL_KEYFILE
        logger.info(f"HTTPS enabled with certificate: {settings.SSL_CERTFILE}")

    uvicorn.run(**uvicorn_config)
