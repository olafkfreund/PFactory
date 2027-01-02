"""Planning pipeline API — drives the portal flow (#20).

Thin FastAPI wrapper over the shared :data:`plan.service.SERVICE` singleton:
ingest → process → approve/reject → emit. State lives in the service's in-memory
store keyed by ``session_id`` (== the plan id). All emission is dry-run by default.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.background.tasks import spawn
from server.config import get_settings
from server.database.models import User

from ..database import DocsTargetConnection
from ..database.engine import get_db
from ..tenancy import multi_tenant_enabled, resolve_tenant
from .project_authz import (
    authorize_plan_ingest,
    authorize_plan_session,
    canonical_repo_ref,
    guarded_by,
    plan_session_filter,
    require_plan_access,
    require_project_role,
    require_repo_project_role,
    visible_project_ids,
)

_BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from client_errors import client_error  # noqa: E402
from plan.repo_ref import PROVIDER_GIT_HOST, parse_repo_ref, qualify_repo  # noqa: E402
from plan.review.approval import ApprovalError  # noqa: E402
from plan.review.readiness.waiver import WaiverError  # noqa: E402
from plan.service import (  # noqa: E402
    SERVICE,
    ArtifactProjectError,
    ArtifactSessionError,
    EmitInProgressError,
    PlanInputError,
    PlanMismatchError,
    PlanService,
    PlanServiceError,
    PlanSession,
    SessionNotDeletableError,
    StaleSessionError,
    StatusMismatchError,
    UserApprovalRequiredError,
    plan_version,
)
from plan.service_helpers import agent_identity_for  # noqa: E402
from server.services import project_paths  # noqa: E402
from server.services.audit_service import (  # noqa: E402
    ACTION_PLAN_SESSION_APPROVE,
    ACTION_PLAN_SESSION_DELETE,
    log_audit_event,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/plan/sessions", tags=["plan-pipeline"])


class _StrictBody(BaseModel):
    # An unknown field is a 422 naming it, not a silent no-op: `repo` sent to
    # /process used to be dropped and yield a confident greenfield plan (#671).
    model_config = ConfigDict(extra="forbid")


class IngestTextBody(_StrictBody):
    text: str
    title: str | None = None
    channel: str = "portal"
    category: str = ""  # intake category (#E)
    template: str = ""  # selected template — its policy is enforced (#E)
    # RFC-0010: the target repo (owner/name) this plan changes, so reconnaissance
    # can read its existing code at process() time. Optional → greenfield.
    repo: str | None = None
    base_ref: str | None = None  # branch/tag; default repo branch when omitted
    process: bool = False  # start planning in the background, as /process does (#1332)


class FromIssueBody(_StrictBody):
    """Body for ``POST /api/plan/sessions/from-issue``.

    Exactly the shape AIFactory's RFC-0011 intake poller sends for a
    ``factory:hard`` issue (``intake_poller._route_hard``, AIFactory#874) — this
    endpoint exists to accept that contract, so the field names are its field
    names and must not drift from them.
    """

    repo: str
    issue_number: int
    title: str | None = None
    body: str | None = None
    provider: str = "github"
    labels: list[str] = Field(default_factory=list)
    autonomy_tier: str | None = None
    base_ref: str | None = None  # legacy input; stage policy uses provider default
    base_branch: str | None = None  # legacy input; stage policy uses provider default
    project_id: str | None = None
    auto_start_stage: bool = True
    # Accepted because the poller sends them, but not acted on here: the poller
    # has already classified the tier from `labels`, and `change_mode` is an
    # AIFactory build-time concern with no PFactory planning equivalent.
    change_mode: str | None = None


class ApproveBody(_StrictBody):
    approver: str
    feedback: str | None = None


class RejectBody(_StrictBody):
    approver: str
    feedback: str


# Every value ``PlanSession.status`` takes.
KnownStatus = Literal[
    "ingested",
    "processing",
    "reviewing",
    "processed",
    "failed",
    "needs_human",
    "approved",
    "rejected",
    "discarded",
    "emitted",
]


class DiscardBody(_StrictBody):
    """Abandon a session (#360). ``actor`` and ``reason`` required — see ``PlanService.discard``."""

    actor: str
    reason: str
    # Set: discard only a session still in this status, else 409 (#1271).
    expected_status: KnownStatus | None = None
    # Also end the planning run that holds the session (CFactory #584).
    stop_run: bool = False

    @model_validator(mode="after")
    def _one_precondition(self) -> DiscardBody:
        # A 409 means nothing changed; a status read during a run cannot promise that.
        if self.stop_run and self.expected_status is not None:
            raise ValueError("send stop_run or expected_status, not both")
        return self


class DeleteBody(_StrictBody):
    """Erase a terminal session (#798) — see ``PlanService.delete_session``."""

    actor: str
    reason: str | None = None


class WaiveBody(_StrictBody):
    check_ids: list[str]
    reason: str
    waived_by: str


class ApproveAccessBody(_StrictBody):
    resource: str
    approved_by: str
    scope: str
    approved_at: str | None = None


class EmitBody(_StrictBody):
    repo: str
    dry_run: bool = True
    # Per-plan selection of docs sinks by kind (e.g. ["backstage"]). When None,
    # the caller's enabled-by-default connections decide. The repo/GitHub doc is
    # always written by the orchestrator. Only honoured when PFACTORY_DOCS_EMIT.
    docs_targets: list[str] | None = None


class EmitContractBody(_StrictBody):
    repo: str | None = None
    project_id: str | None = None
    dry_run: bool = True


from plan.emit.http_transport import _UrllibHttp  # noqa: E402


def _session_dict(session) -> dict:
    # board_state() is a derived method, not a serialised field — add it so the
    # board + detail views always have the kanban column (#5).
    version = plan_version(session)  # first: an approval meanwhile makes it stale, not newer
    data = session.model_dump()
    data["board_state"] = session.board_state()
    data["plan_version"] = version
    return data


def _user(request: Request) -> dict[str, Any] | None:
    return getattr(getattr(request, "state", None), "user", None)


def _attribution(user: object, *, authored_elsewhere: bool = False) -> dict[str, str | None]:
    """Extract known intake identities without guessing from email or issue authorship."""
    if not isinstance(user, dict):
        return {"originator": None, "agent_identity": None}
    user_id = user.get("id")
    key_id = user.get("api_key_id")
    originator = (
        user_id
        if isinstance(user_id, str)
        and user_id.strip()
        and user_id.isprintable()
        and user_id != "default"
        and not user.get("is_service")
        and not authored_elsewhere
        else None
    )
    agent_identity = (
        agent_identity_for(key_id)
        if isinstance(key_id, str) and key_id.strip() and key_id.isprintable()
        else None
    )
    return {"originator": originator, "agent_identity": agent_identity}


def _projects_for(user: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    try:
        projects = project_paths.load_projects()
        return projects
    except Exception:  # noqa: BLE001 - registry read failure
        if isinstance(user, dict) and user.get("api_key_id") and user.get("org_id"):
            raise HTTPException(status_code=503, detail="Project registry unavailable") from None
        logger.warning("plan.projects_unavailable", exc_info=True)
        return {}


def _repo_org(repo: str | None, projects: dict[str, dict[str, Any]]) -> str | None:
    # #968: none, several orgs, or an org-less match = unknown.
    if not repo:
        return None
    parsed = parse_repo_ref(repo)
    if not parsed:
        return None
    _, name = parsed
    orgs = {
        pdata.get("org_id") or None
        for pdata in projects.values()
        if isinstance(pdata, dict) and pdata.get("repo") == name
    }
    if len(orgs) == 1:
        org = next(iter(orgs))
        return str(org) if org else None
    return None


def _session_org(
    session: PlanSession,
    user: dict[str, Any] | None,
    stamps: dict[str, str] | None = None,
    projects: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    # The registry is read only when no stamp answers (#968: the cockpit polls reads).
    def _resolve(s: PlanSession) -> str | None:
        return _repo_org(s.repo, _projects_for(user) if projects is None else projects)

    return cast(PlanService, SERVICE).session_org(session, _resolve, stamps)


async def _ingest_org(
    request: Request, repo: str | None, db: AsyncSession, provider: str = "github"
) -> str | None:
    """The org to stamp on a new session; refuses a cross-org ingest (#968)."""
    user = _user(request)
    access = None
    if repo:
        access = await require_repo_project_role(
            user, repo, "member", db, for_intake=True, provider=provider
        )
    # #1224: set on every path, False when there is no repository.
    request.state.repo_configured = getattr(access, "configured", False)
    if access:
        return access.org_id
    return await authorize_plan_ingest(user, _repo_org(repo, _projects_for(user)), db)


@router.get("")
@guarded_by(visible_project_ids, plan_session_filter)
async def list_sessions(
    request: Request,
    include_discarded: bool = False,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict:
    # Multi-tenancy (#308): with the flag on, list only the caller's tenant;
    # off (the default) the filter is None and behaviour is unchanged.
    tenant = resolve_tenant(request) if multi_tenant_enabled() else None
    user = _user(request)
    allow = await plan_session_filter(user, db)
    keep: Callable[[PlanSession], bool] | None = None
    if allow is not None:
        projects = _projects_for(user)
        visible = await visible_project_ids(user, db)
        stamps = await asyncio.to_thread(cast(PlanService, SERVICE).org_stamps)

        def keep(s: PlanSession) -> bool:
            return (not s.project_id or s.project_id in visible) and allow(
                _session_org(s, user, stamps, projects)
            )

    return {
        "sessions": await asyncio.to_thread(
            SERVICE.list_sessions,
            tenant_id=tenant,
            include_discarded=include_discarded,
            keep=keep,
        )
    }


def _rejection_reason(exc: ValueError) -> str:
    if isinstance(exc, ValidationError):
        return ", ".join(
            f"{'.'.join(str(p) for p in e['loc'])}:{e['type']}"
            for e in exc.errors(include_input=False, include_url=False, include_context=False)
        )
    return type(exc).__name__


@router.post("/ingest-text", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_repo_project_role, authorize_plan_ingest)
async def ingest_text(
    body: IngestTextBody,
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict:
    org_id = await _ingest_org(request, body.repo, db)
    if body.process:  # a refusal in the background would only reach the log
        try:
            await asyncio.to_thread(cast(PlanService, SERVICE).refuse_unseen, "a new session")
        except EmitInProgressError as exc:
            raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    try:
        session = await asyncio.to_thread(
            SERVICE.ingest_text,
            body.text,
            title=body.title,
            channel=body.channel,
            category=body.category,
            template=body.template,
            repo=body.repo,
            repo_configured=getattr(request.state, "repo_configured", False),
            base_ref=body.base_ref,
            tenant_id=resolve_tenant(request),  # #308
            org_id=org_id,  # #968
            **_attribution(_user(request)),
        )
    except ValueError as exc:
        logger.warning("plan ingest-text rejected: %s", _rejection_reason(exc))
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    # W4 (#218): register the target repo as a tracked project so it appears in
    # the portal's project dropdown (a plan session otherwise leaves it empty).
    if body.repo:
        from .projects import ensure_tracked_project

        ensure_tracked_project(body.repo, org_id)
    answer = _session_dict(session)
    if body.process:
        spawn(
            cast(PlanService, SERVICE).process_async(session.session_id),
            name=f"process-ingested:{session.session_id}",
        )
    return answer


@router.post("/from-issue", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, require_repo_project_role, authorize_plan_ingest)
async def ingest_from_issue(  # noqa: PLR0912, PLR0915 - existing staged intake checks
    body: FromIssueBody,
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict:
    """Turn an upstream issue into a plan session (RFC-0011 hard tier, #874).

    The door AIFactory's intake poller routes ``factory:hard`` issues through: an
    issue is just another intake channel, so this reuses the same
    ``SERVICE.ingest_text`` seam as the portal (via the pre-existing
    ``github_issue`` channel) and adds only what an issue has and a paste does
    not — the origin issue number, which becomes the session's correlation key.
    """
    # The issue body IS the plan text. No title fallback: a bare title carries no
    # acceptance criteria, so it cannot parse either way — better a 400 naming
    # that than a session built from a one-line plan nobody can verify against.
    org_id = await _ingest_org(request, body.repo, db, body.provider)
    repo_access = await require_repo_project_role(
        _user(request), body.repo, "member", db, for_intake=True, provider=body.provider
    )
    parsed_repo = parse_repo_ref(body.repo)
    if parsed_repo and parsed_repo[1] != body.repo and parsed_repo[0] != body.provider:
        raise HTTPException(status_code=400, detail="Repository provider mismatch")
    registered = project_paths.load_projects().get(repo_access.project_id)
    settings = (registered or {}).get("settings") or {}
    if registered and settings.get("gitProvider", "github") != body.provider:
        raise HTTPException(status_code=400, detail="Repository provider mismatch")
    expected_host = urlsplit(settings.get("gitBaseUrl") or "").hostname or PROVIDER_GIT_HOST.get(
        body.provider
    )
    # #1224: a default of False keeps an access object without the field fail-closed.
    configured = getattr(repo_access, "configured", False)
    target = canonical_repo_ref(body.repo, body.provider)
    if target is None or (("://" in body.repo or "@" in body.repo) and target[0] != expected_host):
        raise HTTPException(status_code=400, detail="Repository provider mismatch")
    repo_name = target[1]
    if body.project_id:
        if body.project_id != repo_access.project_id:
            raise HTTPException(status_code=404, detail="Project not found")
        await require_project_role(_user(request), body.project_id, "member", db=db)
    tenant = resolve_tenant(request)
    service = cast(PlanService, SERVICE)
    if not get_settings().ISSUE_STAGES_ENABLED:
        attribution = _attribution(_user(request), authored_elsewhere=True)
        try:
            session = await asyncio.to_thread(
                service.ingest_text,
                body.body or "",
                title=body.title,
                channel="github_issue",
                repo=qualify_repo(body.provider, repo_name),
                autonomy_tier=body.autonomy_tier,
                origin_issue_number=body.issue_number,
                repo_configured=configured,
                tenant_id=tenant,
                org_id=org_id,
                originator=attribution["originator"],
                agent_identity=attribution["agent_identity"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=client_error(exc)) from exc
        from .projects import ensure_tracked_project

        ensure_tracked_project(qualify_repo(body.provider, repo_name), org_id)
        return _session_dict(session)
    start_stage = body.auto_start_stage
    try:
        find_existing = getattr(service, "find_active_issue_session", None)
        existing = (
            await asyncio.to_thread(
                find_existing, tenant, body.provider, repo_name, body.issue_number
            )
            if find_existing is not None
            else None
        )
        effective_base_ref = None
        if start_stage and existing is None:
            from runners.github.providers.factory import get_provider  # noqa: PLC0415

            try:
                effective_base_ref = await get_provider(
                    body.provider, repo_name
                ).get_default_branch()
            except Exception as exc:
                raise HTTPException(
                    status_code=502, detail="could not verify repository default branch"
                ) from exc
        ingest_issue = getattr(service, "ingest_from_issue", None)
        if ingest_issue is not None:
            session, created = await asyncio.to_thread(
                ingest_issue,
                body.body or "",
                repo=repo_name,
                issue_number=body.issue_number,
                title=body.title,
                base_ref=effective_base_ref,
                provider=body.provider,
                project_id=body.project_id,
                autonomy_tier=body.autonomy_tier,
                tenant_id=tenant,
                org_id=org_id,
                issue_stage_requested=start_stage,
                repo_configured=configured,
                **_attribution(_user(request), authored_elsewhere=True),
            )
        elif existing is not None:
            session, created = existing, False
        else:
            attribution = _attribution(_user(request), authored_elsewhere=True)
            session = await asyncio.to_thread(
                service.ingest_text,
                body.body or "",
                title=body.title,
                channel="github_issue",
                repo=repo_name,
                base_ref=effective_base_ref,
                provider=body.provider,
                project_id=body.project_id,
                autonomy_tier=body.autonomy_tier,
                origin_issue_number=body.issue_number,
                repo_configured=configured,
                tenant_id=tenant,  # #308
                org_id=org_id,  # #968
                issue_stage_requested=start_stage,
                originator=attribution["originator"],
                agent_identity=attribution["agent_identity"],
            )
            created = True
    except (EmitInProgressError, StaleSessionError) as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    except ValueError as exc:  # SpecSourceError subclasses ValueError
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    # W4 (#218): register the target repo as a tracked project (see ingest-text).
    from .projects import ensure_tracked_project

    ensure_tracked_project(qualify_repo(body.provider, repo_name), org_id)
    if (
        start_stage
        and session.issue_stage_requested
        and hasattr(service, "bootstrap_issue_stage")
        and (
            created
            or not session.stage_state
            or session.stage_state.get("stage_status") == "bootstrap_pending"
        )
    ):
        spawn(
            asyncio.to_thread(service.bootstrap_issue_stage, session.session_id),
            name=f"bootstrap-issue-stage:{session.session_id}",
        )
    return _session_dict(session)


@router.post("/ingest", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_repo_project_role, authorize_plan_ingest)
async def ingest_upload(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(None),
    category: str = Form(""),
    template: str = Form(""),
    repo: str | None = Form(None),
    base_ref: str | None = Form(None),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict:
    data = await file.read()
    org_id = await _ingest_org(request, repo, db)
    try:
        session = await asyncio.to_thread(
            SERVICE.ingest_bytes,
            data,
            filename=file.filename or "plan.md",
            title=title,
            category=category,
            template=template,
            repo=repo,
            repo_configured=getattr(request.state, "repo_configured", False),
            base_ref=base_ref,
            tenant_id=resolve_tenant(request),  # #308
            org_id=org_id,  # #968
            **_attribution(_user(request)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    # W4 (#218): register the target repo as a tracked project (see ingest-text).
    if repo:
        from .projects import ensure_tracked_project

        ensure_tracked_project(repo, org_id)
    return _session_dict(session)


@router.get("/{session_id}")
@guarded_by(require_project_role, authorize_plan_session)
async def get_session(
    session_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> dict:
    try:
        session = await asyncio.to_thread(SERVICE.get, session_id)
    except PlanServiceError:
        raise HTTPException(status_code=404, detail="Plan session not found") from None
    # Multi-tenancy (#308): another tenant's session is indistinguishable from a
    # missing one (404, not 403 — don't leak existence). Flag off => unchanged.
    if multi_tenant_enabled() and session.tenant_id != resolve_tenant(request):
        raise HTTPException(status_code=404, detail="Plan session not found")
    user = _user(request)
    try:
        if getattr(session, "project_id", None):
            await require_project_role(user, session.project_id, "viewer", db=db)
        await authorize_plan_session(user, session_id, lambda: _session_org(session, user), db)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status_code=404, detail="Plan session not found") from None
        raise
    return _session_dict(session)


@router.get("/{session_id}/audit-pack")
@guarded_by(require_project_role, authorize_plan_session)
async def audit_pack(
    session_id: str,
    request: Request,
    format: str = "json",
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """Export the EU AI Act audit pack for a session (#122).

    ``format=json`` (default) returns the structured pack; ``format=markdown``
    returns the human-readable export as ``text/markdown``. A descriptive
    evidence bundle, not a compliance attestation (see the pack disclaimer).
    """
    from plan.emit.audit_pack import build_audit_pack, render_markdown

    try:
        session = await asyncio.to_thread(SERVICE.get, session_id)
    except PlanServiceError:
        raise HTTPException(status_code=404, detail="Plan session not found") from None
    user = _user(request)
    try:
        if getattr(session, "project_id", None):
            await require_project_role(user, session.project_id, "viewer", db=db)
        await authorize_plan_session(user, session_id, lambda: _session_org(session, user), db)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status_code=404, detail="Plan session not found") from None
        raise
    pack = build_audit_pack(session)
    if format == "markdown":
        return PlainTextResponse(render_markdown(pack), media_type="text/markdown")
    return pack.model_dump()


class PlanUpdateBody(_StrictBody):
    """Human edits applied immediately before a re-process (#692).

    Optional so a bare ``POST /process`` (the re-run-unchanged case) keeps
    working exactly as before — an absent field means "leave it alone", which
    is why every field defaults to ``None`` rather than to an empty value.
    """

    title: str | None = None
    description: str | None = None
    criteria: list[dict[str, str]] | None = None
    # #1316: the whole text, parsed like an intake, only over the version that was read.
    text: str | None = None
    expected_version: str | None = None

    @model_validator(mode="after")
    def _text_needs_its_version(self) -> PlanUpdateBody:
        if (self.text is None) != (self.expected_version is None):
            raise ValueError("text and expected_version go together")
        if self.text is not None and (
            self.title is not None or self.description is not None or self.criteria is not None
        ):
            raise ValueError("text replaces the whole plan; leave out the other fields")
        return self


async def _guard_session(session_id: str, request: Request, db: AsyncSession) -> PlanSession:
    """404 unless the caller may write *session_id*: tenant (#308), then org (#977).

    404, never 403, matching ``get_session``: a status code must not reveal that
    a session id exists. Runs before the write, so a denial changes nothing.
    """
    try:
        session = await asyncio.to_thread(cast(PlanService, SERVICE).get, session_id)
    except PlanServiceError:
        raise HTTPException(status_code=404, detail="Plan session not found") from None
    if multi_tenant_enabled() and session.tenant_id != resolve_tenant(request):
        raise HTTPException(status_code=404, detail="Plan session not found")
    user = _user(request)
    try:
        if getattr(session, "project_id", None):
            await require_project_role(user, session.project_id, "member", db=db)
        await authorize_plan_session(
            user, session_id, lambda: _session_org(session, user), db, minimum_role="member"
        )
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status_code=404, detail="Plan session not found") from None
        raise
    return session


@router.post("/{session_id}/process", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def process(
    session_id: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    updates: PlanUpdateBody | None = None,
) -> dict:
    # RFC-0016 (#217): offload the blocking pipeline (recon clone, decompose,
    # gates) off the event loop into a worker thread, under an admission cap, so
    # /api/health and other sessions keep being served while this runs. Behaviour
    # and return are unchanged — we still await the offloaded call.
    await _guard_session(session_id, request, db)
    saved = ""  # says in a later 409 that the edit itself is in (#1209)
    try:
        # Edit-then-rerun is ONE call so the two cannot separate: a plan is never
        # left edited-but-unreviewed, and the review returned always describes
        # the text that was just submitted.
        if updates is not None and (
            updates.title is not None
            or updates.description is not None
            or updates.criteria is not None
        ):
            # `plan.service.SERVICE` is a PEP 562 lazy attribute, so mypy types
            # it `object` and every access is an attr-defined error (most of this
            # module's mypy baseline). The runtime type is genuinely PlanService,
            # so a cast states what is true rather than suppressing a finding.
            # Cast HERE, not once at module level: a module-level handle binds the
            # singleton at import and silently defeats the
            # `monkeypatch.setattr(pp, "SERVICE", ...)` seam every test uses.
            await asyncio.to_thread(
                cast(PlanService, SERVICE).update_plan,
                session_id,
                title=updates.title,
                description=updates.description,
                criteria=updates.criteria,
            )
            saved = "the edit was saved; "
        if updates is not None and updates.text is not None:
            return _session_dict(
                await cast(PlanService, SERVICE).process_async(
                    session_id, text=updates.text, expected_version=updates.expected_version
                )
            )
        return _session_dict(await SERVICE.process_async(session_id))
    except PlanMismatchError as exc:
        detail = {
            "code": "plan_mismatch",
            "message": client_error(exc),
            "status": exc.status,
            "plan_version": exc.plan_version,
        }
        raise HTTPException(status_code=409, detail=detail) from exc
    # Stale: another replica changed the session (#758). In progress: it is already running (#1209).
    except EmitInProgressError as exc:
        raise HTTPException(status_code=409, detail=saved + client_error(exc)) from exc
    except StaleSessionError as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except ArtifactSessionError as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanInputError as exc:
        # Before PlanServiceError below: a rejected edit is the caller's input,
        # not a missing session, and 404 told them the opposite (PR #696 review).
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=404, detail=client_error(exc)) from exc


class AcceptedSuggestion(_StrictBody):
    """One suggestion the human accepted, with the text they approved (#701)."""

    id: str
    # Optional: the human may have edited the draft. Omitted means "apply the
    # drafted text as-is". HOW to apply it is never taken from the client.
    replacement: str | None = None


class ApplySuggestionsBody(_StrictBody):
    accepted: list[AcceptedSuggestion]
    # Applying alone leaves the plan edited but unreviewed, so re-processing is
    # the default: the point of accepting a suggestion is to see a new verdict.
    reprocess: bool = True


@router.post(
    "/{session_id}/suggestions/apply", dependencies=[Depends(require_plan_access("member"))]
)
@guarded_by(require_project_role, authorize_plan_session)
async def apply_suggestions(
    session_id: str,
    body: ApplySuggestionsBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Apply accepted suggestions and (by default) re-run the pipeline (#701)."""
    await _guard_session(session_id, request, db)
    saved = ""
    try:
        service = cast(PlanService, SERVICE)
        _, applied = await asyncio.to_thread(
            service.apply_suggestions,
            session_id,
            [{"id": a.id, "replacement": a.replacement} for a in body.accepted],
        )
        saved = "the edit was saved; "
        if body.reprocess:
            session = await service.process_async(session_id)
        else:
            session = await asyncio.to_thread(service.get, session_id)
    # Stale: another replica changed the session (#758). In progress: it is already running (#1209).
    except EmitInProgressError as exc:
        raise HTTPException(status_code=409, detail=saved + client_error(exc)) from exc
    except StaleSessionError as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except ArtifactSessionError as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanInputError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=404, detail=client_error(exc)) from exc
    return {**_session_dict(session), "applied": applied}


@router.post("/{session_id}/re-gate", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def re_gate(
    session_id: str, request: Request, db: Annotated[AsyncSession, Depends(get_db)]
) -> dict[str, Any]:
    """Recompute the readiness verdicts alone, without re-running planning (#450).

    A stored verdict is frozen at compute time, so a fixed check leaves the
    sessions it wrongly failed blocked. This is the cheap remedy: the checks are
    pure functions of the plan + repo map and call no LLM, so nothing is
    re-planned, no review state is lost, and no waiver is recorded for a defect
    that never existed. ``approve``/``emit`` refresh on their own; this is for
    inspecting or clearing a stale verdict on its own.
    """
    await _guard_session(session_id, request, db)
    await db.close()  # free the main-pool connection for the thread
    try:
        return _session_dict(await asyncio.to_thread(SERVICE.re_gate, session_id))
    except (
        EmitInProgressError,
        StaleSessionError,
    ) as exc:  # another replica changed the session (#758)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.post("/{session_id}/approve", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def approve(
    session_id: str,
    body: ApproveBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    guarded_session = await _guard_session(session_id, request, db)
    try:
        user = _user(request)
        user_id = _attribution(user)["originator"]
        auth_kind = "user" if user_id else "shared_token" if user else "unknown"
        approver_display = None
        if user_id and getattr(guarded_session, "source_artifacts", None) is not None:
            account = await db.get(User, user_id)
            approver_display = account.name or account.email or user_id if account else user_id
        await db.close()  # free the main-pool connection for the thread
        result = _session_dict(
            await asyncio.to_thread(
                SERVICE.approve,
                session_id,
                approver=body.approver,
                feedback=body.feedback,
                user_id=user_id,
                auth_kind=auth_kind,
                approver_display=approver_display,
            )
        )
    except ArtifactSessionError as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except EmitInProgressError as exc:  # a run holds the row (#1223)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except StaleSessionError as exc:  # another replica changed the session (#758)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
    except RuntimeError as exc:  # ApprovalError (gates not passed)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    await log_audit_event(
        db,
        user_id=user_id,
        org_id=getattr(request.state, "org_id", None) or (user.get("org_id") if user else None),
        ip=request.client.host if request.client else None,
        action=ACTION_PLAN_SESSION_APPROVE,
        resource_type="plan_session",
        resource_id=session_id,
        details={"approver": body.approver, "auth_kind": auth_kind},
    )
    await db.commit()
    return result


@router.post("/{session_id}/access/approve", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def approve_access(
    session_id: str,
    body: ApproveAccessBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Record a human-verified access approval for one resource (RFC-0007 #86).

    Run emit-contract (dry-run) first to discover the ``access`` requirements; this
    curates the named resource (only when its credential is present and it is not
    class D / un-automatable), stores the approval for the next emit, and appends an
    RFC-0001a audit record. Returns the curation outcome ``{ok, resource, ...}``.
    """
    await _guard_session(session_id, request, db)
    await db.close()  # free the main-pool connection for the thread
    try:
        return await asyncio.to_thread(
            SERVICE.approve_access,
            session_id,
            body.resource,
            approved_by=body.approved_by,
            scope=body.scope,
            approved_at=body.approved_at,
        )
    except (EmitInProgressError, StaleSessionError) as exc:  # run holds the row, or stale
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.post("/{session_id}/waive", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def waive(
    session_id: str,
    body: WaiveBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Record a human waiver of hard readiness failures (#77).

    The serialized session carries the updated ``review.readiness`` so the portal
    can reflect that the waived check no longer blocks emission.
    """
    await _guard_session(session_id, request, db)
    await db.close()  # free the main-pool connection for the thread
    try:
        session = await asyncio.to_thread(
            SERVICE.waive,
            session_id,
            check_ids=body.check_ids,
            reason=body.reason,
            waived_by=body.waived_by,
        )
        return _session_dict(session)
    except (EmitInProgressError, StaleSessionError) as exc:  # run holds the row, or stale
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except (PlanServiceError, WaiverError) as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.post("/{session_id}/reject", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def reject(
    session_id: str,
    body: RejectBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    await _guard_session(session_id, request, db)
    await db.close()  # free the main-pool connection for the thread
    try:
        return _session_dict(
            await asyncio.to_thread(
                SERVICE.reject, session_id, approver=body.approver, feedback=body.feedback
            )
        )
    except EmitInProgressError as exc:  # a run holds the row (#1223)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except StaleSessionError as exc:  # another replica changed the session (#758)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except ApprovalError as exc:  # already rejected (#1286)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.post("/{session_id}/discard", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def discard(
    session_id: str,
    body: DiscardBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Abandon a session outright (#360) — "this should not exist".

    Distinct from ``/reject``, which means "this plan is wrong, fix it" and
    requires a processed session. ``/discard`` is valid from any status except
    ``emitted``, so it works on an ingested session that was never planned — the case that
    previously had no exit at all and left the cockpit's Active list
    accumulating cards no action could clear.

    With ``expected_status``, a session in another status answers 409 with an
    object detail (``code: status_mismatch``). The other 409s stay plain text.
    """
    await _guard_session(session_id, request, db)
    await db.close()  # free the main-pool connection for the thread
    try:
        return _session_dict(
            await asyncio.to_thread(
                SERVICE.discard,
                session_id,
                actor=body.actor,
                reason=body.reason,
                expected_status=body.expected_status,
                stop_run=body.stop_run,
            )
        )
    except StatusMismatchError as exc:
        detail = {
            "code": "status_mismatch",
            "message": client_error(exc),
            "status": exc.status,
            "expected_status": exc.expected,
        }
        raise HTTPException(status_code=409, detail=detail) from exc
    except EmitInProgressError as exc:  # a run holds the row (#1223)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except StaleSessionError as exc:  # another replica changed the session (#758)
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.delete("/{session_id}", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def delete_session(
    session_id: str,
    body: DeleteBody,
    request: Request,
    # Annotated, not a Depends() default: a call in a default is B008, and the
    # ratchet blocks net-new per rule per file (#798).
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Erase a terminal session outright (#798) — discarded/rejected only.

    Unlike ``/discard``, which still records the session as abandoned, this
    removes the row: the audit-pipeline probe rows a nightly regression job
    leaves behind have no reason to accumulate in the store forever. Refused
    (409) on any status but ``discarded``/``rejected`` — ``emitted`` is
    deliberately never deletable, since that record is the audit trail for
    real GitHub epics (see ``DELETABLE_STATUSES``). 404 for an unknown id or
    another tenant's session, matching every other read/write here.
    """
    await _guard_session(session_id, request, db)
    tenant = resolve_tenant(request) if multi_tenant_enabled() else None
    try:
        # Annotated: SERVICE is untyped here, so an unannotated result makes the
        # return Any and costs the ratchet a net-new no-any-return (#798).
        result: dict[str, str] = await asyncio.to_thread(
            cast(PlanService, SERVICE).delete_session,
            session_id,
            actor=body.actor,
            tenant_id=tenant,
        )
    except SessionNotDeletableError as exc:
        # Exists, but not in a deletable state.
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanInputError as exc:
        # Unknown id, or another tenant's session: one 404 for both, so the
        # endpoint reveals nothing about ids it will not act on.
        raise HTTPException(status_code=404, detail=client_error(exc)) from exc
    await log_audit_event(
        db,
        # An irreversible action must be attributable to a principal, not only to
        # the free-text `actor` the caller chose. Same three fields rmux/bridge.py
        # records. Found reviewing #798.
        user_id=getattr(request.state, "user_id", None),
        org_id=getattr(request.state, "org_id", None),
        ip=request.client.host if request.client else None,
        action=ACTION_PLAN_SESSION_DELETE,
        resource_type="plan_session",
        resource_id=session_id,
        details={
            "actor": body.actor,
            "reason": body.reason,
            "status": result["status"],
            "title": result["title"],
        },
    )
    # get_db() never commits ("Commits must be done explicitly within the route
    # handler") and its finally closes the session, which rolls back. Without
    # this, log_audit_event's flush inside begin_nested() is discarded and an
    # irreversible delete leaves no trail. Found reviewing #798.
    await db.commit()
    return result


async def _load_docs_connections(request: Request, db: AsyncSession) -> list[dict] | None:
    """Best-effort load of the caller's docs-target connections (P4b).

    Returns ``None`` when no user resolves (shared-token/MCP calls) or the user
    has no connections — so the emit falls back to env-based docs resolution and
    nothing changes for the running factory. Never raises.
    """
    try:
        from .auth_routes import get_current_user

        user = await get_current_user(request, db)
        result = await db.execute(
            select(DocsTargetConnection).where(DocsTargetConnection.user_id == user.id)
        )
        conns = result.scalars().all()
    except Exception:  # noqa: BLE001 — docs wiring must never break emit
        return None
    if not conns:
        return None
    return [
        {
            "kind": c.kind,
            "base_url": c.base_url,
            "api_token": c.api_token,
            "space": c.space,
            "enabled_by_default": c.enabled_by_default,
        }
        for c in conns
    ]


@router.post("/{session_id}/emit", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, require_repo_project_role, authorize_plan_session)
async def emit(
    session_id: str,
    body: EmitBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Emit the approved plan as governed GitHub issues (dry-run by default).

    Answers **409** when a live emit of this session is already running on
    another replica, or the emit lease cannot be confirmed (the emit is refused,
    never run unguarded), and when another replica changed the session since
    this one read it. Both are safe to retry once the other writer finishes.
    Other failures, such as an unprocessed plan, stay 400 (#758).
    """
    await _guard_session(session_id, request, db)
    repo_access = await require_repo_project_role(
        _user(request), body.repo, "member", db, for_intake=True
    )
    session = await asyncio.to_thread(cast(PlanService, SERVICE).get, session_id)
    if (session.project_id and session.project_id != repo_access.project_id) or (
        session.repo and canonical_repo_ref(session.repo) != canonical_repo_ref(body.repo)
    ):
        raise HTTPException(status_code=404, detail="Project not found")
    target = canonical_repo_ref(body.repo)
    project = project_paths.load_projects().get(repo_access.project_id)
    if not target or (
        project and (project.get("settings") or {}).get("gitProvider", "github") != "github"
    ):
        raise HTTPException(status_code=400, detail="GitHub emit requires a GitHub repository")
    job_repo = target[1] if target[0] == "github.com" else f"{target[0]}/{target[1]}"
    docs_connections = await _load_docs_connections(request, db)
    # #961: release the main-pool connection before the minutes-long emit thread.
    await db.close()
    try:
        # Off the event loop (#725): a live emit is dozens of `gh` subprocess
        # calls, and holding the loop for minutes starved /api/health until the
        # liveness probe killed the pod mid-emit.
        return _session_dict(
            await asyncio.to_thread(
                SERVICE.emit,
                session_id,
                repo=job_repo,
                dry_run=body.dry_run,
                docs_connections=docs_connections,
                docs_selected=body.docs_targets,
            )
        )
    except (EmitInProgressError, StaleSessionError) as exc:  # #758
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.post("/{session_id}/emit-contract", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, require_repo_project_role, authorize_plan_session)
async def emit_contract(
    session_id: str,
    body: EmitContractBody,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    *,
    require_user_approval: bool = False,
) -> dict:
    """Emit the RFC-0002 signed Task Contract v2 to AIFactory (#65).

    Dry-run by default (returns the assembled+signed contract under
    ``contract_result``); a live run POSTs it to ``/api/tasks/from-plan``.

    Answers **409**, like ``/emit``, when another replica holds the emit lease
    or changed the session since this one read it; other failures stay 400
    (#758).
    """
    await _guard_session(session_id, request, db)
    session = await asyncio.to_thread(cast(PlanService, SERVICE).get, session_id)
    repo_access = None
    artifact_session = getattr(session, "source_artifacts", None) is not None
    if body.repo and not artifact_session:
        repo_access = await require_repo_project_role(
            _user(request), body.repo, "member", db, for_intake=True
        )
    if body.project_id and not artifact_session:
        await require_project_role(_user(request), body.project_id, "member", db=db)
        if session.repo:
            bound_repo = await require_repo_project_role(
                _user(request),
                session.repo,
                "member",
                db,
                for_intake=True,
                provider=getattr(session, "provider", None) or "github",
            )
            if bound_repo.project_id != body.project_id:
                raise HTTPException(status_code=404, detail="Project not found")
    target_id = body.project_id or (repo_access.project_id if repo_access else None)
    if not artifact_session and (
        (body.project_id and repo_access and body.project_id != repo_access.project_id)
        or (session.project_id and target_id and target_id != session.project_id)
        or (
            session.repo
            and body.repo
            and canonical_repo_ref(session.repo) != canonical_repo_ref(body.repo)
        )
    ):
        raise HTTPException(status_code=404, detail="Project not found")
    job_repo = body.repo if not artifact_session else None
    if body.repo and repo_access:
        target = canonical_repo_ref(body.repo)
        project = project_paths.load_projects().get(repo_access.project_id)
        provider = ((project or {}).get("settings") or {}).get("gitProvider")
        parsed = parse_repo_ref(body.repo)
        provider = provider or (parsed[0] if parsed else "github")
        job_repo = qualify_repo(provider, target[1]) if target else None
    try:
        http = None if body.dry_run else _UrllibHttp()
        return _session_dict(
            await asyncio.to_thread(
                SERVICE.emit_contract,
                session_id,
                repo=job_repo,
                project_id=body.project_id if not artifact_session else None,
                http=http,
                dry_run=body.dry_run,
                require_user_approval=require_user_approval,
            )
        )
    except (EmitInProgressError, StaleSessionError) as exc:  # #758
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except UserApprovalRequiredError as exc:
        raise HTTPException(
            status_code=409, detail="Live MCP emit requires approval by an authenticated user key"
        ) from exc
    except ArtifactProjectError as exc:
        raise HTTPException(status_code=422, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc


@router.post("/{session_id}/poll-stage", dependencies=[Depends(require_plan_access("member"))])
@guarded_by(require_project_role, authorize_plan_session)
async def poll_stage(
    session_id: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Poll the session's draft PR for a bound `/approve <stage>` comment (#1096)."""
    await _guard_session(session_id, request, db)
    await db.close()
    try:
        return _session_dict(
            await asyncio.to_thread(
                cast(PlanService, SERVICE).poll_issue_stage,
                session_id,
            )
        )
    except (EmitInProgressError, StaleSessionError) as exc:
        raise HTTPException(status_code=409, detail=client_error(exc)) from exc
    except PlanServiceError as exc:
        raise HTTPException(status_code=400, detail=client_error(exc)) from exc
