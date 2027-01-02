"""PlanService — orchestrates the full pipeline behind the portal/API (#20).

A thin, dependency-light application service the web-server (and the MCP tool)
call to drive a plan through every stage and hold the working state between
HTTP requests. Pure Python + in-memory store, so it is fully unit-testable
without FastAPI. The web route layer (``server/routes/plan_pipeline.py``) is a
thin wrapper over a module-level :data:`SERVICE` singleton.

Flow:  ingest → process (detect → plan-type → decompose → synthesize → gates)
       → approve/reject → emit (dry-run by default).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from contextvars import ContextVar, copy_context
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from functools import partial, wraps
from pathlib import Path
from typing import Any, Concatenate, NamedTuple, ParamSpec, Protocol, TypeVar, cast
from uuid import uuid4
from weakref import WeakValueDictionary

from pydantic import BaseModel, Field, PrivateAttr, model_validator

from agents.run_guard import TokenCeilingError, check_ceiling
from plan.annotate import AnnotationResult, annotate_plan
from plan.completion import (
    correlation_key_for,
    emit_usage_snapshot,
    notify_completion,
)
from plan.decompose.migration_planner import (
    build_equivalence_block,
    build_golden_corpus_manifest,
)
from plan.decompose.models import EpicPlan
from plan.decompose.planner import decompose
from plan.detect.migration_classifier import classify_migration
from plan.detect.source_inspector import inspect_source
from plan.detect.target_classifier import apply as detect_apply, classify_plan
from plan.emit.contract_emit import PostRefused
from plan.emit.contract_sync import ContractSyncState, SyncError, fold_event
from plan.emit.signing import _canonical
from plan.enrich.sources import deployment_sources, register_builtin_sources
from plan.ingest.artifacts import ingest_artifacts
from plan.ingest.channels import ingest_bytes, ingest_text
from plan.models import Criterion, NormalizedPlan, slugify
from plan.plan_types import apply as plan_type_apply, select_for
from plan.recon import classify_change_mode, reconnoiter
from plan.recon.org_context import read_org_context
from plan.repo_ref import GITHUB, parse_repo_ref, provider_of, qualify_repo
from plan.review.approval import (
    ApprovalError,
    approve as approve_review,
    is_valid as approval_is_valid,
    reject as reject_review,
)
from plan.review.gates import refresh_readiness, run_gates
from plan.review.models import PlanReview
from plan.service_helpers import (
    BoardColumn,
    attach_deployment as _attach_deployment,
    board_state,
    carry_tier as _carry_tier,
    default_store_dir as _default_store_dir,
    knowledge_connector_kwargs as _knowledge_connector_kwargs,
    load_access_inputs as _load_access_inputs,
    persist_enabled as _persist_enabled,
    route_tier as _route_tier,
    template_findings as _template_findings,
)
from plan.stage_policy import BoundApproval, StageJobState
from plan.synthesize.models import SynthesizedArtifact
from plan.synthesize.run import synthesize
from plan.usage import PlanUsage

# Lifecycle status. The first five are persisted stages; `processing`/`reviewing`
# are transient sub-states set during process() so the board shows live progress.
SessionStatus = str
# ingested | processing | reviewing | processed | failed | approved | rejected | emitted

# Statuses only a run in progress has (#1223).
_TRANSIENT = frozenset({"processing", "reviewing"})

# A plan with one of these statuses is published or abandoned: nothing re-opens it (#1274).
_FINAL_STATUSES = frozenset({"emitted", "discarded"})

# The board-column projection, env plumbing, RFC-0011 tier routing and the
# additive RFC-0013/#E review-finding seams now live in ``plan.service_helpers``
# (#194 decomposition); they are re-exported above under their historical
# underscore names so every existing import path keeps working.

# Note: ``SERVICE`` is intentionally absent from ``__all__`` — it is a lazily
# constructed module attribute resolved via ``__getattr__`` (PEP 562) below, so
# it is not a statically defined name. ``from plan.service import SERVICE`` and
# attribute access still work; only ``import *`` skips it.
__all__ = [
    "BoardColumn",
    "EmitInProgressError",
    "PlanMismatchError",
    "PlanRevision",
    "PlanService",
    "PlanServiceError",
    "PlanSession",
    "SessionStatus",
    "SessionStoreError",
    "StaleSessionError",
    "StatusMismatchError",
    "board_state",
    "plan_version",
]


# The grant this context holds, as (session_id, admission.started_at): set for a
# pipeline run and for an action holding the row. Only that may move it (#1223).
_RUN_GRANT: ContextVar[tuple[str, str] | None] = ContextVar("plan_run_grant", default=None)
# While an action or a stage step holds a row, saves skip it: leaving the hold writes it once.
_HELD_ROW: ContextVar[str | None] = ContextVar("plan_held_row", default=None)
# The emit lease this context holds, as (session_id, owner) (#1234).
_EMIT_LEASE: ContextVar[tuple[str, str] | None] = ContextVar("plan_emit_lease", default=None)
# Set around a stage setup's first run, as (session_id, owed_only) (#1234).
_SETUP_RUN: ContextVar[tuple[str, bool] | None] = ContextVar("plan_setup_run", default=None)


def _own_lease() -> dict[str, str]:
    """``emit_owner`` for a job-store call; empty when this context leases nothing."""
    held = _EMIT_LEASE.get()
    return {"emit_owner": held[1]} if held else {}


def _authored(plan: NormalizedPlan) -> str:
    """The text a person writes: what ``update_plan`` can change."""
    return _canonical(
        [plan.title.strip(), plan.description.strip(), [c.text.strip() for c in plan.criteria]]
    )


def _dropped(session: PlanSession, owed_only: bool) -> bool:
    """True when a stage setup must not go on for ``session`` (#1234)."""
    return bool(
        session.discard
        or session.status in {"discarded", "rejected"}
        or session.rejected_text is not None
        or (owed_only and not session.stage_state and not session.bootstrap_owed)
    )


def _poller_sets_up(session: PlanSession) -> bool:
    """True only when the stage poller will run this first stage setup (#1237)."""
    try:
        from server.config import get_settings  # noqa: PLC0415
    except ImportError:  # no web server, so no poller
        return False
    settings = get_settings()
    return bool(
        settings.ISSUE_STAGES_ENABLED
        and settings.STAGE_POLLER_ENABLED
        and session.status != "failed"
        and not _dropped(session, True)  # not owed, rejected or discarded
    )


class _LeasedHttp:
    """The handoff transport: every POST confirms the emit lease first (#1234)."""

    def __init__(self, http: Any, confirm: Callable[[], None]) -> None:
        self._http, self._confirm, self._sent = http, confirm, False

    def post(self, *args: Any, **kwargs: Any) -> Any:
        try:
            self._confirm()
        except EmitInProgressError as exc:
            raise PostRefused(sent=self._sent) from exc
        self._sent = True
        return self._http.post(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:  # ``get`` passes through, if there is one
        return getattr(self._http, name)


def _keeps(written: Any, stored: Any) -> bool:
    """True when ``written`` still holds everything in the JSON value ``stored``."""
    if isinstance(stored, dict):
        return isinstance(written, dict) and all(
            key in written and _keeps(written[key], value) for key, value in stored.items()
        )
    if isinstance(stored, list):
        return (
            isinstance(written, list)
            and len(written) == len(stored)
            and all(map(_keeps, written, stored))
        )
    return bool(written == stored)


class _LeasedProvider:
    """A git provider whose issue writes each confirm the emit lease first (#1234)."""

    _WRITES = frozenset({"remove_labels", "apply_labels", "add_comment"})

    def __init__(self, provider: Any, confirm: Callable[[], None]) -> None:
        self._provider, self._confirm = provider, confirm
        self._refused: EmitInProgressError | None = None

    def _check(self) -> None:
        # Latched: sync_stage_label swallows a refused removal, so later writes must too.
        if self._refused is None:
            try:
                self._confirm()
            except EmitInProgressError as exc:
                self._refused = exc
        if self._refused is not None:
            raise self._refused

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._provider, name)
        if name not in self._WRITES:
            return attr

        async def write(*args: Any, **kwargs: Any) -> Any:
            await asyncio.to_thread(self._check)
            return await attr(*args, **kwargs)

        return write


class PlanSession(BaseModel):
    """All working state for one plan as it moves through the pipeline."""

    session_id: str
    status: SessionStatus = "ingested"
    plan: NormalizedPlan
    # Multi-tenancy (#308): the tenant this session belongs to, resolved from the
    # X-Tenant-Id header at intake when PFACTORY_MULTI_TENANT is on. Defaults to
    # "default" so single-tenant behaviour (and old persisted sessions) are
    # unchanged.
    tenant_id: str = "default"
    # #968: the session's org, stamped at intake from its project; None = derive at read time.
    org_id: str | None = None
    # Factory#1960: who started the session, stamped at intake; None = unknown.
    originator: str | None = None
    agent_identity: str | None = None
    # RFC-0010: the target repo this plan changes, captured at ingest so the
    # reconnaissance stage (Phase 2) can read it during process(). Today `repo`
    # was only known at emit; threading it here lets planning be code-aware.
    # `base_ref` defaults to the repo's default branch when omitted.
    repo: str | None = None
    # #1224: `repo` matched a configured project at intake; see `target_repo`.
    repo_configured: bool = False
    base_ref: str | None = None
    provider: str = "github"
    project_id: str | None = None
    stage_state: dict[str, Any] | None = None
    issue_stage_requested: bool = False
    # The first stage setup is still to be done: the poller retries it (#1234).
    bootstrap_owed: bool = False
    # The authored text a reject refused; blocks a draft PR until it differs (#1238).
    rejected_text: str | None = None
    # The repo the epic was emitted to (#1775). Kept apart from `repo`, the
    # analysed target, because the two can differ and the emitted-epic key must
    # name the repo the epic issue actually lives in.
    emit_repo: str | None = None
    epic: EpicPlan | None = None
    artifacts: list[SynthesizedArtifact] = Field(default_factory=list)
    review: PlanReview | None = None
    annotation: AnnotationResult | None = None  # honoured doc + suggested edits (#D)
    # Why this session was abandoned (#360): {actor, reason, at, from_status}.
    # A discard leaves no plan, no review and no emitted issue behind, so unlike
    # every other terminal path there is no artefact that explains itself — this
    # dict IS the record.
    discard: dict | None = None
    # Exception class name when process() raised; status is then "failed" (#862).
    process_error: str | None = None
    original_filename: str = ""  # the uploaded document's name, for rendering
    selected_category: str = ""  # category the user chose at intake (#E)
    selected_template: str = ""  # template the user chose — its policy IS enforced (#E)
    suggested_template: str = ""  # best keyword match — informational only
    emit_result: dict | None = None
    docs_result: list[dict] | None = None  # docs emit per-target results (P1)
    contract_result: dict | None = None  # RFC-0002 signed Task Contract v2 emit (#65)
    contract_emit_record: dict[str, Any] | None = None
    contract_emit_records: dict[str, dict[str, Any]] = Field(default_factory=dict)
    source_artifacts: list[dict[str, str]] | None = None
    submission_id: str | None = None
    # RFC-0016 #190: object-store references (URIs, never blobs) to the plan's
    # emitted documents (plan/spec markdown + audit pack), uploaded best-effort
    # on terminal emit and mirrored onto the durable job_states `artifacts[]`.
    artifact_refs: list[dict] = Field(default_factory=list)
    # RFC-0007 (#86): human-verified access curation. `access_approvals` maps a
    # resource -> approval record (applied at the next emit); `access_audit` is the
    # append-only RFC-0001a curation trail (refs only, never secrets).
    access_approvals: dict = Field(default_factory=dict)
    access_audit: list = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    # PARR correlation chain (#47): pfactory.session_id → issue# → aifactory.task_id.
    # `correlation_key` is the shared key (the emitted GitHub issue #, with a
    # synthetic `pf-<session_id>` fallback when no issue exists yet — e.g. a
    # rejected plan). The two ids below are the upstream/downstream links.
    correlation_key: str | None = None
    emitted_issue_number: int | None = None  # upstream link — the emitted epic issue#
    # RFC-0011 hard tier (AIFactory#874): the ORIGIN issue this plan was raised
    # from, when it arrived via from-issue intake. Distinct from
    # `emitted_issue_number` (the epic PFactory *creates*) — this is the issue a
    # human filed, and it is what `correlation_key_for` keys on so plan → code →
    # verify thread back to the request rather than to PFactory's own output.
    # None for every other channel (portal/CLI/MCP), which keeps prior behaviour.
    origin_issue_number: int | None = None
    aifactory_task_id: str | None = None  # downstream link — the handed-off task

    # Token usage accumulated across the run's LLM seams (#60). Zero by default —
    # the pipeline is deterministic unless an LLM is supplied — and surfaced as
    # the additive `usage` block on the completion event (CFactory Tokens page).
    usage: PlanUsage = Field(default_factory=PlanUsage)

    # #998: what AIFactory/TFactory reported back for this plan (handbacks,
    # unverified criteria, actual cost); None until a completion event arrives.
    downstream: ContractSyncState | None = None

    # Factory#273 intake injection-scan verdict: {"verdict": pass|flagged|skipped,
    # "reason": str}. None until classification runs; surfaced on the completion
    # event so CFactory can display it. A `flagged` verdict forces tier=hard
    # (blocking human review) via route_tier — see _detect_and_plan_type.
    injection_scan: dict | None = None

    # The shared-store row version this copy was read at (#758): 0 for a
    # session never stored, None when unknown (listed, or imported by another
    # replica). Private, so payloads and the JSON mirror are unchanged. It
    # lives on the copy rather than in a dict keyed by id, because two copies
    # of one session in the same process (a long process() and a human's
    # approve) must not be able to overwrite each other either.
    _store_version: int | None = PrivateAttr(default=None)
    # The payload that version was read or written as: the base of a merge (#1234).
    _store_raw: str | None = PrivateAttr(default=None)
    # ``usage`` is cumulative across re-runs (cost reporting); the ceiling bounds
    # one ``process()`` run, so it counts from the total seen when that run began.
    _run_base_tokens: int = PrivateAttr(default=0)

    def run_tokens(self) -> int:
        return self.usage.total_tokens - self._run_base_tokens

    def record_usage(self, usage: PlanUsage | None) -> None:
        """Fold an LLM call's usage into the run total (no-op for ``None``)."""
        self.usage.add(usage)
        check_ceiling(self.run_tokens())  # #1008: over budget -> stop the run

    def board_state(self) -> BoardColumn:
        return board_state(self.status, self.review)

    def _review_summary(self) -> dict | None:
        """Compact per-lens verdict for the cockpit (CFactory#245).

        ``gates_passed`` alone tells a consumer THAT a plan is blocked but not
        WHY, so CFactory could only render an enabled Approve button and let the
        click 409 with a lens name the card never showed. This carries the
        per-lens scores and their findings so the button can be disabled with
        the reason attached, before the click.

        Deliberately not the whole PlanReview: the lens list is short, but
        findings carry ``detail`` prose and citations that no cockpit control
        needs. ``aggregate_score`` IS included and is explicitly NOT the test --
        every lens must clear ``threshold`` individually, which is why the
        refusal message says so. A consumer reading the aggregate as the verdict
        would disagree with the server that produced it.
        """
        if self.review is None:
            return None
        return {
            "gates_passed": self.review.gates_passed,
            "threshold": self.review.threshold,
            "aggregate_score": self.review.aggregate_score,
            "lenses": [
                {
                    "lens": ls.lens,
                    "score": ls.score,
                    "findings": [
                        {"title": f.title, "severity": f.severity, "blocking": f.blocking}
                        for f in ls.findings
                    ],
                }
                for ls in self.review.lenses
            ],
        }

    def _downstream_summary(self) -> dict[str, Any] | None:
        d = self.downstream
        if d is None:
            return None
        ce = self.epic.cost_estimate if self.epic else None
        return {
            "handback_count": d.handback_count,
            "unverified_criteria": d.unverified_criteria,
            "actual_cost_usd": d.actual_cost_usd,
            # monthly cloud estimate vs one-time build/verify token spend: not comparable, no ratio.
            "estimated_cost_usd": ce.monthly_usd if ce and ce.lines else None,
        }

    @property
    def target_repo(self) -> str | None:
        """The repo to report (#1224); None unless it matched a configured project.

        An issue intake alone does not count: its caller types `repo` and nothing checks it.

        CFactory decides who may see a work item from it, so never guess it.
        """
        if not self.repo_configured:
            return None
        value = (self.repo or "").strip()
        head, sep, tail = value.partition(":")
        if sep and head.lower() == self.provider != GITHUB:
            value = tail  # ingest-approved keeps the caller's text: qualify once, not twice
        ref = parse_repo_ref(qualify_repo(self.provider, value))
        if ref is None:
            return None
        provider, path = ref
        # The same slash and `.git` trimming authorization matched with (canonical_repo_ref).
        path = path.rstrip("/").removesuffix(".git").strip("/")
        parts = path.split("/")
        # ":" is a URL, an SSH form or a second provider prefix.
        if ":" in path or "@" in path or len(parts) < 2 or not all(parts):  # noqa: PLR2004 - owner/name
            return None
        return qualify_repo(provider, path)

    def summary(self) -> dict:
        return {
            "session_id": self.session_id,
            "project_id": self.project_id,
            "tenant_id": self.tenant_id,
            "title": self.plan.title,
            "repo": self.target_repo,
            "status": self.status,
            "board_state": self.board_state(),
            "target_kind": self.plan.target_kind,
            "plan_type": self.plan.plan_type,
            "children": len(self.epic.children) if self.epic else 0,
            "gates_passed": self.review.gates_passed if self.review else None,
            # CFactory#245: the per-lens detail behind `gates_passed`.
            "review": self._review_summary(),
            "created_at": self.created_at,
            "correlation_key": self.correlation_key,
            "issue_number": self.emitted_issue_number,
            "origin_issue_number": self.origin_issue_number,
            "aifactory_task_id": self.aifactory_task_id,
            "injection_scan": self.injection_scan,
            "downstream": self._downstream_summary(),
        }

    @model_validator(mode="after")
    def _mark_old_reject(self) -> PlanSession:
        """A session rejected before #1238 gets its mark when it is loaded."""
        if self.status == "rejected" and self.rejected_text is None:
            self.rejected_text = _authored(self.plan)
        return self


class PlanServiceError(RuntimeError):
    """Raised for invalid session ids or out-of-order stage calls.

    Verified safe to return to the client verbatim (Factory#718): every raise
    site in this module passes a developer-written literal, never an inner
    exception. ``client_message`` opts this type into
    :func:`client_errors.client_error`, so that trust is enforced by a type
    check at the read site rather than by every route remembering not to
    change it.
    """

    @property
    def client_message(self) -> str:
        return str(self)


class UserApprovalRequiredError(PlanServiceError):
    """A live MCP emit lacks a valid authenticated user approval."""


class ArtifactSessionError(PlanServiceError):
    """An approved artifact session cannot be edited or reprocessed."""


def _criterion_id(title: str) -> str:
    """The ``AC#N`` a suggestion's title names, or "" when it names none."""
    match = re.search(r"AC#\d+", title or "")
    return match.group(0) if match else ""


class PlanInputError(PlanServiceError):
    """A human's edit was rejected: bad shape or empty required field (#692).

    Split from the base so the route can answer 400 for "you sent something
    invalid" while still answering 404 for "no such session". Both carry a
    developer-written literal, so both stay safe to return verbatim.
    """


class ArtifactProjectError(PlanInputError):
    """An artifact session lost its registered project binding."""


class SessionNotDeletableError(PlanServiceError):
    """A delete was asked for a session that is not in a deletable state (#798).

    Split from :class:`PlanInputError` so the route answers 409 for "this session
    exists but cannot be deleted yet" and 404 for "no such session", **without**
    reading the exception's message to tell them apart. String-sniffing a status
    out of `str(exc)` is what Gate 5's ``raw-exception-in-response`` bans, and it
    breaks silently the moment a message is reworded.
    """


class EmitInProgressError(PlanServiceError):
    """A live emit of this session is running, or cannot be ruled out (#758).

    Raised when another thread or replica holds the emit, and also when the
    shared store cannot be asked (fail closed): a refused emit costs a retry, a
    duplicate epic costs a manual cleanup. Routes answer 409.
    """


class StaleSessionError(PlanServiceError):
    """This copy of a session is older than the stored row (#758).

    Another replica, or another request in this one, wrote the session after
    this copy was read, so saving it would silently undo that write. Routes
    answer 409; the caller reloads and retries.
    """


class StatusMismatchError(PlanServiceError):
    """The session does not have the status the caller expected (#1271). Routes answer 409."""

    def __init__(self, session_id: str, status: str, expected: str) -> None:
        super().__init__(f"session {session_id!r} is {status!r}, not {expected!r}")
        self.status = status
        self.expected = expected


class PlanMismatchError(PlanServiceError):
    """The plan is not the version the caller read (#1316). Routes answer 409."""

    def __init__(self, session: PlanSession) -> None:
        super().__init__(f"the plan of session {session.session_id!r} changed; read it again")
        self.status = session.status
        self.plan_version = plan_version(session)


class SessionStoreError(Exception):
    """The shared session store did not take a write (#1246). Routes answer 503.

    Deliberately not a :class:`PlanServiceError`: the routes map those to 400 and 404.
    """

    @property
    def client_message(self) -> str:
        return str(self)


# Waits before the retries of a write that records what already exists outside (#1246).
_SAVE_RETRY_DELAYS = (0.2, 0.5)


# A session may be deleted only from these statuses (#798). Deliberately NOT
# `plan.completion.TERMINAL_STATUSES` — that set also includes "emitted", and
# an emitted session's record IS the audit trail for the real GitHub epics and
# issues it produced. Reusing TERMINAL_STATUSES here would let a caller delete
# that audit trail; only an abandoned (`discarded`) or refused (`rejected`)
# session, which produced nothing, is safe to remove outright.
DELETABLE_STATUSES = frozenset({"discarded", "rejected"})


logger = logging.getLogger(__name__)


# Process-wide cache of the durable store, keyed by DATABASE_URL. Every
# PlanService shares ONE store (hence one background loop + one connection
# pool), matching production (a single shared Postgres) and — critically —
# preventing the test suite from spawning a fresh loop/pool per PlanService
# instance (which would exhaust Postgres connections + balloon runtime).
_JOB_STORE_CACHE: dict[str, object] = {}
_JOB_STORE_LOCK = threading.Lock()


def _start_row_renewal(store: Any, sid: str, stamp: str, interval: float) -> threading.Event:
    """Renew a held row's lease until the returned event is set (#1223)."""
    stop = threading.Event()

    def _run() -> None:
        while not stop.wait(interval):
            try:
                if not store.heartbeat(sid, holder=stamp):
                    return
            except Exception:  # noqa: BLE001 - retry on the next tick
                logger.warning("failed to renew the held row of %s", sid, exc_info=True)

    threading.Thread(target=_run, name="held-row-renew", daemon=True).start()
    return stop


def _holder(session_id: str) -> str | None:
    """The grant stamp this context holds on ``session_id``'s row, if any."""
    grant = _RUN_GRANT.get()
    return grant[1] if grant and grant[0] == session_id else None


def _resolve_job_store() -> object | None:
    """Return the shared durable job-state store, or ``None`` (in-memory path).

    Returns a process-wide singleton :class:`server.jobstore.JobStateStore`
    (cached by ``DATABASE_URL``) when the env var is set and the web-server DB
    layer is importable (the normal in-cluster case). Returns ``None`` — and
    logs a clear not-multi-replica-safe warning — when ``DATABASE_URL`` is unset
    (single-pod dev) or the SQLAlchemy-backed store cannot be imported (e.g. the
    dependency-light backend test venv). Never raises: a store-construction
    hiccup degrades to the in-memory path rather than breaking the pipeline.
    """
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        logger.warning(
            "PFactory plan state is IN-MEMORY (DATABASE_URL unset): NOT "
            "multi-replica safe and lost on restart. Set DATABASE_URL to a "
            "shared Postgres for durable, multi-replica admission (RFC-0016)."
        )
        return None
    with _JOB_STORE_LOCK:
        cached = _JOB_STORE_CACHE.get(url)
        if cached is not None:
            return cached
        try:
            # Deferred + optional: server.jobstore (SQLAlchemy-backed) is not
            # importable in the dependency-light backend venv, so this import
            # MUST stay inside the guard (PLC0415 is intentional here).
            from server.jobstore import (  # noqa: PLC0415
                JobStateStore,
            )

            store = JobStateStore()
            # Verify the store can actually serve requests (DB reachable +
            # job_states table migrated). If not — e.g. a process that set
            # DATABASE_URL but never ran migrations — close it and fall back to
            # the in-memory path rather than failing every transition (RFC-0016
            # graceful-degradation). This keeps unit tests that point at a bare
            # Postgres green and matches the conventions' fallback intent.
            if not store.is_ready():
                store.close()
                logger.warning(
                    "DATABASE_URL is set but the job_states table is not "
                    "ready (DB unreachable or migrations not applied); using "
                    "the IN-MEMORY path, which is NOT multi-replica safe "
                    "(RFC-0016). Run `alembic upgrade head`."
                )
                return None
            _JOB_STORE_CACHE[url] = store
            logger.info(
                "PFactory plan state is DURABLE: backed by the shared "
                "job_states table (RFC-0016 #217)."
            )
            return store
        except Exception as exc:  # noqa: BLE001 — degrade to in-memory, never fatal
            logger.warning(
                "DATABASE_URL is set but the durable job-state store is "
                "unavailable (%s); falling back to the IN-MEMORY path, which is "
                "NOT multi-replica safe (RFC-0016).",
                exc,
            )
            return None


class SessionStore(Protocol):
    """What :class:`PlanService` needs of the shared session store (#755).

    Structural, so the real ``PlanSessionStore`` and a test fake both satisfy
    it without importing the web-server DB layer here (this module must import
    cleanly in the dependency-light backend venv).
    """

    def get(self, session_id: str) -> tuple[str, int] | None:
        """The stored payload and its row version, or None."""
        ...

    def list_payloads(self, *, tenant_id: str | None = ...) -> list[str]: ...

    def upsert(  # noqa: PLR0913 - the columns a row write takes
        self,
        session_id: str,
        *,
        payload: str,
        seq: int,
        tenant_id: str | None,
        expected_version: int,
        holder: str | None = ...,
    ) -> int | None:
        """Compare-and-set write (#758); the new version, or None on conflict.

        ``expected_version`` 0 inserts a new row (None if it already exists);
        a positive value updates only a row still at that version.
        """
        ...

    def acquire_emit_lease(self, session_id: str, owner: str, ttl_seconds: int) -> bool: ...

    def renew_emit_lease(self, session_id: str, owner: str, ttl_seconds: int) -> bool: ...

    def release_emit_lease(self, session_id: str, owner: str) -> None: ...

    def delete_if_lease_owner(self, session_id: str, owner: str) -> bool:
        pass

    def stamp_org(self, session_id: str, org_id: str) -> str | None:
        """Write-once org stamp outside payload/version (#968); returns stored org or None."""
        ...

    def org_stamp(self, session_id: str) -> str | None:
        """One session's persisted lazy org stamp, or None (#968)."""
        ...

    def org_stamps(self) -> dict[str, str]:
        """Every persisted lazy ``session_id -> org_id`` stamp (#968)."""
        ...

    def next_seq(self) -> int: ...

    def session_ids(self) -> set[str]: ...

    def delete(self, session_id: str) -> bool:
        """Remove the row; True when one was removed (#798)."""

    def is_ready(self) -> bool: ...

    def close(self) -> None: ...


def _seq_of(session_id: str) -> int:
    """The numeric prefix of a ``NNN-slug`` session id, or 0.

    Stored alongside the payload so ``next_seq()`` can allocate the next id
    with ``max(seq)+1`` in one transaction (#755). A hand-made id with no
    numeric prefix simply never raises the high-water mark.
    """
    head = session_id.split("-", 1)[0]
    return int(head) if head.isdigit() else 0


_EMIT_LEASE_TTL_DEFAULT = 1800
# The artifact-intake claim is short and renewed while held, so a killed
# process frees it in about a minute instead of 30 (#1115).
_ARTIFACT_CLAIM_TTL = 60
_ARTIFACT_BUSY = "artifact intake in progress; retry"


def _emit_lease_ttl() -> int:
    """``PFACTORY_EMIT_LEASE_TTL_SECONDS``, or 1800 when unset or invalid (#758).

    The lease outlives any observed live emit (minutes, #725) and expires on
    its own if the holder dies, so a crashed pod blocks a session for at most
    this long.
    """
    raw = os.environ.get("PFACTORY_EMIT_LEASE_TTL_SECONDS", "").strip()
    try:
        ttl = int(raw)
    except ValueError:
        return _EMIT_LEASE_TTL_DEFAULT
    return ttl if ttl > 0 else _EMIT_LEASE_TTL_DEFAULT


@contextmanager
def _artifact_claim_lock(lock: threading.Lock) -> Iterator[None]:
    if not lock.acquire(timeout=1.0):
        raise EmitInProgressError(_ARTIFACT_BUSY)
    try:
        yield
    finally:
        lock.release()


def _start_claim_renewal(store: SessionStore, claim_id: str, owner: str) -> threading.Event:
    """Renew the claim lease every TTL/3 until the returned event is set (#1115)."""
    stop = threading.Event()
    ttl = _ARTIFACT_CLAIM_TTL

    def _run() -> None:
        while not stop.wait(ttl / 3):
            try:
                held = store.renew_emit_lease(claim_id, owner, ttl)
            except Exception:  # noqa: BLE001 - retry on the next tick
                logger.warning("artifact claim renewal failed", exc_info=True)
                continue
            if not held:
                if not stop.is_set():
                    logger.warning("artifact claim lost; renewal stopped")
                return

    threading.Thread(target=_run, name="artifact-claim-renew", daemon=True).start()
    return stop


def _warn_if_multi_replica_without_store(store: SessionStore | None) -> None:
    """Shout when this process is one of several with no shared store (#755).

    The pre-existing WARNING about the in-memory path was logged throughout the
    prod incident and nobody saw it, so this is an ERROR naming the
    consequence. With PFACTORY_REQUIRE_SHARED_STORE=1 it refuses to start
    instead, so the KEDA pin can be lifted against a guarantee rather than a
    hope.
    """
    if store is not None:
        return
    try:
        replicas = int(os.environ.get("PFACTORY_REPLICA_COUNT", "1").strip() or "1")
    except ValueError:
        replicas = 1
    if replicas <= 1:
        return
    message = (
        f"PFACTORY_REPLICA_COUNT={replicas} but plan sessions are PER-PROCESS: "
        "writes on this replica will be invisible to the others and session "
        "ids can collide (#755). Set DATABASE_URL to a shared Postgres and "
        "run `alembic upgrade head`, or pin the deployment to one replica."
    )
    require = os.environ.get("PFACTORY_REQUIRE_SHARED_STORE", "").strip().lower()
    if require in ("1", "true", "yes", "on"):
        raise RuntimeError(message)
    logger.error(message)


_SESSION_STORE_CACHE: dict[str, SessionStore] = {}
# URLs whose store could not serve requests — do not rebuild one per service.
_SESSION_STORE_UNAVAILABLE: set[str] = set()
_SESSION_STORE_LOCK = threading.Lock()


def _resolve_session_store() -> SessionStore | None:
    """Return the shared plan-session store, or ``None`` (per-process path).

    The sibling of :func:`_resolve_job_store`, and degrades the same way: no
    ``DATABASE_URL``, an unimportable web-server DB layer, or an unmigrated
    table all fall back to the in-memory dict rather than failing a request.

    Without it, `_sessions` is per process: a write on one replica is invisible
    to the others until they restart (#755, measured in prod with 4 pods). The
    JSON mirror on the PVC does not close that gap — the volume is
    ReadWriteOnce/local-path, so replicas share it only while co-scheduled.
    """
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url or url in _SESSION_STORE_UNAVAILABLE:
        # Remembering the failure matters: without it every PlanService in a
        # process retries the connection and builds (then discards) a store.
        return None
    with _SESSION_STORE_LOCK:
        cached = _SESSION_STORE_CACHE.get(url)
        if cached is not None:
            return cached
        try:
            from server.jobstore import PlanSessionStore  # noqa: PLC0415

            store = PlanSessionStore()
            if not store.is_ready():
                # Close it: the instance owns an event loop, a thread and a
                # connection pool, and a process that builds many PlanServices
                # would leak all three per construction.
                store.close()
                _SESSION_STORE_UNAVAILABLE.add(url)
                logger.warning(
                    "DATABASE_URL is set but the plan_sessions table is not "
                    "ready (DB unreachable or migrations not applied); plan "
                    "sessions stay PER-PROCESS, which is NOT multi-replica "
                    "safe (#755). Run `alembic upgrade head`."
                )
                return None
            typed = cast("SessionStore", store)
            _SESSION_STORE_CACHE[url] = typed
            logger.info(
                "PFactory plan sessions are SHARED: backed by the plan_sessions table (#755)."
            )
            return typed
        except Exception as exc:  # noqa: BLE001 — degrade, never fatal
            _SESSION_STORE_UNAVAILABLE.add(url)
            logger.warning(
                "DATABASE_URL is set but the shared plan-session store is "
                "unavailable (%s); plan sessions stay PER-PROCESS, which is "
                "NOT multi-replica safe (#755).",
                exc,
            )
            return None


# #774: set by the web server only, whose SERVICE predates its boot migrations.
_DEFER_REPLICA_GUARD = False


def defer_replica_guard() -> None:
    """Move the multi-replica guard from construction to the post-migration attach (#774)."""
    global _DEFER_REPLICA_GUARD  # noqa: PLW0603 — a one-way process switch
    _DEFER_REPLICA_GUARD = True


def attach_stores_after_migrations() -> bool:
    """Give an already-built ``SERVICE`` its stores once migrations ran (#774, #777).

    The web server imports its routes, and so builds ``SERVICE``, before the
    lifespan hook applies migrations. On the first boot after a migration the
    tables were missing then, and the pod kept per-process sessions (#774) and
    an in-memory job store, which means no durable admission and no KEDA queue
    signal (#777), until a restart. Called once right after ``init_db()``, when
    no request can be in flight, so attaching is a plain assignment. Returns
    whether a session store is attached. Raises under
    PFACTORY_REQUIRE_SHARED_STORE=1 when there is still none.
    """
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return False
    # The one sanctioned retry: the table may exist now that migrations ran.
    _SESSION_STORE_UNAVAILABLE.discard(url)
    service = globals().get("SERVICE")
    if not isinstance(service, PlanService):
        return False  # not built yet: its lazy construction resolves normally
    if service._session_store is None:
        store = _resolve_session_store()
        if store is not None:
            with service._store_lock:
                service._session_store = store
                service._import_sessions_into_store()
            logger.info("plan sessions attached to the shared store after boot migrations (#774)")
    if service._job_store is None:
        # _resolve_job_store re-checks on every call; no unavailable mark to clear.
        job_store = _resolve_job_store()
        if job_store is not None:
            service._job_store = job_store
            logger.info(
                "plan state attached to the durable job-state store after boot migrations (#777)"
            )
    _warn_if_multi_replica_without_store(service._session_store)
    return service._session_store is not None


def _parse_criteria(criteria: list[dict[str, str]]) -> list[Criterion]:
    """Edited criteria from an HTTP client; raises on anything unusable."""
    if not criteria:
        raise PlanInputError("a plan needs at least one acceptance criterion")
    # A missing key is input, not a bug: indexing blind turned a malformed body
    # into a KeyError and a 500 (PR #696 review).
    for i, c in enumerate(criteria):
        missing = [k for k in ("id", "text") if k not in c]
        if missing:
            raise PlanInputError(
                f"criterion {i} is missing {' and '.join(missing)}; "
                "each criterion needs an 'id' and a 'text'"
            )
    return [Criterion(id=str(c["id"]), text=str(c["text"])) for c in criteria]


_P = ParamSpec("_P")
_R = TypeVar("_R")


class SessionFinalError(PlanServiceError):
    """The session is emitted or discarded and the action would change it (#1274)."""


def _plan_hash(epic: EpicPlan) -> str:
    """Names the issues an emit creates from ``epic``, to tell plan versions apart (#1296)."""
    text = [epic.epic_title, epic.epic_body] + [
        [c.key, c.title, c.body, c.acceptance_criteria] for c in epic.children
    ]
    return hashlib.sha256(json.dumps(text).encode()).hexdigest()


def _other_repo(stored: str | None, repo: str) -> bool:
    """Whether ``repo`` is not the ``stored`` one (#1296).

    Older emits stored the caller's spelling: a URL, ``github.com/o/n`` or ``.git``.
    A record with no repository (None or empty) matches any.
    """

    def key(value: str) -> str:
        text = value.strip().casefold().removeprefix("github:")
        # A URL may carry a port; "host:owner/name" is the SSH short form.
        sep = r"^([^/:]+):\d+/" if "://" in text else r"^([^/:]+):"
        text = re.sub(r"^(?:[a-z+]+://)?(?:[^/@]*@)?", "", text)
        text = re.sub(sep, r"\1/", text)
        text = re.sub(r"^(?:www\.)?github\.com/", "", text)
        return text.rstrip("/").removesuffix(".git")

    return stored is not None and stored != "" and key(stored) != key(repo)


def plan_version(session: PlanSession) -> str:
    """An id of what a caller read: the text, the status and the review (#1316).

    ``compute_hash`` alone leaves out ``raw_text``, which the review rules read, and
    an approval or a waiver does not change it.
    """
    review = session.review.model_dump(mode="json") if session.review else None
    plan = session.plan
    criteria = [[c.id, c.text] for c in plan.criteria]  # canonical_content joins them in lines
    content = [session.status, plan.canonical_content(), criteria, plan.raw_text, review]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


class PlanRevision(NamedTuple):
    """New text for a plan, parsed, and the version it may replace (#1316)."""

    plan: NormalizedPlan
    expected_version: str


def _parse_revision(session: PlanSession, text: str, expected_version: str | None) -> PlanRevision:
    """Parse ``text`` as its intake would. Raises :class:`PlanInputError`."""
    if not text.strip():
        raise PlanInputError("text cannot be empty")
    try:
        plan = ingest_text(
            text, source_channel=session.plan.source_channel, title=session.plan.title
        )
    except ValueError as exc:
        raise PlanInputError(str(exc)) from exc
    return PlanRevision(plan, expected_version or "")


def _stale_reuse(session: PlanSession, plan_hash: str, repo: str) -> str:
    """Why the issues this session already created cannot be reused, or "" (#1296).

    Child keys (C1, C2...) repeat between plans. A record from before #1296 has no
    hash and is taken to be this plan's.
    """
    epic = f"epic #{session.emitted_issue_number or (session.emit_result or {}).get('epic_number')}"
    if _other_repo(session.emit_repo, repo):
        # An emitted session cannot be discarded (#1274).
        again = (
            "submit the plan as a new session"
            if session.status == "emitted"
            else "discard this session and submit the plan again"
        )
        return (
            f"{epic} was already created in {session.emit_repo}; this session cannot emit "
            f"to {repo}. Emit to {session.emit_repo}, or {again}."
        )
    if (session.emit_result or {}).get("plan_hash") not in (None, plan_hash):
        return (
            f"{epic} in {session.emit_repo or repo} and its child issues were created from "
            "an earlier version of this plan. Close them there, discard this session and "
            "submit the plan again."
        )
    return ""


def _refuse_final(
    session: PlanSession, what: str, statuses: frozenset[str] = _FINAL_STATUSES
) -> None:
    if session.status in statuses:
        raise SessionFinalError(
            f"session '{session.session_id}' is {session.status}; {what} no longer apply"
        )


_DISCARDED = frozenset({"discarded"})


def _refuse_accepted(session: PlanSession) -> None:
    """A stop never undoes a plan that was accepted (CFactory #584)."""
    if session.status in ("approved", "emitted"):
        raise StatusMismatchError(session.session_id, session.status, "not approved")


def _one_action_at_a_time(
    action: Callable[Concatenate[PlanService, str, _P], _R],
) -> Callable[Concatenate[PlanService, str, _P], _R]:
    """One person's action per session at a time in this process (#1258).

    The routes run these in threads. The lock spans read, change and save, so a
    second action reads what the first one saved. Other replicas are still kept
    out by the row hold and the store version.
    """

    @wraps(action)
    def locked(self: PlanService, session_id: str, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self._action_lock(session_id):
            return action(self, session_id, *args, **kwargs)

    return locked


class PlanService:
    """Orchestrator for plan sessions, with durable + disk-backed persistence.

    The working store is in-memory for speed/testability. Two durability layers
    sit alongside it:

      - RFC-0016 (#217): when ``DATABASE_URL`` is set, every state transition is
        mirrored into a shared Postgres ``job_states`` row and the admission
        cap/queue is granted via a ``SELECT ... FOR UPDATE`` transaction, so
        state survives a restart and is consistent across replicas. When
        ``DATABASE_URL`` is unset the in-memory path is used and a clear
        not-multi-replica-safe warning is logged.
      - The legacy opt-in (``PFACTORY_PLAN_PERSIST``) JSON disk mirror still
        works for single-pod dev that wants restart survival without a database.
    """

    def __init__(
        self,
        *,
        store_dir: Path | None = None,
        persist: bool | None = None,
        job_store: object | None = None,
        session_store: SessionStore | None = None,
    ) -> None:
        self._disabled_sources_resolver: Callable[[str], tuple[set[str], set[str]]] | None = None
        self._sessions: dict[str, PlanSession] = {}
        # RFC-0016 (#217): process() now runs in a worker thread (see
        # `process_async`), so concurrent offloaded runs mutate the shared
        # `_sessions` store + the `_next_seq` counter from different threads.
        # This lock guards every mutation of `_sessions` / persistence / the
        # sequence so the store cannot be corrupted or collide on the seq. It is
        # a plain re-usable mutex (held only for the brief dict/disk write, never
        # across the long pipeline body) — minimal and correct.
        self._store_lock = threading.Lock()
        # (store version, status) of each file this process wrote (#584).
        self._on_disk: dict[str, tuple[int, str]] = {}
        # One emit (issues or contract) per session at a time (#725). Emits run
        # in a worker thread, so without this a double-click would run two that
        # both see "no epic yet" and both create one. Per-process is enough:
        # replicaCount is pinned to 1.
        self._emit_locks: dict[str, threading.Lock] = {}
        # Weak: a lock goes when no action holds or waits for it.
        self._action_locks: WeakValueDictionary[str, threading.RLock] = WeakValueDictionary()
        # shortcut: does not survive a restart, single-process dev only (#968).
        self._org_stamps: dict[str, str] = {}
        # Strong references to shielded durable-admit tasks so a cancelled
        # caller cannot let the GC drop an in-flight worker before its thread
        # ends (#1168).
        self._detached_runs: set[asyncio.Task[Any]] = set()
        # Monotonic sequence counter (RFC-0016 #217). Was derived as
        # ``len(_sessions)+1`` at each call — a TOCTOU race under concurrent
        # ingests (two readers see the same length → identical seq → identical
        # plan_id → a lost session). A dedicated counter, bumped atomically under
        # the lock, never reuses a value. Seeded below from the loaded store so
        # the first id after a restart keeps the historical numbering.
        self._seq = 0
        self._persist = _persist_enabled() if persist is None else persist
        self._store_dir = store_dir or _default_store_dir()
        if self._persist:
            self._load_all()
        self._seq = len(self._sessions)

        # RFC-0016 (#217): durable, multi-replica-safe job-state store. When
        # ``DATABASE_URL`` is set we back the session lifecycle + the admission
        # cap/queue with a Postgres ``job_states`` row so state survives a
        # restart and is consistent across replicas. When it is unset we stay on
        # the in-memory path above and WARN that it is not multi-replica safe
        # (per apis/concurrency-conventions.md §1). An explicit ``job_store``
        # (tests) wins over auto-resolution.
        self._job_store = job_store if job_store is not None else _resolve_job_store()
        # #755: the authoritative, cross-replica copy of every session. None
        # keeps today's per-process behaviour (local dev, the CLI, tests).
        self._session_store: SessionStore | None = (
            session_store if session_store is not None else _resolve_session_store()
        )
        if self._session_store is not None:
            self._import_sessions_into_store()
        # #774: the web server builds SERVICE before its boot migrations, so it
        # runs the guard in attach_stores_after_migrations() instead.
        if not _DEFER_REPLICA_GUARD:
            _warn_if_multi_replica_without_store(self._session_store)

    # ── persistence (opt-in via PFACTORY_PLAN_PERSIST) ──────────────────

    def _load_all(self) -> None:
        """Repopulate ``_sessions`` from ``<store_dir>/*.json`` on startup.

        Best-effort: a missing dir yields an empty store; an unreadable or
        schema-incompatible file is skipped (logged), never fatal.
        """
        try:
            self._store_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("plan store dir unavailable (%s); running in-memory", exc)
            self._persist = False
            return
        for path in sorted(self._store_dir.glob("*.json")):
            try:
                session = PlanSession.model_validate_json(path.read_text())
                self._sessions[session.session_id] = session
            except Exception as exc:  # noqa: BLE001 — skip corrupt/old payloads
                logger.warning("skipping unreadable plan session %s: %s", path.name, exc)
        if self._sessions:
            logger.info("loaded %d persisted plan session(s)", len(self._sessions))

    def _action_lock(self, session_id: str) -> threading.RLock:
        with self._store_lock:
            return self._action_locks.setdefault(session_id, threading.RLock())

    def _save(self, session: PlanSession, *, mirror: bool = True, strict: bool = True) -> None:
        """Persist one session: shared store, then job-state row, then disk mirror.

        Raises :class:`StaleSessionError` (#758) when the shared row moved on, and
        :class:`SessionStoreError` (#1246) when the shared store did not take the
        write; nothing else is written then. ``strict=False`` logs that second
        case and goes on: only for a write that a later checked write of the same
        object covers, or one made while another error is already propagating.
        The job row and the disk mirror stay best-effort.
        """
        # The shared session row first (#755): it is what other replicas read,
        # so it must be written before we consider the transition visible.
        if not self._upsert_session(session):
            if not strict:
                return
            self._forget_refused(session)
            raise SessionStoreError("the plan could not be saved; retry")
        # Durable job-state row (RFC-0016 #217) — runs whether or not the
        # JSON disk mirror is enabled; a no-op when no durable store is set.
        if mirror:  # False: an edit has already written the row (#1209)
            self._mirror(session)
        if not self._persist:
            return
        # Serialise concurrent disk writes (RFC-0016 #217): two offloaded runs
        # writing the same/neighbouring session files must not interleave. The
        # lock is held only for this one session's atomic temp-write + rename.
        with self._store_lock:
            # A run that lost its grant may get here after the stop (#584),
            # or after a delete, which must not bring the file back.
            if session.session_id not in self._sessions:
                return
            version, status = session._store_version or 0, session.status
            written = self._on_disk.get(session.session_id)
            if written and (
                version < written[0]
                or (written[1] in _FINAL_STATUSES and status not in _FINAL_STATUSES)
            ):
                return
            try:
                self._store_dir.mkdir(parents=True, exist_ok=True)
                dest = self._store_dir / f"{session.session_id}.json"
                tmp = dest.with_suffix(".json.tmp")
                tmp.write_text(session.model_dump_json())
                tmp.replace(dest)
                self._on_disk[session.session_id] = (version, status)
            except Exception as exc:  # noqa: BLE001 — disk hiccup must not break a run
                logger.warning("failed to persist plan session %s: %s", session.session_id, exc)

    # ── durable job-state mirror (RFC-0016 #217) ────────────────────────

    def _save_after_effect(self, session: PlanSession, made: str) -> None:
        """Save what already exists outside PFactory: retry, then name it (#1246)."""
        for delay in (*_SAVE_RETRY_DELAYS, None):
            try:
                self._save(session)
                with self._store_lock:  # a failed try cached the pre-effect copy
                    self._sessions[session.session_id] = session
                return
            except SessionStoreError:
                if delay is None:
                    break
                time.sleep(delay)
            except StaleSessionError:
                logger.error("%s: not recorded on %s", made, session.session_id)
                raise
        logger.error("%s: not recorded on %s", made, session.session_id)
        raise SessionStoreError(
            f"{made} exists but the plan could not be saved; check it before repeating"
        )

    def _forget_refused(self, session: PlanSession) -> None:
        """Put the last stored copy back in the cache, so no read shows a refused write."""
        sid = session.session_id
        with self._store_lock:
            if self._sessions.get(sid) is not session:
                return
            if session._store_raw is not None:
                kept = PlanSession.model_validate_json(session._store_raw)
                kept._store_version = session._store_version
                kept._store_raw = session._store_raw
                self._sessions[sid] = kept
            elif not session._store_version:  # never stored, or only the disk copy
                del self._sessions[sid]

    def _upsert_session(self, session: PlanSession) -> bool:
        """Compare-and-set the session into the shared store (#758).

        Raises :class:`StaleSessionError`, after refreshing the cached copy,
        when the row moved on since this copy was read. False, with a log line,
        for any other store failure: :meth:`_save` decides what that means.
        """
        store = self._session_store
        if store is None:
            return True
        sid = session.session_id
        try:
            for attempt in reversed(range(4)):  # one write, then up to three merges
                payload = session.model_dump_json()
                version = store.upsert(
                    sid,
                    payload=payload,
                    seq=_seq_of(sid),
                    tenant_id=session.tenant_id,
                    # No version (a listed copy) only ever inserts (#1234).
                    expected_version=session._store_version or 0,
                    **({"holder": h} if (h := _holder(sid)) else {}),
                )
                if version is not None or not attempt or not self._adopt_feedback(store, session):
                    break
        except Exception as exc:  # noqa: BLE001 — a DB hiccup must not fail the request
            logger.warning("shared plan-session write failed for %s: %s", sid, exc)
            return False
        if version is None:
            # A missing row also fails the compare-and-set: tell the two apart.
            try:
                gone = store.get(sid) is None
            except Exception:  # noqa: BLE001 — cannot tell; report the common case
                gone = False
            if gone:
                with self._store_lock:
                    self._sessions.pop(sid, None)
                raise StaleSessionError(f"session {sid!r} was deleted on another replica")
            self._load_from_store(sid)
            raise StaleSessionError(
                f"session {sid!r} was changed by another replica; reload and retry"
            )
        session._store_version = version
        session._store_raw = payload
        return True

    @staticmethod
    def _adopt_feedback(store: SessionStore, session: PlanSession) -> bool:
        """Take the stored ``downstream`` when only a callback moved the row (#1234).

        True when ``session`` may be written again. Never for a copy that changed
        ``downstream`` itself, or when anything else differs from what it read.
        """
        if session._store_raw is None:
            return False
        try:
            row = store.get(session.session_id)
            if row is None:
                return False
            base = PlanSession.model_validate_json(session._store_raw)
            stored = PlanSession.model_validate_json(row[0])
            raw = json.loads(row[0])
        except Exception:  # noqa: BLE001 - report the conflict instead
            logger.warning("could not merge %s", session.session_id, exc_info=True)
            return False
        # Merge only if this model writes back every stored field unchanged (so a
        # newer replica's field is never dropped) and reads the stored and base
        # rows as equal apart from ``downstream`` (so an added default is no change).
        rest = {"downstream"}
        if (
            not _keeps(stored.model_dump(mode="json"), raw)
            or session.downstream != base.downstream
            or stored.model_dump(exclude=rest) != base.model_dump(exclude=rest)
        ):
            return False
        session.downstream = stored.downstream
        session._store_raw, session._store_version = row
        return True

    @staticmethod
    def _insert_new(store: SessionStore, session: PlanSession) -> None:
        """Insert a session not yet in the store; a row already there stands.

        Sets the copy's version only when it inserted. May raise a store
        error; the caller decides whether that matters.
        """
        version = store.upsert(
            session.session_id,
            payload=session.model_dump_json(),
            seq=_seq_of(session.session_id),
            tenant_id=session.tenant_id,
            expected_version=0,
        )
        if version is not None:
            session._store_version = version
            session._store_raw = session.model_dump_json()

    def _import_sessions_into_store(self) -> None:
        """One-shot: copy sessions already on disk into the shared store (#755).

        A deployment that gains DATABASE_URL would otherwise start with an
        empty table while its sessions sit on the PVC. Keyed by session_id and
        skipping ids already stored, so running it on every boot is a no-op
        after the first. Best-effort: never raises, never overwrites a row that
        another replica may have advanced.
        """
        store = self._session_store
        if store is None or not self._sessions:
            return
        try:
            existing = store.session_ids()
        except Exception as exc:  # noqa: BLE001
            logger.warning("shared plan-session import skipped (%s)", exc)
            return
        imported = 0
        for session in list(self._sessions.values()):
            if session.session_id in existing:
                continue
            try:
                self._insert_new(store, session)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "shared plan-session import failed for %s: %s", session.session_id, exc
                )
                continue
            if session._store_version is not None:  # None: another replica inserted it first
                imported += 1
        if imported:
            logger.info("imported %d on-disk plan session(s) into the shared store", imported)

    def _mirror(self, session: PlanSession) -> None:
        """Mirror a session's current lifecycle into the durable store.

        Best-effort and never raises: the durable row is the source of truth
        for cross-replica admission + restart recovery, but a transient DB
        hiccup must not break the request (the in-memory session still drives
        the response). A no-op when no durable store is configured.

        Maps the session's native status -> canonical lifecycle in the store
        (see ``server.jobstore.lifecycle``), and carries the terminal payload
        (``result`` / ``error`` / ``usage``) so a terminal row is complete.
        """
        store = self._job_store
        if store is None or _HELD_ROW.get() == session.session_id:
            return
        result: dict | None = None
        error: str | None = None
        if session.status == "emitted":
            result = session.emit_result or session.contract_result or {}
        elif session.status == "rejected":
            result = {"rejected": True}
            error = "plan rejected at review"
        try:
            written = cast(Any, store).mirror_unless_running(
                session.session_id,
                service_status=session.status,
                holder=_holder(session.session_id),
                correlation_key=session.correlation_key or session.emitted_issue_number,
                result=result,
                error=error,
                usage=session.usage.model_dump() if session.usage else None,
                artifacts=session.artifact_refs or None,
                tenant_id=session.tenant_id,
            )
            if not written:
                logger.info("row of %s is held by another grant; not moved", session.session_id)
        except Exception as exc:  # noqa: BLE001 — durable mirror is best-effort
            logger.warning(
                "failed to mirror plan session %s to the durable store: %s",
                session.session_id,
                exc,
            )

    # ── ingest ─────────────────────────────────────────────────────────

    def _store(self, plan: NormalizedPlan, *, issue_stage_requested: bool = False) -> PlanSession:
        session = PlanSession(
            session_id=plan.plan_id, plan=plan, issue_stage_requested=issue_stage_requested
        )
        session._store_version = 0  # new: insert, and refuse if the id is taken
        # Guard the shared-store insertion so a concurrent offloaded run (or a
        # concurrent ingest) cannot lose this session via a non-atomic dict
        # write (RFC-0016 #217). `_save` takes the lock separately afterwards.
        with self._store_lock:
            self._sessions[session.session_id] = session
        return session  # the caller saves: one write, so an ingest is all or nothing

    def ingest_text(
        self,
        text: str,
        *,
        title: str | None = None,
        channel: str = "portal",
        category: str = "",
        template: str = "",
        repo: str | None = None,
        repo_configured: bool = False,
        base_ref: str | None = None,
        provider: str = "github",
        project_id: str | None = None,
        autonomy_tier: str | None = None,
        origin_issue_number: int | None = None,
        tenant_id: str = "default",
        org_id: str | None = None,
        originator: str | None = None,
        agent_identity: str | None = None,
        issue_stage_requested: bool = False,
    ) -> PlanSession:
        plan = ingest_text(text, source_channel=channel, title=title, seq=self._next_seq())
        # RFC-0011: carry the label-driven difficulty tier from intake so process()
        # can route hard and emit can override the contract blocks (#182).
        plan = _carry_tier(plan, autonomy_tier)
        session = self._store(plan, issue_stage_requested=issue_stage_requested)
        session.tenant_id = tenant_id or "default"  # #308: stamp at intake
        session.org_id = org_id or None  # #968: stamp at intake
        session.originator = originator or None
        session.agent_identity = agent_identity or None
        session.selected_category = category
        session.selected_template = template
        session.repo = repo or None  # RFC-0010: target repo for reconnaissance
        session.repo_configured = repo_configured
        session.base_ref = base_ref or None
        session.provider = provider
        session.project_id = project_id
        # RFC-0011 hard tier (AIFactory#874): record the origin issue and resolve
        # the correlation key NOW rather than at emit, so the chain back to the
        # filed issue is observable from the moment the session exists (and a
        # session that never reaches emit still carries it).
        session.origin_issue_number = origin_issue_number
        if origin_issue_number is not None:
            session.correlation_key = correlation_key_for(session)
        session.bootstrap_owed = issue_stage_requested  # only with the whole intake (#1234)
        self._save(session)
        return session

    def ingest_bytes(
        self,
        data: bytes,
        *,
        filename: str,
        title: str | None = None,
        channel: str = "portal",
        category: str = "",
        template: str = "",
        repo: str | None = None,
        repo_configured: bool = False,
        base_ref: str | None = None,
        autonomy_tier: str | None = None,
        tenant_id: str = "default",
        org_id: str | None = None,
        originator: str | None = None,
        agent_identity: str | None = None,
    ) -> PlanSession:
        plan = ingest_bytes(
            data,
            filename=filename,
            source_channel=channel,
            title=title,
            seq=self._next_seq(),
        )
        plan = _carry_tier(plan, autonomy_tier)  # RFC-0011 (#182)
        session = self._store(plan)
        session.tenant_id = tenant_id or "default"  # #308: stamp at intake
        session.org_id = org_id or None  # #968: stamp at intake
        session.originator = originator or None
        session.agent_identity = agent_identity or None
        session.original_filename = filename  # preserve for honouring the doc (#D)
        session.selected_category = category
        session.selected_template = template
        session.repo = repo or None  # RFC-0010: target repo for reconnaissance
        session.repo_configured = repo_configured
        session.base_ref = base_ref or None
        self._save(session)
        return session

    def _next_seq(self) -> int:
        # With a shared store the counter must be allocated in the DB (#755):
        # `self._seq` starts from this process's own view, so two replicas
        # would mint the same NNN-slug id.
        store = self._session_store
        if store is not None:
            try:
                return int(store.next_seq())
            except Exception as exc:  # noqa: BLE001 — fall back to the local counter
                logger.warning("shared session-id allocation failed (%s); using local", exc)
        # Atomic increment under the lock so two concurrent ingests in THIS
        # process can never mint the same sequence number (RFC-0016 #217).
        with self._store_lock:
            self._seq += 1
            return self._seq

    # ── query ──────────────────────────────────────────────────────────

    def list_sessions(
        self,
        *,
        tenant_id: str | None = None,
        include_discarded: bool = False,
        keep: Callable[[PlanSession], bool] | None = None,
    ) -> list[dict]:
        """Session summaries; ``tenant_id`` filters to one tenant (#308).

        ``None`` (the default, and the single-tenant path) lists everything.
        ``discarded`` sessions are hidden by default (#798) — they are
        abandoned probes, not work anyone needs to see on the board — unless
        ``include_discarded`` asks for them. ``rejected`` is unaffected: that
        is a plan someone may still fix. ``keep`` filters sessions before
        summarizing (#968).
        """
        sessions = self._all_sessions()
        return [
            s.summary()
            for s in sessions
            if (tenant_id is None or s.tenant_id == tenant_id)
            and (include_discarded or s.status != "discarded")
            and (keep is None or keep(s))
        ]

    def ingest_from_issue(
        self,
        text: str,
        *,
        repo: str,
        issue_number: int,
        **kwargs: Any,
    ) -> tuple[PlanSession, bool]:
        """Atomically reuse or create the active session for one issue (#1096).

        Returns ``(session, created)``. When ``self._session_store`` is present,
        claims the issue key via Compare-And-Set on ``expected_version=0`` (like
        an emit-lease claim row) so two concurrent ``from-issue`` calls across
        replicas create at most one session and draft PR.
        """
        tenant = str(kwargs.get("tenant_id") or "default")
        prov = str(kwargs.get("provider") or "github").strip().lower() or "github"
        key_hash = hashlib.sha256(f"{tenant}\0{prov}\0{repo}\0{issue_number}".encode()).hexdigest()[
            :24
        ]
        claim_id = f"__issue_claim__:{key_hash}"
        owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"

        with self._store_lock:
            lock = self._emit_locks.setdefault(claim_id, threading.Lock())
        with lock:
            existing = self.find_active_issue_session(tenant, prov, repo, issue_number)
            if existing is not None:
                return existing, False

            store = self._session_store
            claimed = False
            if store is not None:
                retries = 40
                for attempt in range(retries):
                    ver = store.upsert(
                        claim_id,
                        payload="{}",
                        seq=0,
                        tenant_id=tenant,
                        expected_version=0,
                    )
                    if ver is not None and store.acquire_emit_lease(
                        claim_id, owner, _emit_lease_ttl()
                    ):
                        claimed = True
                        break
                    existing = self.find_active_issue_session(tenant, prov, repo, issue_number)
                    if existing is not None:
                        return existing, False
                    if store.acquire_emit_lease(claim_id, owner, _emit_lease_ttl()):
                        claimed = True
                        break
                    if attempt == retries - 1:
                        raise EmitInProgressError(
                            f"an issue intake for {repo}#{issue_number} is already running"
                        )
                    time.sleep(0.025)
            try:
                existing = self.find_active_issue_session(tenant, prov, repo, issue_number)
                if existing is not None:
                    return existing, False
                session = self.ingest_text(
                    text,
                    title=kwargs.get("title"),
                    channel="github_issue",
                    repo=repo,
                    base_ref=kwargs.get("base_ref"),
                    provider=prov,
                    project_id=kwargs.get("project_id"),
                    autonomy_tier=kwargs.get("autonomy_tier"),
                    origin_issue_number=issue_number,
                    repo_configured=bool(kwargs.get("repo_configured")),
                    tenant_id=tenant,
                    org_id=kwargs.get("org_id"),
                    originator=kwargs.get("originator"),
                    agent_identity=kwargs.get("agent_identity"),
                    issue_stage_requested=bool(kwargs.get("issue_stage_requested")),
                )
                return session, True
            finally:
                if claimed and store is not None:
                    with suppress(Exception):
                        store.delete_if_lease_owner(claim_id, owner)

    def ingest_approved(  # noqa: PLR0912, PLR0913, PLR0915 - claim and review need intake identity
        self,
        artifacts: list[dict[str, str]],
        *,
        provider: str,
        repo: str,
        base_ref: str,
        project_id: str,
        repo_configured: bool = False,
        tenant_id: str = "default",
        org_id: str | None = None,
        originator: str | None = None,
        agent_identity: str | None = None,
        external_runner: Any = None,
    ) -> tuple[PlanSession, bool]:
        """Claim an authorized artifact triple before creating and reviewing it."""
        by_stage = {item["stage"]: item["content"] for item in artifacts}
        provider = provider.strip().lower()
        repo = repo.strip()
        identity = [tenant_id, org_id, project_id, provider, repo.lower(), base_ref]
        identity.extend(
            next(item["blob_sha"] for item in artifacts if item["stage"] == stage)
            for stage in ("intent", "spec", "plan")
        )
        submission_id = hashlib.sha256(_canonical(identity).encode()).hexdigest()
        claim_id = f"__artifact_claim__:{submission_id[:24]}"
        owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"

        def find() -> PlanSession | None:
            sessions, complete = self._list_sessions()
            if not complete:
                raise EmitInProgressError("cannot confirm whether an artifact session exists")
            return next(
                (
                    s
                    for s in sessions
                    if s.submission_id == submission_id
                    and s.review is not None
                    and s.status not in {"discarded", "failed", "ingested", "reviewing"}
                ),
                None,
            )

        with self._store_lock:
            lock = self._emit_locks.setdefault(claim_id, threading.Lock())
        with _artifact_claim_lock(lock):
            if existing := find():
                return self.get(existing.session_id), False
            store = self._session_store
            claimed = False
            if store is not None:
                retries = 40
                for attempt in range(retries):
                    store.upsert(
                        claim_id, payload="{}", seq=0, tenant_id=tenant_id, expected_version=0
                    )
                    if store.acquire_emit_lease(claim_id, owner, _ARTIFACT_CLAIM_TTL):
                        claimed = True
                        break
                    if attempt == retries - 1:
                        if existing := find():
                            return self.get(existing.session_id), False
                        raise EmitInProgressError(_ARTIFACT_BUSY)
                    time.sleep(0.025)
            stop_renew = None
            try:
                if claimed and store is not None:
                    stop_renew = _start_claim_renewal(store, claim_id, owner)
                if existing := find():
                    return self.get(existing.session_id), False
                plan, epic = ingest_artifacts(by_stage, seq=self._next_seq())
                session = self._store(plan)
                session.tenant_id = tenant_id
                session.org_id = org_id
                session.originator = originator
                session.agent_identity = agent_identity
                session.provider = provider
                session.repo = repo
                # Here `provider` is the caller's claim: a prefix naming another host is null.
                session.repo_configured = repo_configured and (
                    provider != GITHUB or provider_of(repo) == GITHUB
                )
                session.base_ref = base_ref
                session.project_id = project_id
                session.source_artifacts = [
                    {key: value for key, value in item.items() if key not in {"content"}}
                    for item in artifacts
                ]
                session.correlation_key = correlation_key_for(session)
                session.epic = epic
                self._save(session)
                try:
                    self._review_existing_epic(
                        session, epic, external_runner=external_runner, save=False
                    )
                    session.submission_id = submission_id
                    self._save(session)
                except SessionStoreError:
                    raise  # the review passed; only its write was lost (#1246)
                except BaseException as exc:
                    session.status = "failed"
                    session.process_error = type(exc).__name__
                    self._save(session, strict=False)  # keep the original error
                    raise
                return session, True
            finally:
                if stop_renew is not None:
                    stop_renew.set()
                if claimed and store is not None:
                    with suppress(Exception):
                        store.delete_if_lease_owner(claim_id, owner)

    async def ingest_approved_async(
        self, artifacts: list[dict[str, str]], **kwargs: Any
    ) -> tuple[PlanSession, bool]:
        """Run artifact review off-loop under the normal admission cap."""
        self.refuse_unseen("an artifact review")  # no cross-replica cap (#1223)
        if self._job_store is not None:
            job_id = f"artifact-review:{uuid4().hex}"
            store = cast(Any, self._job_store)
            insert = asyncio.ensure_future(
                asyncio.to_thread(
                    store.upsert,
                    job_id,
                    service_status="ingested",
                    tenant_id=kwargs.get("tenant_id"),
                )
            )
            started = threading.Event()
            granted = threading.Event()

            def _drop_ticket() -> None:
                try:
                    store.delete(job_id)
                except Exception:  # noqa: BLE001 - never mask the review result
                    logger.warning("failed to delete admission ticket %s", job_id, exc_info=True)

            def _review() -> tuple[PlanSession, bool]:
                started.set()
                try:
                    return self.ingest_approved(artifacts, **kwargs)
                finally:
                    _drop_ticket()  # the ticket ends with the worker, not the caller

            async def _drop_after_insert() -> None:
                with suppress(BaseException):  # the insert may still be in flight
                    await insert
                # #1199: a detached release writes `failed`; delete after it, not before.
                pending = [
                    t for t in self._detached_runs if t.get_name() == f"release-grant:{job_id}"
                ]
                if pending:
                    await asyncio.wait(pending)
                await asyncio.to_thread(_drop_ticket)

            async def _drop_shielded() -> None:
                drop = asyncio.ensure_future(_drop_after_insert())
                self._detached_runs.add(drop)
                drop.add_done_callback(self._detached_runs.discard)
                with suppress(Exception):
                    await asyncio.shield(drop)

            try:
                await asyncio.shield(insert)
                return cast(
                    tuple[PlanSession, bool],
                    await self._durable_admit(job_id, operation=_review, on_granted=granted.set),
                )
            except asyncio.CancelledError:
                if not granted.is_set():  # #1199: once granted, the ticket ends with the worker.
                    await _drop_shielded()
                raise
            except BaseException:
                if not started.is_set():  # failed before the worker ran
                    await _drop_shielded()
                raise
        sem = self._admission_semaphore()
        if sem is None:
            return await asyncio.to_thread(self.ingest_approved, artifacts, **kwargs)
        async with sem:
            return await asyncio.to_thread(self.ingest_approved, artifacts, **kwargs)

    def find_active_issue_session(
        self, tenant_id: str, provider: str, repo: str, issue_number: int
    ) -> PlanSession | None:
        """Find a durable issue-stage job before creating another PR."""
        sessions, complete = self._list_sessions()
        if not complete:
            raise PlanServiceError("cannot confirm whether an issue stage already exists")
        for session in sessions:
            if (
                session.tenant_id == tenant_id
                and session.provider == provider
                and session.repo == repo
                and session.origin_issue_number == issue_number
                and session.status not in {"discarded", "rejected"}
                # A failed reprocess does not lift a reject (#1238).
                and (session.status != "failed" or session.rejected_text is not None)
            ):
                return self.get(session.session_id)
        return None

    def org_stamps(self) -> dict[str, str]:
        """Persisted lazy ``session_id -> org_id`` stamps (#968)."""
        store = self._session_store
        if store is None:
            return dict(self._org_stamps)
        try:
            return store.org_stamps()
        except Exception as exc:  # noqa: BLE001 — degrade to uncached resolution
            logger.warning("shared plan-session org_stamps read failed: %s", exc)
            return {}

    def _org_stamp(self, session_id: str) -> str | None:
        """One persisted lazy stamp, looked up by id (#968: the cockpit polls reads)."""
        store = self._session_store
        if store is None:
            return self._org_stamps.get(session_id)
        try:
            return store.org_stamp(session_id)
        except Exception as exc:  # noqa: BLE001 — degrade to resolving again
            logger.warning("shared plan-session org_stamp read failed: %s", exc)
            return None

    def session_org(
        self,
        session: PlanSession,
        resolve: Callable[[PlanSession], str | None],
        stamps: dict[str, str] | None = None,
    ) -> str | None:
        """A session's owning org (#968).

        Precedence: (1) ``session.org_id`` stamped into the payload at intake;
        (2) the write-once lazy stamp in ``plan_sessions.org_id`` (or the
        in-memory fallback dict when there is no shared store); (3) ``resolve``
        evaluated once and persisted as (2) when non-empty. Stored outside the
        JSON payload and ``version`` so a read-time stamp never invalidates an
        in-flight ``process()`` holding an earlier copy of the session.
        """
        if session.org_id:
            return session.org_id
        sid = session.session_id
        stamped = self._org_stamp(sid) if stamps is None else stamps.get(sid)
        if stamped:
            return stamped
        org = resolve(session)
        if not org:
            return None
        store = self._session_store
        if store is None:
            return self._org_stamps.setdefault(sid, org)
        try:
            return store.stamp_org(sid, org) or org
        except Exception as exc:  # noqa: BLE001 — a DB hiccup must not fail the read
            logger.warning("shared plan-session stamp_org failed for %s: %s", sid, exc)
            return org

    def _all_sessions(self) -> list[PlanSession]:
        """Every session: from the shared store when set, else the local dict."""
        return self._list_sessions()[0]

    def _list_sessions(self) -> tuple[list[PlanSession], bool]:
        """``_all_sessions`` plus whether the list is complete (#901).

        False when the shared list failed and the local cache stood in, or a
        stored row was unreadable: a session missing from such a list may live.
        """
        store = self._session_store
        if store is None:
            return list(self._sessions.values()), True
        try:
            payloads = store.list_payloads()
        except Exception as exc:  # noqa: BLE001 — degrade to the cache
            logger.warning("shared plan-session list failed: %s", exc)
            return list(self._sessions.values()), False
        out: list[PlanSession] = []
        complete = True
        for raw in payloads:
            if raw == "{}":
                continue
            try:
                out.append(PlanSession.model_validate_json(raw))
            except Exception as exc:  # noqa: BLE001 — skip a corrupt row
                logger.warning("skipping unreadable stored plan session: %s", exc)
                complete = False
        with self._store_lock:
            for session in out:
                self._sessions[session.session_id] = session
        return out, complete

    def get(self, session_id: str) -> PlanSession:
        # Read through the shared store when there is one (#755): the local
        # dict is a cache, and another replica may have written since we loaded
        # it. Without a store this is the historical dict lookup.
        session = self._load_from_store(session_id)
        if session is not None:
            return session
        try:
            return self._sessions[session_id]
        except KeyError:
            raise PlanServiceError(f"unknown session '{session_id}'") from None

    def _load_from_store(self, session_id: str) -> PlanSession | None:
        """Refresh one session from the shared store. None when unavailable.

        Best-effort: a store hiccup degrades to the cached copy rather than
        failing the read — the same contract the durable job-state mirror has.
        A missing row is not a hiccup: it drops a cached copy that came from the
        store, so a delete on another replica is neither served nor re-inserted
        from here (#828). A copy created here (version 0) keeps its fallback.
        """
        store = self._session_store
        if store is None:
            return None
        try:
            row = store.get(session_id)
        except Exception as exc:  # noqa: BLE001 — degrade to the cache
            logger.warning("shared plan-session read failed for %s: %s", session_id, exc)
            return None
        if row is None:
            with self._store_lock:
                cached = self._sessions.get(session_id)
                if cached is not None and cached._store_version != 0:
                    del self._sessions[session_id]
            return None
        raw, version = row
        try:
            session = PlanSession.model_validate_json(raw)
        except Exception as exc:  # noqa: BLE001 — a corrupt row must not break reads
            logger.warning("unreadable stored plan session %s: %s", session_id, exc)
            return None
        session._store_version = version
        session._store_raw = raw
        with self._store_lock:
            self._sessions[session.session_id] = session
        return session

    def _mirror_unless_running(
        self, session: PlanSession, status: str, *, only_over: str | None = None
    ) -> bool:
        """Write ``status`` to the durable row unless a run holds it (#1209).

        False means ``running``: nothing was written. An edit must not mirror
        over that row, which would read ``queued`` and be granted a second run.
        Best-effort like :meth:`_mirror`: a store that cannot be written does
        not block the edit.
        """
        if self._job_store is None:
            return True
        try:
            return bool(
                cast(Any, self._job_store).mirror_unless_running(
                    session.session_id,
                    service_status=status,
                    correlation_key=session.correlation_key or session.emitted_issue_number,
                    usage=session.usage.model_dump() if session.usage else None,
                    artifacts=session.artifact_refs or None,
                    tenant_id=session.tenant_id,
                    only_over=only_over,
                )
            )
        except Exception as exc:  # noqa: BLE001 - same rule as _mirror
            logger.warning("could not write the durable row of %s: %s", session.session_id, exc)
            return True

    def _refuse_before_bootstrap(self, session: PlanSession) -> None:
        """Keep the row for a first stage bootstrap: take no hold before it (#1230)."""
        if not session.issue_stage_requested or session.stage_state:
            return
        sid = session.session_id
        number = session.origin_issue_number
        ref = f" of {session.repo}#{number}" if session.repo and number is not None else ""
        if ref and _poller_sets_up(session):
            raise EmitInProgressError(
                f"session {sid!r} awaits its first stage setup{ref}; retry after it"
            )
        raise EmitInProgressError(  # claim no cause the code does not know (#1237)
            f"session {sid!r}: the plan's first stage setup{ref} has not finished"
        )

    @contextmanager
    def _holding_row(self, session: PlanSession, *, taken: str | None = None) -> Iterator[None]:
        """Take the row's grant while a person's action is applied (#1223).

        Admission's own lock is the gate: while held, no run can be granted, and
        a row a run already holds refuses the action. Saves inside skip the row;
        leaving writes the stored session's status once, which frees it. Fails
        closed: nothing is changed when the row cannot be shown to be free.
        ``taken`` is a grant already taken over from a run (#584).
        """
        sid = session.session_id
        if _HELD_ROW.get() == sid:  # already held further up
            yield
            return
        busy = (
            f"session {sid!r} is held by a run; retry when it ends. If that run's server "
            "stopped, the hold is released after its lease expires, the next time any "
            "plan is processed"
        )
        store = cast(Any, self._job_store)
        if store is None:
            self.refuse_unseen(f"session {sid!r}")
            yield
            return
        try:
            from server.jobstore import lease_heartbeat_interval  # noqa: PLC0415

            # Creates a missing row; refused while a run holds it. A status left
            # over from a crashed run is not one a holderless write may carry.
            status = "ingested" if session.status in _TRANSIENT else session.status
            grant: dict[str, Any] | None
            if taken:
                grant = {"granted": True, "admission": {"started_at": taken}}
            else:
                free = store.mirror_unless_running(
                    sid, service_status=status, tenant_id=session.tenant_id, **_own_lease()
                )
                grant = store.try_start(sid, capped=False, **_own_lease()) if free else None
        except Exception as exc:  # noqa: BLE001 - fail closed
            logger.warning("could not hold the row of %s: %s", sid, exc)
            raise EmitInProgressError(
                f"cannot confirm session {sid!r} is not running; retry"
            ) from None
        if not grant or not grant.get("granted"):
            raise EmitInProgressError(busy)
        stamp = grant["admission"]["started_at"]
        stop = _start_row_renewal(store, sid, stamp, lease_heartbeat_interval())
        token = _RUN_GRANT.set((sid, stamp))
        held = _HELD_ROW.set(sid)
        before, lost = session.status, False
        try:
            yield
        except SessionStoreError:
            lost = True
            raise
        finally:
            stop.set()
            _HELD_ROW.reset(held)
            try:
                try:
                    shown = self.get(sid)
                except PlanServiceError:  # deleted elsewhere: end the row anyway
                    # or a disk copy whose change was refused: show what it was before
                    shown = session.model_copy(update={"status": before}) if lost else session
                if shown.status in _TRANSIENT:  # writing it would keep the row running
                    shown = shown.model_copy(update={"status": "failed"})
                self._mirror(shown)
            finally:
                _RUN_GRANT.reset(token)

    @_one_action_at_a_time
    def update_plan(
        self,
        session_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        criteria: list[dict[str, str]] | None = None,
    ) -> PlanSession:
        """Apply a human's edits to the plan's authored fields (#692).

        The revise loop: process surfaces gaps, a human fixes the wording, the
        plan is re-processed and re-reviewed. Only the three fields a human
        authors are editable — everything else on the plan is derived by the
        pipeline and would be overwritten by the next process() anyway.

        Editing INVALIDATES sign-off. A review (and an approval) attests to the
        text that was reviewed; letting either survive an edit would let approved
        wording be swapped for unapproved wording while still reading "approved".
        So the session drops back to `ingested` with its review cleared, and the
        caller must process and re-approve. `_save` persists, so a crash between
        the edit and the re-process cannot leave a stale approval behind.
        """
        session = self.get(session_id)
        if session.source_artifacts is not None:
            raise ArtifactSessionError("artifact session: re-submit instead")
        _refuse_final(session, "edits")
        # Validate everything before writing anything (#1209).
        if title is not None and not title.strip():
            raise PlanInputError("title cannot be empty")
        parsed = None if criteria is None else _parse_criteria(criteria)
        # The job row first, in one conditional write: a refusal leaves nothing
        # to undo, and the save below never writes the row again (#1209).
        prior_status = session.status
        if not self._mirror_unless_running(session, "ingested"):
            raise EmitInProgressError(
                f"session {session_id!r} is being processed; edit it when the run ends"
            )
        if title is not None:
            session.plan.title = title
        if description is not None:
            session.plan.description = description
        if parsed is not None:
            session.plan.criteria = parsed
        session.review = None
        session.status = "ingested"
        try:
            self._save(session, mirror=False)
        except (StaleSessionError, SessionStoreError) as exc:
            cached = self._sessions.get(session_id)
            if cached is session:  # not reloaded: it still holds the refused edit
                with self._store_lock:
                    self._sessions.pop(session_id, None)
            # None: deleted elsewhere, or a disk copy dropped by the lost write.
            if cached is not None or isinstance(exc, SessionStoreError):
                status = prior_status if cached is None or cached is session else cached.status
                # Undo only this edit's write: a newer outcome stays.
                self._mirror_unless_running(session, status, only_over="ingested")
            raise
        return session

    @_one_action_at_a_time
    def apply_suggestions(
        self, session_id: str, accepted: list[dict[str, Any]]
    ) -> tuple[PlanSession, list[dict[str, Any]]]:
        """Apply the suggestions a human accepted, then hand back what changed (#701).

        ``accepted`` is ``[{"id": ..., "replacement": ...}]``. The client sends
        only the id and the (possibly human-edited) text; HOW to apply it is
        resolved here from the stored annotation, so a client cannot ask for a
        criterion to be rewritten by claiming a different mode.

        Applying does not re-process — the caller decides — but it does go
        through :meth:`update_plan`, so the review and any approval are
        invalidated exactly as a hand edit would invalidate them.

        Returns ``(session, applied)`` where ``applied`` records each change for
        the audit trail. Raises :class:`PlanInputError` for an unknown id, an
        empty replacement, or a criterion that no longer exists — never silently
        skips, because a suggestion the human accepted and that quietly did not
        land is the worst outcome available here.
        """
        session = self.get(session_id)
        if session.source_artifacts is not None:
            raise ArtifactSessionError("artifact session: re-submit instead")
        annotation = session.annotation
        if annotation is None or not annotation.suggestions:
            raise PlanInputError(f"session '{session_id}' has no suggestions to apply")

        by_id = {s.id: s for s in annotation.suggestions if s.id}
        description = session.plan.description
        criteria = [c.model_copy() for c in session.plan.criteria]
        applied: list[dict[str, Any]] = []

        for item in accepted:
            sid = str(item.get("id") or "")
            suggestion = by_id.get(sid)
            if suggestion is None:
                raise PlanInputError(f"unknown suggestion id '{sid}'")
            replacement = str(item.get("replacement") or suggestion.replacement or "").strip()
            if not replacement:
                raise PlanInputError(
                    f"suggestion '{sid}' has no replacement text to apply; "
                    "edit it first or leave it unselected"
                )

            if suggestion.mode == "replace_criterion":
                target = _criterion_id(suggestion.suggestion)
                match = next((c for c in criteria if c.id == target), None)
                if match is None:
                    raise PlanInputError(
                        f"suggestion '{sid}' rewrites criterion '{target}', "
                        "which is no longer in this plan"
                    )
                match.text = replacement
            else:
                # append_tag, insert_section and anything a human hand-drafted
                # all land in the description. Blank-line separated so an
                # appended `key: value` tag stays on its own line, which is what
                # the template tag scan needs to see it.
                description = (
                    f"{description.rstrip()}\n\n{replacement}\n" if description else replacement
                )
            applied.append(
                {
                    "id": sid,
                    "mode": suggestion.mode,
                    "suggestion": suggestion.suggestion,
                    "source": suggestion.source,
                }
            )

        session = self.update_plan(
            session_id,
            description=description,
            criteria=[{"id": c.id, "text": c.text} for c in criteria],
        )
        return session, applied

    # ── process (the pipeline core) ────────────────────────────────────

    def set_disabled_sources_resolver(
        self, resolver: Callable[[str], tuple[set[str], set[str]]]
    ) -> None:
        self._disabled_sources_resolver = resolver

    def process(
        self,
        session_id: str,
        *,
        external_runner=None,
        llm=None,
        revision: PlanRevision | None = None,
    ) -> PlanSession:
        """Detect → plan-type → enrich → decompose → synthesize → review gates.

        When no ``external_runner`` is supplied, the provider-MCP runner is used by
        default so live runs get provider best-practice findings + suggest-install
        advisories (#3). It never raises and adds no score penalty when providers
        are absent, so the default is safe.

        ``llm`` is the optional decomposer seam: when supplied, decomposition runs
        through it and its token usage is recorded on the session (#60). Left
        ``None`` (the default), the pipeline is fully deterministic and usage
        stays at zero.
        """
        if external_runner is None:
            from plan.providers.review_runner import provider_runner

            external_runner = provider_runner
        if _holder(session_id) is None:  # called without admission (#1223)
            self.refuse_unseen(f"session {session_id!r}")
            self._refuse_while_running(session_id)
        session = self.get(session_id)
        if session.source_artifacts is not None:
            raise ArtifactSessionError("artifact session: re-submit instead")
        setup = _SETUP_RUN.get()
        if (
            setup
            and setup[0] == session_id
            # Dropped, or set up by another, before the grant: free the row, change nothing.
            and (_dropped(session, setup[1]) or session.stage_state)
        ):
            self._mirror(session)
            return session
        if revision is not None:
            session = self._apply_revision(session_id, revision)
        if session.status in _FINAL_STATUSES:
            self._mirror(session)  # a granted row goes back to what the session says
            _refuse_final(session, "runs")
        session._run_base_tokens = session.usage.total_tokens  # ceiling is per run
        session.usage.route = ""  # a run names its own route; totals stay cumulative
        # Transient sub-states so a background-run session animates on the board:
        # in-progress while we detect/enrich/decompose/synthesize, AI-review while
        # the gates run. (Synchronous callers just see the final "processed".)
        try:
            session.status = "processing"

            plan, descriptor = self._detect_and_plan_type(session)
            epic = self._decompose(session, plan, descriptor, llm=llm)
            artifacts = synthesize(plan, epic, descriptor=descriptor)

            self._review_existing_epic(
                session,
                epic,
                plan=plan,
                descriptor=descriptor,
                external_runner=external_runner,
                save=False,
            )
            session.artifacts = artifacts
            if session.rejected_text not in (None, _authored(session.plan)):
                session.rejected_text = None
                if session.issue_stage_requested and not session.stage_state:
                    session.bootstrap_owed = True  # the poller sets it up now
            self._save(session)
        except (StaleSessionError, SessionStoreError):
            raise  # a conflict (#758) or a lost write (#1246), not a failed run
        except Exception as exc:
            logger.exception("process() failed for session %s", session_id)
            session.status = "failed"
            session.process_error = type(exc).__name__
            # StaleSessionError: another run or edit owns the plan now.
            self._save(session, strict=False)
            if isinstance(exc, TokenCeilingError):
                notify_completion(session)  # terminal event + sentinel, typed halt_reason
            raise
        # Running-cost: planning + governance gates spent LLM tokens, but the
        # session is only ``processed`` (awaiting human approval), not terminal —
        # notify_completion fires only on emitted/rejected, so the accrued cost
        # would never reach the cockpit for a plan parked at review (or abandoned
        # before approval). Emit a non-terminal usage snapshot here. Best-effort.
        emit_usage_snapshot(session)
        return session

    def _runs_unseen(self) -> bool:
        """A shared session store but no job store: boot found the table unready,
        so another replica may hold a run this one cannot see."""
        return (
            self._job_store is None
            and self._session_store is not None
            and bool(os.environ.get("DATABASE_URL", "").strip())
        )

    def refuse_unseen(self, what: str) -> None:
        """409, and say why in the log, when other replicas' runs cannot be seen.

        The stores attach at boot only, so this lasts until a restart.
        """
        if not self._runs_unseen():
            return
        logger.error(
            "refusing %s: DATABASE_URL is set and the shared session store is attached, "
            "but the job-state store is not attached (job_states was not ready at boot), "
            "so another replica's run cannot be seen. Apply migrations and restart.",
            what,
        )
        raise EmitInProgressError(f"cannot confirm no run is active for {what}; retry")

    def _refuse_while_running(self, session_id: str, *, fail_closed: bool = False) -> None:
        """Refuse while a run holds the row; ``fail_closed`` also when unknowable."""
        unknown = f"cannot confirm session {session_id!r} is not running; retry"
        if self._job_store is None:
            if fail_closed:
                self.refuse_unseen(f"session {session_id!r}")
            return
        try:
            store = cast(Any, self._job_store)
            store.reclaim_expired(**_own_lease())
            row = store.get(session_id)
        except Exception as exc:  # noqa: BLE001 - best effort, the writes stay conditional
            logger.warning("could not read the durable row of %s: %s", session_id, exc)
            if fail_closed:
                raise EmitInProgressError(unknown) from None
            return
        if row and row["lifecycle_state"] == "running":
            raise EmitInProgressError(f"session {session_id!r} is already being processed; retry")

    def _review_existing_epic(  # noqa: PLR0913 - same review seam for authored and supplied epics
        self,
        session: PlanSession,
        epic: EpicPlan,
        *,
        plan: NormalizedPlan | None = None,
        descriptor: object | None = None,
        external_runner: Any = None,
        save: bool = True,
    ) -> None:
        if external_runner is None:
            from plan.providers.review_runner import provider_runner  # noqa: PLC0415

            external_runner = provider_runner
        if plan is None:
            plan, descriptor = self._detect_and_plan_type(session)
        composed_runner = self._build_review_runner(
            session, plan, epic, descriptor, external_runner
        )
        session.status = "reviewing"
        review = run_gates(plan, epic, external_runner=composed_runner)
        annotation = annotate_plan(plan, review)
        session.plan = plan
        session.epic = epic
        session.review = review
        session.annotation = annotation
        session.process_error = None
        session.status = "processed"
        if save:
            self._save(session)

    # ── execution model: pooled worker, NOT Job-per-task (RFC-0016 #218) ─
    #
    # RFC-0016 §5(c) gives PFactory an explicit choice for Phase-2 execution:
    # a k8s **Job-per-task** OR a **thread/process-pool worker model**, noting
    # that "default planning is deterministic (no LLM) and light, so PFactory
    # may run a thread/process-pool worker model rather than full Job-per-task
    # if Jobs prove heavy for sub-second planning."
    #
    # DECISION (#218): PFactory uses the **bounded pooled-worker model**, NOT a
    # Job-per-task. ``process_async`` offloads the pipeline onto a worker thread
    # (:func:`asyncio.to_thread`) under an admission cap whose state is durable +
    # multi-replica-safe in Postgres (:meth:`_durable_admit`, #220). This IS the
    # Phase-2 execution model for planning. WHY:
    #
    #   * Planning is deterministic and sub-second (no LLM by default): detect →
    #     plan-type → decompose → synthesize → gates are pure-Python passes over
    #     the contract. A k8s Job's spin-up cost (image pull, pod schedule, warm
    #     nix-store mount) is measured in seconds — i.e. >> the work it would run,
    #     so Job-per-plan would make planning slower and burn cluster churn for no
    #     isolation benefit.
    #   * The two scaling hazards a Job would address are already handled here:
    #     event-loop starvation (fixed by the off-loop worker, #219) and unbounded
    #     fan-out (fixed by the durable, cross-replica admission cap, #220). Multi-
    #     replica correctness comes from the Postgres ``SELECT ... FOR UPDATE``
    #     slot grant, not from the pod boundary.
    #
    # The heavy outlier is the optional RFC-0010 reconnaissance git-clone of a
    # large target repo (:meth:`_reconnoiter`) — but it is read-only and static
    # (never executes repo code; see :mod:`plan.recon.clone`) and bounded by the
    # same admission cap, so it does not by itself justify a Job pod per plan. If a
    # genuinely heavy/governed (LLM) planning path ever lands, the shared
    # ``scripts/job_dispatch.py`` builder + ``apis/concurrency-conventions.md`` §3
    # are the seam to add an opt-in, env-gated Job path for THAT path only — it is
    # deliberately not added now (no consumer warrants it). See CONTRIBUTING.md
    # ("Concurrency / execution model").
    #
    # ── async offload + admission control (RFC-0016 #217) ───────────────

    def _admission_semaphore(self) -> asyncio.Semaphore | None:
        """The per-event-loop admission gate, or ``None`` when unlimited.

        ``process()`` is CPU/IO-bound (git clone, decompose, gates). Running it
        in a worker thread (see :meth:`process_async`) frees the event loop, but
        an unbounded fan-out of worker threads is its own hazard — so we cap the
        number of in-flight runs with an :class:`asyncio.Semaphore` sized from
        ``PFACTORY_MAX_CONCURRENT_PLANS`` (default 4; ``<=0`` means unlimited).

        The semaphore is created lazily and cached *per running loop* (it must be
        bound to the loop that awaits it), so a fresh test loop gets a fresh gate.
        """
        try:
            cap = int(os.environ.get("PFACTORY_MAX_CONCURRENT_PLANS", "4"))
        except ValueError:
            cap = 4
        if cap <= 0:
            return None  # unlimited — no admission gate
        loop = asyncio.get_running_loop()
        cached = getattr(self, "_admission", None)
        if cached is None or cached[0] is not loop or cached[1] != cap:
            sem = asyncio.Semaphore(cap)
            self._admission = (loop, cap, sem)
            return sem
        return cached[2]

    async def process_async(
        self,
        session_id: str,
        *,
        external_runner=None,
        llm=None,
        text: str | None = None,
        expected_version: str | None = None,
    ) -> PlanSession:
        """Run :meth:`process` off the event loop, under the admission cap.

        Behaviour-identical to ``await``-ing the synchronous :meth:`process`: the
        return value and exceptions are unchanged. The difference is *where* the
        blocking pipeline runs — in a worker thread via :func:`asyncio.to_thread`
        — so the single uvicorn event loop stays free to serve ``/api/health``
        and other sessions concurrently while one plan is being processed.

        When the admission cap is reached, callers WAIT (queue) on the gate
        rather than erroring; ``/api/health`` never goes through this path so it
        is unaffected.

        Admission gate selection (RFC-0016 #217):
          - durable store set  → grant the slot in Postgres via a
            ``SELECT ... FOR UPDATE`` transaction (:meth:`_durable_admit`), so
            the cap holds ACROSS replicas and survives a restart.
          - no durable store   → the in-process :class:`asyncio.Semaphore`
            (single-pod dev only).

        ``text`` replaces the plan's text, only over ``expected_version`` (#1316).
        """
        self.refuse_unseen(f"session {session_id!r}")  # never plan unguarded (#1223)
        session = await asyncio.to_thread(self.get, session_id)  # may wait on the store (#1258)
        if session.source_artifacts is not None:
            raise ArtifactSessionError("artifact session: re-submit instead")
        # Only a revision is passed on, so a bare run calls process() as before.
        extra: dict[str, Any] = {}
        if text is not None:
            if plan_version(session) != expected_version:  # do not queue for a sure refusal
                raise PlanMismatchError(session)
            extra["revision"] = await asyncio.to_thread(
                _parse_revision, session, text, expected_version
            )
        if _SETUP_RUN.get() is None:  # a stage setup drops its plan quietly in process()
            _refuse_final(session, "runs")
        if self._job_store is not None:
            return await self._durable_admit(
                session_id, external_runner=external_runner, llm=llm, **extra
            )
        sem = self._admission_semaphore()
        if sem is None:
            return await asyncio.to_thread(
                self.process, session_id, external_runner=external_runner, llm=llm, **extra
            )
        async with sem:
            return await asyncio.to_thread(
                self.process, session_id, external_runner=external_runner, llm=llm, **extra
            )

    @staticmethod
    async def _release_cancelled_grant(
        store: Any, session_id: str, grant: asyncio.Future[Any]
    ) -> None:
        from server.jobstore import SlotDenied  # noqa: PLC0415

        try:
            result = await grant
        except SlotDenied:
            return
        except Exception:  # noqa: BLE001
            logger.warning(
                "durable grant failed for cancelled caller %s", session_id, exc_info=True
            )
            return
        if isinstance(result, dict) and result.get("granted") is True:
            try:
                # Conditional: a later grant of this row is another caller's run (#1209).
                await asyncio.to_thread(
                    store.release_grant,
                    session_id,
                    (result.get("admission") or {}).get("started_at"),
                    error="caller cancelled before work started (#1188)",
                )
            except Exception:  # noqa: BLE001
                logger.warning(
                    "failed to release cancelled grant for %s", session_id, exc_info=True
                )

    async def _durable_admit(  # noqa: PLR0913 - the run's inputs and its two hooks
        self,
        session_id: str,
        *,
        external_runner=None,
        llm=None,
        operation: Callable[[], Any] | None = None,
        on_granted: Callable[[], None] | None = None,
        revision: PlanRevision | None = None,
    ) -> Any:
        """Grant a slot via the durable store, then run ``process`` off-loop.

        The slot grant is a ``SELECT ... FOR UPDATE`` transaction in the store
        (:meth:`server.jobstore.JobStateStore.try_start`): two replicas racing
        for the last slot serialise on the row locks, so the cap can never be
        exceeded and a ``job_id`` cannot be double-started. When the cap is full
        the store raises ``SlotDenied`` and we WAIT (poll with bounded backoff)
        until a slot frees — preserving the in-memory semaphore's queue-don't-
        error behaviour. The terminal transition inside ``process`` flips the
        row off ``running`` via ``_save``/``_mirror``, freeing the slot.

        Crash safety (#300): the two paths above only free the slot when this
        process lives long enough to write. A SIGKILL (OOM, eviction, node loss,
        a failed liveness probe) runs NO cleanup code — not ``except``, not
        ``finally``, not an atexit/signal handler — so the row would stay
        ``running`` forever and permanently burn one of the cap's slots for
        every replica. We therefore hold a LEASE while ``process`` runs: the
        grant stamps an expiry, ``_renew_lease`` below refreshes it from this
        (free) event loop, and if this pod dies the lease simply lapses and the
        next grant reclaims the row. Nothing here has to run for that to work —
        that is the point. A cancelled caller leaves the work and its renewal
        running until the thread ends (#1168). A caller cancelled during the
        grant releases any slot it acquired (#1188). That release runs detached,
        so a second cancellation cannot skip it, and ``on_granted`` fires once
        the slot is held (#1199).

        An ``operation`` owns its row's end state: nothing is written here for
        it, because a ``failed`` upsert after the operation deleted its row
        would create the row again (#1115).
        """
        # Deferred + optional import (see _resolve_job_store): only reached when
        # a durable store is configured, so server.jobstore is importable here.
        from server.jobstore import (  # noqa: PLC0415
            SlotDenied,
            lease_heartbeat_interval,
        )

        store = cast(Any, self._job_store)
        delay = 0.05
        while True:
            grant = asyncio.ensure_future(
                asyncio.to_thread(store.try_start, session_id, **_own_lease())
            )
            try:
                # Grant happens in a worker thread (the store's sync API drives
                # its own loop via asyncio.run; calling it on the event loop
                # would conflict), so run it via to_thread.
                granted = await asyncio.shield(grant)
                if isinstance(granted, dict) and granted.get("granted") is False:
                    # The row is another caller's run: never start a second one (#1209).
                    raise EmitInProgressError(
                        f"session {session_id!r} is already being processed; retry"
                    )
                break
            except asyncio.CancelledError:
                # #1199: detached, so a second cancellation cannot skip the release.
                release = asyncio.create_task(
                    self._release_cancelled_grant(store, session_id, grant),
                    name=f"release-grant:{session_id}",
                )
                self._detached_runs.add(release)
                release.add_done_callback(self._detached_runs.discard)
                await asyncio.shield(release)
                raise
            except SlotDenied:
                if _SETUP_RUN.get() == (session_id, True):  # the poller's sweep must not wait
                    raise EmitInProgressError(f"no free slot to set up {session_id!r}") from None
                await asyncio.sleep(delay)
                delay = min(delay * 2, 1.0)  # bounded exponential backoff
        # The grant's stamp names this run; only it may move the row (#1223).
        stamp = ((granted or {}).get("admission") or {}).get("started_at")
        if on_granted is not None:
            on_granted()  # #1199: no await since the grant, so a cancel cannot land before this
        # Renew this job's lease while the pipeline runs, so a HEALTHY long plan
        # is never reclaimed as a dead one. Runs on the event loop, which the
        # off-loop worker deliberately keeps free (#219).
        renew = asyncio.create_task(
            self._renew_lease(store, session_id, lease_heartbeat_interval(), stamp)
        )

        async def _run() -> Any:
            if stamp:  # to_thread copies the context into process()
                _RUN_GRANT.set((session_id, stamp))
            try:
                if operation is not None:
                    return await asyncio.to_thread(operation)
                return await asyncio.to_thread(
                    self.process,
                    session_id,
                    external_runner=external_runner,
                    llm=llm,
                    **({"revision": revision} if revision else {}),
                )
            except Exception as exc:
                # A crashed run must not leak its concurrency slot: mark the durable
                # row failed (terminal, off `running`) with a reason so the cap
                # frees and never-overclaim holds. Best-effort; re-raise the
                # original error so the caller's contract is unchanged.
                # #1316: a refused revision never began; its row is already set back.
                refused = revision and isinstance(exc, (PlanMismatchError, EmitInProgressError))
                if operation is not None or refused or isinstance(exc, SessionFinalError):
                    raise
                try:
                    await asyncio.to_thread(
                        store.mirror_unless_running,
                        session_id,
                        holder=stamp,
                        service_status="failed",
                        error=f"process() raised: {exc}",
                    )
                except Exception:  # noqa: BLE001 — never mask the original failure
                    logger.warning(
                        "failed to mark durable job %s failed after process() raised",
                        session_id,
                    )
                raise

        def _finish(t: asyncio.Task[Any]) -> None:
            renew.cancel()
            self._detached_runs.discard(t)
            if not t.cancelled():
                t.exception()

        work = asyncio.create_task(_run())
        self._detached_runs.add(work)
        work.add_done_callback(_finish)
        return await asyncio.shield(work)

    @staticmethod
    async def _renew_lease(store, job_id: str, interval: float, holder: str | None = None) -> None:
        """Refresh ``job_id``'s lease every ``interval`` seconds until cancelled.

        Best-effort: a transient DB hiccup must not kill the run, and one missed
        renewal is harmless (the TTL is several intervals wide). Stops early once
        the row is no longer ``running`` — the job went terminal on its own.
        """
        while True:
            await asyncio.sleep(interval)
            try:
                if not await asyncio.to_thread(store.heartbeat, job_id, holder=holder):
                    return
            except Exception as exc:  # noqa: BLE001 — a renewal is best-effort
                logger.warning("failed to renew the lease for plan %s: %s", job_id, exc)

    @_one_action_at_a_time
    def _apply_revision(self, session_id: str, revision: PlanRevision) -> PlanSession:
        """Put the new text in, only over the version the caller read (#1316).

        Called by the run itself, so its grant keeps other writers out until the
        new text is planned. A refusal frees the granted row and changes nothing.
        """
        session = self.get(session_id)
        try:
            with self._emit_lock(session_id):
                if plan_version(session) != revision.expected_version:
                    raise PlanMismatchError(session)
                _refuse_final(session, "edits")
                session.plan.description = revision.plan.description
                session.plan.criteria = revision.plan.criteria
                session.plan.raw_text = revision.plan.raw_text
                session.plan.source_format = revision.plan.source_format
                session.review = None
                session.status = "processing"
        except PlanServiceError:
            self._mirror(session)
            raise
        return session

    def _detect_and_plan_type(self, session: PlanSession) -> tuple[NormalizedPlan, object]:
        """Detect → reconnoiter → route tier → enrich → plan-type select.

        Returns the fully-classified, enriched plan and its plan-type descriptor.
        """
        # RFC-0010: reconnaissance runs between detect and plan-type — software is
        # already known (skip recon otherwise), and the RepoMap must inform
        # plan-type selection, decomposition and the language used at emit.
        detected = detect_apply(session.plan)
        detected = self._reconnoiter(session, detected)
        # Factory#273 (#283): lightweight injection scan over the intake TEXT of
        # untrusted (issue/spec-derived) content — one more classification
        # signal on the RFC-0011 tier seam, not a new pipeline stage. A flagged
        # body forces tier=hard below, so it lands in human review instead of
        # auto-tiering. Trusted operator text skips the scan.
        session.injection_scan = self._scan_intake_text(detected)
        # RFC-0011 (#182): resolve the final difficulty tier now that recon has
        # set change_mode. A migration (rewrite) forces `hard` — opus, full
        # decompose (PFactory never skips planning in process — the wave executor
        # skip only applies downstream in AIFactory), blocking human approval.
        # Highest of {carried, forced} wins. Stamped on the plan so the emit-time
        # tier_profile (#181) overrides execution/review_tier/tfactory accordingly.
        resolved_tier = _route_tier(
            detected.autonomy_tier,
            is_migration=detected.change_mode == "migration",
            injection_flagged=session.injection_scan.get("verdict") == "flagged",
        )
        if resolved_tier is not None and resolved_tier != detected.autonomy_tier:
            detected = detected.model_copy(update={"autonomy_tier": resolved_tier})
        disabled: tuple[set[str], set[str]] = (set(), set())
        if session.project_id and self._disabled_sources_resolver:
            try:
                disabled = self._disabled_sources_resolver(session.project_id)
            except Exception:  # noqa: BLE001 - resolver failure must leave processing available
                logger.warning("Could not resolve disabled plan sources", exc_info=True)
        plan = self._enrich(plan_type_apply(detected), disabled)
        descriptor = select_for(plan)
        return plan, descriptor

    @staticmethod
    def _scan_intake_text(plan: NormalizedPlan) -> dict:
        """Injection-scan verdict for the plan's intake text (Factory#273).

        TEXT ONLY — scans the ingested issue/spec body (``raw_text``, falling
        back to title + description), never repo content (that is AIFactory's
        pre-coder gate, AIFactory#805). Trusted operator content is skipped.
        """
        from plan.detect.content_scan import scan_text  # noqa: PLC0415

        if plan.content_trust != "untrusted_user_content":
            return {"verdict": "skipped", "reason": "content not marked untrusted"}
        text = plan.raw_text or f"{plan.title}\n{plan.description}"
        hits = scan_text(text)
        if hits:
            return {
                "verdict": "flagged",
                "reason": f"likely injection payload: {'; '.join(hits[:3])}",
            }
        return {"verdict": "pass", "reason": ""}

    def record_downstream(self, payload: dict[str, Any], *, tenant_id: str | None = None) -> bool:
        """Fold a completion event into its plan session's feedback record (#998).

        True when stored. Zero, several or unverifiable matches store nothing:
        issue numbers repeat across repositories, so a wrong attachment is worse
        than none. ``StaleSessionError`` propagates for the caller to retry.
        """
        key = str(payload.get("correlation_key") or "")
        corr = payload.get("correlation")
        sid = corr.get("session_id") if isinstance(corr, dict) else None
        sessions, complete = self._list_sessions()
        if tenant_id is not None:  # another tenant's session is never attached to
            sessions = [s for s in sessions if s.tenant_id == tenant_id]
        if sid:
            match = [s for s in sessions if s.session_id == sid and s.correlation_key == key]
        else:
            match = [s for s in sessions if s.correlation_key == key]
        if len(match) != 1 or not (sid or complete):
            return False
        with self._action_lock(match[0].session_id):  # not across a delete (#1258)
            try:
                session = self.get(match[0].session_id)  # reload with its store version
            except PlanServiceError:
                return False  # deleted since the list
            state = session.downstream or ContractSyncState(correlation_key=key)
            try:
                session.downstream = fold_event(state, payload)
            except SyncError:
                return False
            self._save(session)
        return True

    def outcome_history(self, session: PlanSession) -> str:
        """Short outcome summary of earlier plans for this repo; ``""`` if none."""
        if not session.repo:
            return ""
        past = [
            s
            for s in self._all_sessions()
            if s.session_id != session.session_id
            and s.tenant_id == session.tenant_id
            and s.repo == session.repo
            and s.downstream is not None
        ]
        past.sort(key=lambda s: s.created_at, reverse=True)
        past = past[:5]
        if not past:
            return ""
        ds = [s.downstream for s in past if s.downstream is not None]
        reasons = list(dict.fromkeys(h["reason"] for d in ds for h in d.handbacks if h["reason"]))[
            :3
        ]
        unverified = {c for d in ds for c in (d.unverified_criteria or [])}
        coverage_known = any(d.unverified_criteria is not None for d in ds)
        est = [e["estimated_cost_usd"] for s in past if (e := s._downstream_summary())]
        act = [d.actual_cost_usd for d in ds if d.actual_cost_usd is not None]
        lines = [
            f"- {len(past)} earlier plan(s) with results; "
            f"handbacks: {sum(d.handback_count for d in ds)}",
            f"- recent handback reasons: {'; '.join(reasons) or 'none recorded'}",
            "- criteria TFactory did not verify: "
            + (str(len(unverified)) if coverage_known else "unknown (not reported)"),
        ]
        if any(est) or act:
            spend = f"${sum(act):,.2f}" if act else "not reported"
            estimate = f"${sum(e or 0 for e in est):,.2f}" if any(est) else "not available"
            lines.append(
                f"- cost: estimated monthly cloud cost {estimate}; "
                f"actual build+verify token spend {spend} (different quantities)"
            )
        return "\n".join(lines)

    def _org_context(self, session: PlanSession, plan: NormalizedPlan, llm: object) -> str:
        """The repository's org context pack for the LLM decompose prompt (#1198).

        Read only when an LLM will see it and reconnaissance read the repository:
        a non-software plan or a failed recon must not clone again.
        """
        if llm is None or plan.repo_map is None or not plan.repo_map.available:
            return ""
        return read_org_context(session.repo, session.base_ref)

    def _decompose(
        self, session: PlanSession, plan: NormalizedPlan, descriptor: object, *, llm=None
    ) -> EpicPlan:
        """Decompose into an epic, record LLM usage, inject implicit requirements."""
        # The per-run ceiling is enforced by record_usage() after each LLM call; the run's
        # base was reset in process(), so a pre-check here would always see 0 tokens.
        usage_sink: list[PlanUsage] = []
        epic = decompose(
            plan,
            descriptor=descriptor,
            llm=llm,
            usage_sink=usage_sink,
            history=self.outcome_history(session) if llm is not None else "",
            org_context=self._org_context(session, plan, llm),
        )
        for u in usage_sink:
            session.record_usage(u)
        # Complete the plan (RFC-0008 §3.1, #166): a user describes feature intent
        # but never the implicit runtime requirements of a deployable service
        # (boots / declares dependencies / health check / deployable). Inject them
        # as acceptance criteria BEFORE synthesize + gates so the completeness lens
        # and the service-requirements-covered readiness check see — and enforce —
        # a plan that demands the service actually runs.
        from plan.decompose.implicit_requirements import inject_into_epic

        inject_into_epic(plan, epic, descriptor)
        return epic

    def _build_review_runner(
        self,
        session: PlanSession,
        plan: NormalizedPlan,
        epic: EpicPlan,
        descriptor: object,
        external_runner,
    ):
        """Assemble the composed review runner: feasibility + deployment + template.

        Runs the additive analysis stages (each stamps the epic + yields findings)
        and returns a runner that folds their findings into the provider runner's
        output. Behaviour-preserving: each stage runs in the same order as before
        (feasibility → deployment → template) so the epic mutations and finding
        ordering are unchanged.
        """
        # Feasibility (#C): price the proposed shape, verify access. Estimates are
        # attached to the epic; findings are folded into the feasibility lens via a
        # composed external runner. RFC-0014: no dev-day effort estimate — the
        # scorer's difficulty/risk/autonomy on the contract replaces it.
        from plan.feasibility import assess_feasibility

        feasibility = assess_feasibility(plan, epic)
        epic.cost_estimate = feasibility.cost
        epic.access_requirements = feasibility.access

        # Deployment-aware planning (RFC-0013, #190): derive the `deployment`
        # block — CI/deploy surface, risk/scan/gate policy, best-effort DORA
        # context, deploy readiness — from reconnaissance + blast radius. Runs
        # BETWEEN feasibility and gates so the deployment ACs + readiness gaps it
        # injects are seen and enforced by review. Additive: yields no block/no
        # findings when there is no deployment dimension. Never raises.
        deployment_review_findings = _attach_deployment(plan, epic)

        # Template policy (#E). Enforcement is OPT-IN: a template's embedded policy
        # (required tags / allowed regions / IAM / baselines) gates review only when
        # the user explicitly selected it at intake — auto-matching is recorded as a
        # non-gating suggestion (help, never override).
        template_findings = _template_findings(session, plan, descriptor)

        def _composed_runner(p, e):
            out = list(external_runner(p, e)) if external_runner else []
            out.extend(feasibility.findings)
            out.extend(deployment_review_findings)
            out.extend(template_findings)
            return out

        return _composed_runner

    def _reconnoiter(self, session: PlanSession, plan: NormalizedPlan) -> NormalizedPlan:
        """Attach a static :class:`RepoMap` of the target repo (RFC-0010, #108).

        Reads the repo **statically, read-only** — never executes its code (see
        :mod:`plan.recon.clone`). Skipped for non-software plans and when no
        target repo was supplied at ingest; in both cases the plan stays in
        greenfield mode (``repo_map`` left ``None``). Never raises:
        :func:`reconnoiter` already degrades unreachable repos to an unavailable
        RepoMap, so a failure here cannot break the run.
        """
        if plan.target_kind == "non-software" or not session.repo:
            return plan
        repo_map = reconnoiter(session.repo, session.base_ref)
        # RFC-0015 §3.1: capture the per-project constitution from the same
        # read-only checkout so emit + the readiness check can consume it without
        # cloning again. Best-effort: None when the repo carries no constitution.
        from plan.emit.constitution import (  # noqa: PLC0415 - lazy: keep emit out of the service import graph
            read_constitution_md,
        )

        constitution_md = read_constitution_md(session.repo, session.base_ref)
        # RFC-0010 #111: a directional rewrite ("port X from L1 to L2", L1 == repo
        # language) is a migration, not a #109 language conflict.
        signal = classify_migration(plan, repo_map)
        change_mode = classify_change_mode(repo_map, is_migration=signal.is_migration)
        update: dict = {"repo_map": repo_map, "change_mode": change_mode}
        if constitution_md is not None:
            update["constitution_md"] = constitution_md
        if signal.is_migration:
            update["source_language"] = signal.source_language
            update["target_language"] = signal.target_language
            # Extract the behavioral contract (AST-only) + declare the migration
            # metadata the downstream factories consume.
            contract = inspect_source(
                session.repo, session.base_ref, signal.source_language or "python"
            )
            if contract is not None:
                update["migration"] = {
                    "source_language": signal.source_language,
                    "target_language": signal.target_language,
                    "behavioral_contract": contract.to_dict(),
                    "golden_corpus": build_golden_corpus_manifest(contract),
                    "equivalence": build_equivalence_block(
                        contract, signal.target_language or "rust"
                    ),
                }
        return plan.model_copy(update=update)

    def _enrich(
        self, plan: NormalizedPlan, disabled: tuple[set[str], set[str]] | None = None
    ) -> NormalizedPlan:
        """Attach live infra context from the adapters named in
        ``PFACTORY_ENRICH_ADAPTERS`` (comma-separated, e.g. ``aws``).

        Off by default (empty env). Each adapter's ``to_enrichment()`` is
        read-only and never raises, so a failed/absent environment just yields
        an ``available: false`` finding.
        """
        text = " ".join(
            [
                plan.title,
                plan.description,
                *(c.text for c in plan.criteria),
                plan.raw_text or "",
            ]
        )
        enrichment = plan.enrichment.model_copy(deep=True)

        # Does this plan target cloud/cluster infrastructure at all? Shared
        # heuristic so the readiness `enrichment-integrity` check, the infra
        # adapters below and the knowledge connectors below THAT can never
        # disagree — which they did, and #386 is the result.
        from plan.enrich.relevance import is_cloud_relevant

        cloud_relevant = is_cloud_relevant(plan)

        # ── infra adapters (probe AWS / k8s / …) ───────────────────────
        adapters, connectors = deployment_sources()
        if disabled:
            adapters = [name for name in adapters if name not in disabled[0]]
            connectors = [name for name in connectors if name not in disabled[1]]
            enrichment = enrichment.model_copy(
                update={
                    # A disabled source's earlier findings must not outlive it (#1205).
                    "infra": [
                        e
                        for e in enrichment.infra
                        if not (isinstance(e, dict) and e.get("adapter") in disabled[0])
                    ],
                    "knowledge": [
                        k
                        for k in enrichment.knowledge
                        if not (isinstance(k, dict) and k.get("connector") in disabled[1])
                    ],
                }
            )
        if adapters or connectors:
            register_builtin_sources()
        if adapters:
            # Only probe cloud/cluster infra when the plan actually targets it.
            cloud_adapters = {"aws", "azure", "gcp", "kubernetes", "openshift"}
            adapters = [n for n in adapters if n not in cloud_adapters or cloud_relevant]
        if adapters:
            from plan.enrich.base import get_adapter

            # Replace prior snapshots so a re-process doesn't multiply findings.
            infra = [
                e
                for e in enrichment.infra
                if not (isinstance(e, dict) and e.get("adapter") in adapters)
            ]
            for name in adapters:
                try:
                    infra.append(get_adapter(name).to_enrichment())
                except Exception as exc:
                    infra.append({"adapter": name, "available": False, "error": str(exc)})
            enrichment = enrichment.model_copy(update={"infra": infra})

        # ── knowledge connectors (review wiki / search best practices) ──
        # `best-practices` is a wholly cloud-infrastructure catalogue (EKS, RDS,
        # ElastiCache, Well-Architected), so it is gated on the SAME judgement
        # the infra adapters above are gated on. Without that, a plan whose own
        # cost estimate reads `source: no-resources` was cited AWS RDS Multi-AZ
        # and EKS network management — matched out of its own OUT-OF-SCOPE
        # sentence ("Out of scope: ... a database") — under a `why` string that
        # asserts "the plan should follow it" (#386).
        connectors = [name for name in connectors if name != "best-practices" or cloud_relevant]
        if connectors:
            from plan.enrich.knowledge.base import get_connector

            wiki_root = os.environ.get("PFACTORY_WIKI_ROOT")
            knowledge = [
                k
                for k in enrichment.knowledge
                if not (isinstance(k, dict) and k.get("connector") in connectors)
            ]
            for name in connectors:
                try:
                    kw = _knowledge_connector_kwargs(name, wiki_root)
                    knowledge.extend(get_connector(name, **kw).to_enrichment(text, limit=8))
                except Exception:
                    continue
            enrichment = enrichment.model_copy(update={"knowledge": knowledge})

        return plan.model_copy(update={"enrichment": enrichment})

    # ── approval ───────────────────────────────────────────────────────

    def _refresh_readiness(self, session: PlanSession, *, save: bool = True) -> PlanSession:
        """Bring the stored readiness verdicts up to the current gate logic (#450).

        Every gate that consults ``unwaived_hard_failures`` routes through here
        first, so a fixed check unblocks the sessions it wrongly failed without a
        re-plan and without a waiver for a defect that never existed. Cheap and
        LLM-free (the checks are pure); the recomputed verdicts are persisted so
        the stored record matches the decision that was just made.
        """
        if session.review is None or session.epic is None:
            return session
        refresh_readiness(session.review, session.plan, session.epic)
        if save:
            self._save(session)
        return session

    @_one_action_at_a_time
    def re_gate(self, session_id: str) -> PlanSession:
        """Recompute readiness alone, without re-running planning (#450).

        The cheap, non-destructive remedy for a stale verdict: no LLM, no lost
        review state, no waiver on the audit trail.
        """
        session = self.get(session_id)
        self._refuse_before_bootstrap(session)
        with self._holding_row(session):
            _refuse_final(session, "re-gates", _DISCARDED)
            if session.review is None or session.epic is None:
                raise PlanServiceError("process the plan before re-running the readiness gate")
            return self._refresh_readiness(session)

    @_one_action_at_a_time
    def approve(  # noqa: PLR0913 - provider review provenance travels with approval
        self,
        session_id: str,
        *,
        approver: str,
        feedback: str | None = None,
        user_id: str | None = None,
        auth_kind: str = "unknown",
        approver_display: str | None = None,
        provider: str | None = None,
        provider_user_id: int | None = None,
        username: str | None = None,
        pr_number: int | None = None,
        approved_head_sha: str | None = None,
        _save: bool = True,
        _session: PlanSession | None = None,
    ) -> PlanSession:
        session = _session if _session is not None else self.get(session_id)
        with self._holding_row(session) if _save else nullcontext():
            if session.source_artifacts is not None and session.status == "emitted":
                raise ArtifactSessionError("artifact session already emitted")
            _refuse_final(session, "approvals")
            if (
                session.issue_stage_requested or session.stage_state
            ) and auth_kind != "provider_review":
                raise PlanServiceError("staged plans require PR approval")
            if session.review is None:
                raise PlanServiceError("process the plan before approving")
            # A repeat would overwrite who approved and when (#1286). Two go
            # through: the stage machine re-applying a PR approval, and a
            # signed-in user approving after a token approval, which emit needs.
            given = session.review.human_approval
            if (
                session.status == "approved"
                and auth_kind != "provider_review"
                and not (auth_kind == "user" and given.auth_kind != "user")
                and approval_is_valid(session.review, session.plan)
            ):
                raise ApprovalError(f"this plan is already approved by {given.approved_by}")
            self._refresh_readiness(session, save=_save)
            approve_review(
                session.review,
                session.plan,
                approver=approver,
                feedback=feedback,
                user_id=user_id,
                auth_kind=auth_kind,
                provider=provider,
                provider_user_id=provider_user_id,
                username=username,
                pr_number=pr_number,
                approved_head_sha=approved_head_sha,
            )
            if session.source_artifacts is not None:
                session.review.human_approval.approver_display = approver_display or user_id
            session.status = "approved"
            if _save:
                self._save(session)
        return session

    @_one_action_at_a_time
    def waive(
        self, session_id: str, *, check_ids: list[str], reason: str, waived_by: str
    ) -> PlanSession:
        """Record a human waiver of one or more hard readiness failures (#77).

        Mirrors :meth:`approve`'s shape: requires the plan to have been processed
        (so a readiness report exists). Lets :class:`WaiverError` propagate — the
        route maps it to 400.
        """
        from plan.review.readiness.waiver import waive as waive_review

        session = self.get(session_id)
        self._refuse_before_bootstrap(session)
        with self._holding_row(session):
            _refuse_final(session, "waivers", _DISCARDED)
            if session.review is None:
                raise PlanServiceError("process the plan before waiving")
            # #450: waive against the CURRENT verdict. Waiving a stale failure would
            # record a human accepting a risk the code no longer finds — the audit
            # trail's worst outcome. `waive_review` refuses a check that is not
            # currently a hard failure, so refreshing first is what makes that true.
            self._refresh_readiness(session)
            waive_review(
                session.review,
                session.plan,
                check_ids=check_ids,
                reason=reason,
                waived_by=waived_by,
            )
            self._save(session)
            return session

    @_one_action_at_a_time
    def reject(self, session_id: str, *, approver: str, feedback: str) -> PlanSession:
        session = self.get(session_id)
        with self._holding_row(session):
            _refuse_final(session, "rejections")
            if session.review is None:
                raise PlanServiceError("process the plan before rejecting")
            # A repeat would overwrite who rejected and publish the event again (#1286).
            if session.status == "rejected":
                who = session.review.human_approval.approved_by
                raise ApprovalError(f"this plan is already rejected by {who}")
            reject_review(session.review, session.plan, approver=approver, feedback=feedback)
            session.status = "rejected"
            session.bootstrap_owed = False
            session.rejected_text = _authored(session.plan)
            # Terminal too: emit the completion event with a synthetic key (no issue#).
            session.correlation_key = correlation_key_for(session)
            self._save(session)
        notify_completion(session)  # after the save: a lost write publishes nothing
        return session

    @_one_action_at_a_time
    def discard(
        self,
        session_id: str,
        *,
        actor: str,
        reason: str,
        expected_status: str | None = None,
        stop_run: bool = False,
    ) -> PlanSession:
        """Abandon a session outright — "this should not exist" (#360).

        Deliberately NOT the same thing as :meth:`reject`, and deliberately not
        implemented in terms of it:

        * ``reject`` means *this plan is wrong, fix it*. It writes a rejection
          into ``session.review``, so it REQUIRES a processed session, and it
          leaves the card in ``human_review`` awaiting that edit.
        * ``discard`` means *this was never real work* — a mis-ingested probe, a
          duplicate, an experiment. It is valid from any status except
          ``emitted``, and that is the point: it works precisely where ``reject``
          cannot, on a session that was ingested and never planned.

        Before this existed such a session could not be cleared at all: ``reject``
        refused for want of a review, no delete route existed, and the only
        columns reaching ``done`` were ``approved``/``emitted`` — so the only way
        to clear the cockpit was to record junk as an approved plan. A false
        audit trail is worse than a stuck card, so the honest fix is a status
        that says what actually happened.

        ``reason`` is required rather than optional: removal is the one
        transition with no artefact left behind to explain itself, so if nobody
        has to say why, the record of why is simply lost.

        Discarding an already-discarded session is a no-op rather than an error —
        the caller's intent is satisfied, and a cleanup action that fails on a
        retry invites exactly the double-click that would otherwise 400.

        ``expected_status`` (#1271): discard only a session that still has this
        status, else :class:`StatusMismatchError`. Approve shares this method's
        action lock. Emit does not, so its lock is taken too.

        ``stop_run`` (CFactory #584): end the planning run that holds the session,
        if any. Refused for an approved or emitted plan. Without the shared job and
        session stores no run can be ended, and the answer is 409 while planning.
        """
        held = nullcontext() if expected_status is None else self._emit_lock(session_id)
        with held:
            return self._discard(session_id, actor, reason, expected_status, stop_run)

    def _run_stamp(self, session_id: str) -> str | None:
        """The stamp of the grant a run holds the row with, when a stop can end it."""
        if self._job_store is None or self._session_store is None:
            return None  # neither the slot nor the other replicas can be fenced
        try:
            row = cast(Any, self._job_store).get(session_id) or {}
        except Exception as exc:  # noqa: BLE001 - fail closed
            raise self._unconfirmed_run(session_id, exc) from None
        if row.get("lifecycle_state") != "running":
            return None
        return cast("str | None", (row.get("admission") or {}).get("started_at"))

    def _take_over_run(self, session_id: str, stamp: str) -> str | None:
        """The grant taken from the run stamped ``stamp``, or None when none was taken."""
        try:
            taken: str | None = cast(Any, self._job_store).take_over_run(session_id, stamp)
            return taken
        except Exception as exc:  # noqa: BLE001 - fail closed
            raise self._unconfirmed_run(session_id, exc) from None

    @staticmethod
    def _unconfirmed_run(session_id: str, exc: Exception) -> EmitInProgressError:
        logger.warning("could not take over the run of %s: %s", session_id, exc)
        return EmitInProgressError(f"cannot confirm session {session_id!r} is not running; retry")

    def _discard(
        self,
        session_id: str,
        actor: str,
        reason: str,
        expected_status: str | None,
        stop_run: bool,
    ) -> PlanSession:
        # The grant first, the session second: an approval between the two shows in
        # the session, and a run started after it has another stamp (#584).
        stamp = self._run_stamp(session_id) if stop_run else None
        if stamp:
            # Ending a run needs the stored status; a cached copy may be behind.
            read = self._load_from_store(session_id)
            if read is None:
                raise self._unconfirmed_run(session_id, PlanServiceError("no stored status"))
            session = read
        else:
            session = self.get(session_id)
        if stop_run:
            _refuse_accepted(session)
        if session.status == "discarded":
            # A re-run may hold a discarded plan.
            self._refuse_while_running(session_id, fail_closed=True)
            return session
        taken = self._take_over_run(session_id, stamp) if stamp else None
        if stop_run and not taken and session.status in _TRANSIENT:
            # A run this process shows but cannot end would write over the discard.
            raise EmitInProgressError(f"session {session_id!r} is being processed; retry")
        kept = {"taken": taken} if taken else {}
        with self._holding_row(session, **kept):
            if expected_status is not None or stop_run:
                session = self.get(session_id)  # what the last holder of the row left
                if session.status == "discarded":  # another replica got there first
                    return session
                if stop_run:
                    _refuse_accepted(session)
                elif session.status != expected_status:
                    raise StatusMismatchError(session_id, session.status, str(expected_status))
            _refuse_final(session, "discards", frozenset({"emitted"}))
            # Captured BEFORE the mutation below — board_state() is derived from
            # status, so reading it afterwards would report "done" for every discard
            # and lose the only interesting part of the record.
            from_status = session.status
            session.status = "discarded"
            session.bootstrap_owed = False
            session.discard = {
                "actor": actor,
                "reason": reason,
                "at": datetime.now(UTC).isoformat(),
                # The status it was abandoned FROM. Without it the record cannot
                # distinguish a probe binned before anyone looked at it from a fully
                # reviewed plan someone decided to drop.
                "from_status": from_status,
            }
            # Terminal: same synthetic-key path as reject, since a discarded session
            # may never have reached emit and so carries no issue number.
            session.correlation_key = correlation_key_for(session)
            self._save(session)
        notify_completion(session)
        return session

    def discard_stale_ingested(
        self, max_age_seconds: float, *, now: datetime | None = None
    ) -> list[str]:
        """Discard ``ingested`` sessions older than ``max_age_seconds`` (#808).

        An ingested session nobody processes or discards otherwise stays
        ``queued`` in ``job_states`` forever. This gives it the same terminal
        exit a human discard does. Returns the discarded ids; a session that
        fails (bad ``created_at``, a lost race with another replica) is logged
        and skipped.
        """
        current = now or datetime.now(UTC)
        discarded: list[str] = []
        listed_sessions, complete = self._list_sessions()
        for listed in listed_sessions:
            if listed.status != "ingested":
                continue
            sid = listed.session_id
            try:
                # Re-read: another replica may have started processing it since the list.
                session = self.get(sid)
                age = (current - datetime.fromisoformat(session.created_at)).total_seconds()
                if session.status != "ingested" or age <= max_age_seconds:
                    continue
                self.discard(
                    sid,
                    actor="system:stale-ingest-sweep",
                    reason=f"ingested {age / 3600:.0f}h ago and never processed (#808)",
                    expected_status="ingested",  # it may move on after the check (#1271)
                )
            except (PlanServiceError, SessionStoreError, ValueError, TypeError) as exc:
                logger.warning("failed to discard stale ingested session %s: %s", sid, exc)
                continue
            discarded.append(sid)
        end_orphaned = getattr(self._job_store, "end_orphaned_queued", None)
        if end_orphaned is not None and not complete:
            # A live session missing from a partial list would be ended as an orphan.
            logger.warning("skipping the orphaned job_states pass: session list incomplete")
        elif end_orphaned is not None:
            try:
                count = end_orphaned(
                    current - timedelta(seconds=max_age_seconds),
                    {session.session_id for session in listed_sessions},
                )
                if count:
                    logger.info("stale ingest sweep ended %d orphaned job_states row(s)", count)
            except Exception as exc:  # noqa: BLE001 — the sweep must never raise
                logger.warning("failed to end orphaned queued job_states rows: %s", exc)
        return discarded

    @_one_action_at_a_time
    def delete_session(
        self,
        session_id: str,
        *,
        actor: str,  # noqa: ARG002 — see the docstring: unused, but the contract requires it
        tenant_id: str | None = None,
    ) -> dict[str, str]:
        """Remove a terminal session outright — the row, not just a status (#798).

        Unlike ``discard`` (which still records the session, marked abandoned),
        this erases it: the discarded/rejected probe rows a nightly regression
        job leaves behind have no reason to accumulate forever. Restricted to
        :data:`DELETABLE_STATUSES` — see that constant for why ``emitted`` is
        excluded.

        Raises :class:`PlanInputError` for an unknown id, naming the status for
        one not yet deletable, and — with ``tenant_id`` set and mismatched —
        the SAME unknown-id error, so the endpoint cannot be used to probe
        another tenant's session ids (matching ``_guard_tenant``'s 404).

        ``actor`` is required by the audit-log contract the route follows
        (matching ``discard``/``reject``'s signatures) but unused here: unlike
        ``discard``, there is no surviving record to attach it to once the
        session is gone — the route logs it instead.
        """
        try:
            session = self.get(session_id)
        except PlanServiceError:
            raise PlanInputError(f"unknown session '{session_id}'") from None
        if tenant_id is not None and session.tenant_id != tenant_id:
            raise PlanInputError(f"unknown session '{session_id}'")
        if session.status not in DELETABLE_STATUSES:
            raise SessionNotDeletableError(
                f"cannot delete session '{session_id}' with status '{session.status}'"
            )
        # Store first (#798): a store failure must not leave a session the
        # store still has but this process has already forgotten.
        store = self._session_store
        if store is not None and not store.delete(session_id):
            # The row was already gone: this copy came from the local cache, which
            # `get()` falls back to when the store returns nothing — another
            # replica deleted it. Reporting 200 for a deletion that did not happen
            # would be a lie, and would write an audit record for it. Drop the
            # stale cache entry and answer as for any unknown id. Found reviewing
            # #798.
            with self._store_lock:
                self._sessions.pop(session_id, None)
            raise PlanInputError(f"unknown session '{session_id}'")
        with self._store_lock:
            self._sessions.pop(session_id, None)
            self._on_disk.pop(session_id, None)  # the id may be used again (#584)
            # The JSON mirror too, or the delete does not survive a restart:
            # _load_all() re-reads the file at boot and _import_sessions_into_store()
            # re-INSERTs it (a deleted id is not "already stored"), so the row and
            # the board entry both come back. Found reviewing #798.
            try:
                (self._store_dir / f"{session_id}.json").unlink(missing_ok=True)
            except OSError as exc:  # a disk hiccup must not fail the request
                logger.warning("failed to remove persisted session %s: %s", session_id, exc)
        return {
            "session_id": session.session_id,
            "status": session.status,
            "title": session.plan.title,
        }

    # ── emit ───────────────────────────────────────────────────────────

    @contextmanager
    def _emit_lock(self, session_id: str, *, live: bool = False) -> Iterator[None]:
        """One emit per session: in this process, and for live emits everywhere.

        The thread lock covers this process (#725). A live emit with a shared
        store also takes the session row's emit lease (#758), so a second
        replica is refused rather than creating a second epic. A store that
        cannot be asked refuses too: we cannot confirm no emit is running. Dry
        runs create nothing, so they never wait on or block a real emit.
        """
        with self._store_lock:
            lock = self._emit_locks.setdefault(session_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise EmitInProgressError(f"an emit is already running for session {session_id!r}")
        try:
            store = self._session_store if live else None
            if store is None:
                yield
                return
            owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
            cached = self._sessions.get(session_id)
            unknown = False
            try:
                # The lease lives on the row, and a missing row cannot be
                # leased: store a session that never reached the store (it was
                # down at the time), or False would falsely mean "held".
                if store.get(session_id) is None:
                    if cached is None:
                        unknown = True
                    else:
                        self._insert_new(store, cached)
                acquired = not unknown and store.acquire_emit_lease(
                    session_id, owner, _emit_lease_ttl()
                )
            except Exception as exc:  # noqa: BLE001 — fail closed, never emit unguarded
                logger.warning("emit lease for %s could not be taken: %s", session_id, exc)
                raise EmitInProgressError(
                    f"cannot confirm no concurrent emit of session {session_id!r}; retry shortly"
                ) from None
            if unknown:
                raise PlanServiceError(f"unknown session '{session_id}'")
            if not acquired:
                raise EmitInProgressError(
                    f"an emit of session {session_id!r} is already running on another replica; "
                    "if that replica stopped, retry after its lease expires (30 minutes by "
                    "default)"
                )
            token = _EMIT_LEASE.set((session_id, owner))
            try:
                yield
            finally:
                _EMIT_LEASE.reset(token)
                try:
                    store.release_emit_lease(session_id, owner)
                except Exception as exc:  # noqa: BLE001 — the TTL frees it
                    logger.warning("emit lease for %s was not released: %s", session_id, exc)
        finally:
            lock.release()

    def _confirm_emit_lease(self, session_id: str) -> None:
        """Renew the live emit's lease before sending; refuse once it is gone (#1234).

        No lease here (dry run, no shared store): nothing to check.
        """
        held = _EMIT_LEASE.get()
        if held is None or held[0] != session_id:
            return
        try:
            kept = cast(Any, self._session_store).renew_emit_lease(
                session_id, held[1], _emit_lease_ttl()
            )
        except Exception:  # noqa: BLE001 - fail closed
            logger.warning("could not renew the emit lease of %s", session_id, exc_info=True)
            kept = False
        if not kept:
            # No retry marker of the emitter in this text: the create must not be retried.
            raise EmitInProgressError(
                f"lost the emit lease of session {session_id!r}; nothing more was sent, "
                "emit it again"
            )

    @contextmanager
    def _leased_writes(self, session_id: str, provider: Any) -> Iterator[Any]:
        """``provider`` for the handoff's issue writes: each needs the live lease (#1234)."""
        try:
            yield _LeasedProvider(provider, partial(self._confirm_emit_lease, session_id))
        except EmitInProgressError:
            logger.warning("emit lease lost: issue of %s left as it was", session_id)

    def emit(self, session_id: str, **kwargs: Any) -> PlanSession:
        """Emit the epic + children to GitHub; see :meth:`_emit`."""
        live = not kwargs.get("dry_run", True)
        with self._emit_lock(session_id, live=live):
            first = self.get(session_id)
            if first.issue_stage_requested or first.stage_state:
                raise PlanServiceError("staged plans emit only through the stage handoff")
            with self._holding_row(first):
                current = self.get(session_id)
                _refuse_final(current, "emits", _DISCARDED)
                # Under the lease, read what the last holder left. A partial emit
                # (#119) is not "emitted", so it still resumes.
                if (
                    live
                    and self._session_store is not None
                    and current.status == "emitted"
                    and current.emitted_issue_number is not None
                    # Another repository goes on to _emit, which refuses it (#1296).
                    and not _other_repo(current.emit_repo, kwargs["repo"])
                ):
                    return current
                return self._emit(session_id, **kwargs)

    def emit_contract(self, session_id: str, **kwargs: Any) -> PlanSession:
        """Emit the signed Task Contract; see :meth:`_emit_contract`."""
        with self._emit_lock(session_id, live=not kwargs.get("dry_run", True)):
            first = self.get(session_id)
            staged = first.issue_stage_requested or first.stage_state
            if staged and not kwargs.get("stage_handoff"):
                raise PlanServiceError(
                    "staged plans emit only after PR approval in the stage machine"
                )
            with self._holding_row(first):
                _refuse_final(self.get(session_id), "emits", _DISCARDED)
                return self._emit_contract(session_id, **kwargs)

    def bootstrap_issue_stage(
        self, session_id: str, *, provider: Any = None, owed_only: bool = False
    ) -> PlanSession:
        """Process an issue and open its intent draft PR once.

        A busy refusal leaves ``bootstrap_owed`` for the poller; any other failure
        before ``stage_state`` clears it, so a broken setup cannot loop (#1234).
        ``owed_only`` (the poller's first setup) goes on only while it is owed.
        """
        return self._bootstrap_issue_stage(session_id, provider=provider, owed_only=owed_only)

    @contextmanager
    def _ending_failed_setup(self, session_id: str) -> Iterator[None]:
        """A setup that fails before ``stage_state`` is not owed any more (#1234)."""
        try:
            yield
        except (EmitInProgressError, StaleSessionError, SessionStoreError):
            raise
        except Exception:
            # Under the row: this attempt's grant if it still has one (a superseded
            # one is refused), else a new one (refused while a run holds it, so the
            # obligation stays).
            with suppress(PlanServiceError), self._holding_row(self.get(session_id)):
                session = self.get(session_id)
                if session.bootstrap_owed and not session.stage_state:
                    session.bootstrap_owed = False
                    self._save(session, strict=False)  # keep the original error
            raise

    def _bootstrap_issue_stage(
        self, session_id: str, *, provider: Any, owed_only: bool
    ) -> PlanSession:
        from plan.stage_machine import bootstrap_intent_pr, load_stage_policy  # noqa: PLC0415
        from runners.github.providers.factory import get_provider  # noqa: PLC0415

        with (
            self._emit_lock(session_id, live=True),
            asyncio.Runner() as runner,
            ExitStack() as held,
            self._ending_failed_setup(session_id),
        ):
            session = self.get(session_id)
            if not session.issue_stage_requested and not session.stage_state:
                raise PlanServiceError("issue staging was not selected at intake")
            if _dropped(session, owed_only):
                return session
            if session.stage_state and session.stage_state.get("pr_number"):
                return session
            if not session.repo or session.origin_issue_number is None:
                raise PlanServiceError("issue stage requires a repository and issue number")
            provider = provider or get_provider(session.provider, session.repo)

            async def first_run() -> None:
                # Set inside the coroutine: the runner keeps the context it was entered with.
                token = _SETUP_RUN.set((session_id, owed_only))
                try:
                    await self.process_async(session_id)
                finally:
                    _SETUP_RUN.reset(token)

            if not session.stage_state:
                runner.run(first_run())
                session = self.get(session_id)  # process() saved a newer CAS version
            held.enter_context(self._holding_row(session))  # no other run from here (#1223)
            session = self.get(session_id)
            # Rejected, discarded or published by another before the hold.
            if _dropped(session, owed_only) or (session.stage_state or {}).get("pr_number"):
                return session
            trusted_base = runner.run(provider.get_default_branch())
            if session.base_ref and session.base_ref != trusted_base:
                raise PlanServiceError("repository default branch changed since issue intake")
            policy = load_stage_policy(cast(str, session.repo), trusted_base)
            if session.stage_state:
                state = StageJobState(**session.stage_state)
                if state.base_ref != trusted_base:
                    raise PlanServiceError("policy branch changed during bootstrap")
            else:
                short = slugify(session.plan.title, max_len=32)
                state = StageJobState(
                    tenant_id=session.tenant_id,
                    provider=session.provider,
                    repo=cast(str, session.repo),
                    issue_number=cast(int, session.origin_issue_number),
                    project_id=session.project_id,
                    base_ref=trusted_base,
                    base_sha=policy.base_sha,
                    source_branch=f"factory/{session.origin_issue_number}-{short}",
                    artifact_slug=(
                        f"{datetime.now(UTC):%Y-%m-%d}-{session.origin_issue_number}-{short}"
                    ),
                    stage_status="bootstrap_pending",
                )
                session.stage_state = asdict(state)
                self._save(session)

            def record_pending_head(sha: str) -> None:
                state.pending_head_sha = sha
                session.stage_state = asdict(state)
                self._save(session)

            def record_publication(at: str) -> None:
                state.last_comment_since = at
                state.pending_published_at = at
                session.stage_state = asdict(state)
                self._save(session, strict=False)  # the final save carries it

            state = runner.run(
                bootstrap_intent_pr(
                    state,
                    provider,
                    session,
                    before_push=record_pending_head,
                    after_push=record_publication,
                ),
                context=copy_context(),  # the callbacks save under this grant (#1238)
            )
            session = self.get(session_id)
            session.stage_state = asdict(state)
            self._save_after_effect(
                session, f"draft PR #{state.pr_number} on branch {state.source_branch}"
            )
            return session

    def poll_issue_stage(  # noqa: PLR0911, PLR0912, PLR0915 - one guarded transition per poll
        self, session_id: str, *, provider: Any = None
    ) -> PlanSession:
        """Consume a bound PR approval and move one stage under the emit lease."""
        from plan.stage_machine import (  # noqa: PLC0415
            advance_stage_on_pr,
            approve_stage_markdown,
            load_stage_policy,
            sync_stage_label,
        )
        from plan.stage_policy import verify_bound_approval  # noqa: PLC0415
        from runners.github.providers.factory import get_provider  # noqa: PLC0415

        with (
            self._emit_lock(session_id, live=True),
            asyncio.Runner() as runner,
            ExitStack() as held,  # the row's grant, once a plan is being approved
        ):
            session = self.get(session_id)
            raw = session.stage_state
            if (
                session.status == "discarded"
                or not raw
                or (
                    raw.get("current_stage") not in {"intent", "spec", "plan"}
                    and not (
                        raw.get("current_stage") == "approved"
                        and raw.get("stage_status") == "handoff_pending"
                    )
                )
            ):
                return session
            self._refuse_while_running(session_id)  # no stage change during a run (#1223)
            state = StageJobState(
                **{
                    **raw,
                    # A copy: a poll refused at the row gate must not consume a comment.
                    "consumed_comment_ids": list(raw.get("consumed_comment_ids", [])),
                    "approvals": [BoundApproval(**a) for a in raw.get("approvals", [])],
                }
            )
            provider = provider or get_provider(state.provider, state.repo)

            # Read the stored status, not `session`: a discard may land during a
            # provider call. `session` keeps its version, so a late save still refuses.
            def discarded() -> bool:
                return self.get(session_id).status == "discarded"

            def refuse_discarded() -> None:
                _refuse_final(self.get(session_id), "stage changes", _DISCARDED)

            def needs_human(message: str) -> PlanSession:
                held.enter_context(self._holding_row(session))
                if discarded():
                    return self.get(session_id)
                state.current_stage = "needs_human"
                state.stage_status = "failed"
                session.status = "needs_human"
                if session.review and session.review.human_approval:
                    session.review.human_approval.approved = False
                session.stage_state = asdict(state)
                self._save(session)
                runner.run(sync_stage_label(provider, state.issue_number, "needs_human"))
                if hasattr(provider, "add_comment"):
                    runner.run(provider.add_comment(str(state.issue_number), message))
                return session

            pr = runner.run(provider.fetch_pr(state.pr_number))
            if pr.target_branch != state.base_ref:
                return needs_human("Stage PR target branch changed; human review is required.")
            if pr.state != "open":
                held.enter_context(self._holding_row(session))
                if discarded():
                    return self.get(session_id)
                state.current_stage = "needs_human"
                state.stage_status = "failed"
                session.status = "discarded"
                session.stage_state = asdict(state)
                self._save(session)
                runner.run(sync_stage_label(provider, state.issue_number, "needs_human"))
                if hasattr(provider, "add_comment"):
                    runner.run(
                        provider.add_comment(
                            str(state.issue_number),
                            "Stage PR was closed; human review is required.",
                        )
                    )
                return session
            if state.provider == "github":
                live_sha = runner.run(provider._gh_client.get_pr_head_sha(state.pr_number))
            else:
                mr = runner.run(
                    provider.api_get(
                        f"/api/v4/projects/{provider._project_id}/merge_requests/{state.pr_number}"
                    )
                )
                live_sha = mr.get("sha") if isinstance(mr, dict) else None
            if not live_sha:
                raise PlanServiceError("could not verify the live PR head")
            if state.stage_status in {"advance_pending", "handoff_pending"}:
                held.enter_context(self._holding_row(session))  # no run from here (#1223)
                if discarded():
                    return self.get(session_id)
                if state.plan_hash and state.plan_hash != session.plan.compute_hash():
                    return needs_human("Pending stage plan changed; human review is required.")
                if state.current_stage == "approved":
                    if live_sha != state.approved_head_sha:
                        return needs_human("Approved PR head changed; human review is required.")
                    return self._finish_stage_handoff(session_id, session, state, provider, runner)
                old_stage = state.current_stage
                if live_sha == state.head_sha:
                    policy = load_stage_policy(state.repo, state.base_ref)

                    def record_pending_head(sha: str) -> None:
                        refuse_discarded()  # right before the push
                        state.pending_head_sha = sha
                        session.stage_state = asdict(state)
                        self._save(session)

                    def record_recovery_publication(at: str) -> None:
                        refuse_discarded()  # before the labels and comment
                        state.last_comment_since = at
                        state.pending_published_at = at
                        session.stage_state = asdict(state)
                        self._save(session, strict=False)  # the final save carries it

                    try:
                        state = runner.run(
                            advance_stage_on_pr(
                                state,
                                provider,
                                session,
                                verify_lanes=policy.verify_lanes,
                                before_push=record_pending_head,
                                after_push=record_recovery_publication,
                            ),
                            context=copy_context(),
                        )
                    except SessionFinalError:
                        return self.get(session_id)
                    except ValueError:
                        return needs_human("Stage artifact changed; human review is required.")
                elif state.pending_head_sha and live_sha == state.pending_head_sha:
                    state.head_sha = live_sha
                    state.pending_head_sha = None
                    state.last_comment_since = (
                        state.pending_published_at or datetime.now(UTC).isoformat()
                    )
                    state.pending_published_at = None
                    state.current_stage = {"intent": "spec", "spec": "plan", "plan": "approved"}[
                        old_stage
                    ]
                    state.stage_status = "handoff_pending" if old_stage == "plan" else "draft"
                else:
                    return needs_human("Stage PR head changed; human review is required.")
                if old_stage == "plan":
                    if not (
                        session.review
                        and session.review.human_approval
                        and session.review.human_approval.approved
                    ):
                        approval = next(
                            (a for a in reversed(state.approvals) if a.stage == "plan"), None
                        )
                        if approval is None:
                            return needs_human(
                                "Plan approval is missing; human review is required."
                            )
                        self.approve(
                            session_id,
                            approver=approval.username,
                            user_id=str(approval.provider_user_id),
                            auth_kind="provider_review",
                            provider=state.provider,
                            provider_user_id=approval.provider_user_id,
                            username=approval.username,
                            pr_number=approval.pr_number,
                            approved_head_sha=state.head_sha,
                            _save=False,
                            _session=session,
                        )
                    return self._finish_stage_handoff(session_id, session, state, provider, runner)
                session.stage_state = asdict(state)
                self._save_after_effect(
                    session, f"a push to {state.source_branch} (PR #{state.pr_number})"
                )
                return session
            if live_sha != state.head_sha:
                state.head_sha = live_sha
                state.last_comment_since = datetime.now(UTC).isoformat()
                state.approvals = [a for a in state.approvals if a.stage != state.current_stage]
                with self._holding_row(session):
                    if discarded():
                        return self.get(session_id)
                    session.stage_state = asdict(state)
                    self._save(session)
                return session
            since = (
                datetime.fromisoformat(state.last_comment_since)
                if state.last_comment_since
                else None
            )
            comments = runner.run(provider.fetch_pr_comments(state.pr_number, since=since))
            policy = load_stage_policy(state.repo, state.base_ref)
            for comment in comments:
                before = len(state.consumed_comment_ids)
                approval = runner.run(
                    verify_bound_approval(
                        state,
                        policy,
                        comment,
                        provider,
                        live_sha,
                        since or datetime.fromisoformat(session.created_at),
                    )
                )
                if approval is None:
                    if len(state.consumed_comment_ids) != before:
                        with self._holding_row(session):
                            if discarded():
                                return self.get(session_id)
                            session.stage_state = asdict(state)
                            self._save(session)
                            if hasattr(provider, "add_comment"):
                                source = policy.owners_for(
                                    state.current_stage, cast(str, state.artifact_slug)
                                )[1]
                                message = (
                                    f"Approval refused under {source}; "
                                    f"post a fresh /approve {state.current_stage}."
                                )
                                runner.run(
                                    provider.add_comment(
                                        str(state.pr_number),
                                        message,
                                    )
                                )
                        return session
                    continue
                if approval.stage == "spec":
                    from plan.recon.clone import clone_for_recon  # noqa: PLC0415

                    spec_file = f"spec/{state.artifact_slug}.md"
                    with clone_for_recon(
                        state.repo, state.source_branch, only=(spec_file,)
                    ) as clone:
                        if not clone.ok or clone.path is None or clone.commit != state.head_sha:
                            raise PlanServiceError("reviewed spec branch could not be verified")
                        spec_path = clone.path / "spec" / f"{state.artifact_slug}.md"
                        if spec_path.is_symlink() or spec_path.parent.is_symlink():
                            raise PlanServiceError("reviewed spec must be a regular file")
                        approved_spec = approve_stage_markdown(
                            spec_path.read_text(encoding="utf-8")
                        )
                    plan = ingest_text(
                        approved_spec,
                        source_channel="github_issue",
                        plan_id=session.plan.plan_id,
                        title=session.plan.title,
                    )
                    with self._holding_row(session):
                        if discarded():
                            return self.get(session_id)
                        session.plan = _carry_tier(plan, session.plan.autonomy_tier)
                        self._save(session)
                    try:
                        runner.run(self.process_async(session_id))
                    except SessionFinalError:  # discarded before the run could start
                        return self.get(session_id)
                    session = self.get(session_id)
                held.enter_context(self._holding_row(session))  # no run from here (#1223)
                if discarded():
                    return self.get(session_id)
                if approval.stage == "plan":
                    if not state.plan_hash or state.plan_hash != session.plan.compute_hash():
                        return needs_human("Reviewed plan changed; human review is required.")
                    try:
                        approved_session = self.approve(
                            session_id,
                            approver=approval.username,
                            user_id=str(approval.provider_user_id),
                            auth_kind="provider_review",
                            provider=state.provider,
                            provider_user_id=approval.provider_user_id,
                            username=approval.username,
                            pr_number=approval.pr_number,
                            approved_head_sha=state.head_sha,
                            _save=False,
                            _session=session.model_copy(deep=True),
                        )
                    except RuntimeError:
                        return needs_human("Plan readiness gate failed; human review is required.")
                    state.stage_status = "handoff_pending"
                    session.stage_state = asdict(state)
                    self._save(session)
                else:
                    state.stage_status = "advance_pending"
                    session.stage_state = asdict(state)
                    self._save(session)

                def record_stage_head(
                    sha: str,
                    *,
                    state: StageJobState = state,
                    session: PlanSession = session,
                ) -> None:
                    refuse_discarded()  # right before the push
                    state.pending_head_sha = sha
                    session.stage_state = asdict(state)
                    self._save(session)

                def record_stage_publication(
                    at: str,
                    *,
                    state: StageJobState = state,
                    session: PlanSession = session,
                ) -> None:
                    refuse_discarded()  # before the labels and comment
                    state.last_comment_since = at
                    state.pending_published_at = at
                    session.stage_state = asdict(state)
                    self._save(session, strict=False)  # the final save carries it

                try:
                    state = runner.run(
                        advance_stage_on_pr(
                            state,
                            provider,
                            session,
                            verify_lanes=policy.verify_lanes,
                            before_push=record_stage_head,
                            after_push=record_stage_publication,
                        ),
                        context=copy_context(),
                    )
                except Exception as exc:  # git/PR failures need a durable handoff
                    logger.warning(
                        "stage PR advance failed for %s (%s)", session_id, type(exc).__name__
                    )
                    if isinstance(exc, (StaleSessionError, SessionStoreError)):
                        raise
                    if discarded():
                        return self.get(session_id)
                    if not isinstance(exc, ValueError):
                        return self.get(session_id)
                    state.current_stage = "needs_human"
                    state.stage_status = "failed"
                    session.status = "needs_human"
                    session.stage_state = asdict(state)
                    self._save(session)
                    runner.run(sync_stage_label(provider, state.issue_number, "needs_human"))
                    if hasattr(provider, "add_comment"):
                        runner.run(
                            provider.add_comment(
                                str(state.issue_number),
                                "Stage PR update failed; human review is required.",
                            )
                        )
                    return session
                if approval.stage == "plan":
                    session.review = approved_session.review
                    session.status = approved_session.status
                    return self._finish_stage_handoff(session_id, session, state, provider, runner)
                session.stage_state = asdict(state)
                self._save_after_effect(
                    session, f"a push to {state.source_branch} (PR #{state.pr_number})"
                )
                return session
            return session

    def _finish_stage_handoff(  # noqa: PLR0912, PLR0915 - one ordered write and publish path
        self,
        session_id: str,
        session: PlanSession,
        state: StageJobState,
        provider: Any,
        runner: asyncio.Runner,
    ) -> PlanSession:
        """Finish a pending plan handoff with one final CAS write."""
        from plan.emit.http_transport import _UrllibHttp  # noqa: PLC0415
        from plan.stage_machine import sync_stage_label  # noqa: PLC0415

        state.current_stage = "approved"
        state.stage_status = "handoff_pending"
        state.approved_head_sha = state.head_sha
        session.stage_state = asdict(state)
        if session.review and session.review.human_approval:
            session.review.human_approval.approved_head_sha = state.head_sha
        try:
            result = self._emit_contract(
                session_id,
                repo=state.repo,
                project_id=state.project_id,
                dry_run=False,
                http=_UrllibHttp(),
                require_user_approval=True,
                stage_provider=provider,
                session_override=session,
                save_result=False,
                stage_handoff=True,
            )
        except (StaleSessionError, EmitInProgressError, SessionStoreError):
            raise  # nothing was sent: the stored stage stays as it was (#1234)
        except SessionFinalError:
            return self.get(session_id)  # discarded: nothing sent, nothing stored
        except Exception as exc:  # noqa: BLE001 - leave an approved handoff retryable
            logger.warning("stage handoff pending for %s (%s)", session_id, type(exc).__name__)
            self._save(session)
            return session
        contract_result = result.contract_result or {}
        if contract_result.get("outcome") == "unknown":
            state.current_stage = "needs_human"
            state.stage_status = "failed"
            result.status = "needs_human"
            result.stage_state = asdict(state)
            lost: SessionStoreError | None = None
            try:
                self._save_after_effect(result, "an AIFactory task (outcome unknown)")
            except SessionStoreError as exc:
                lost = exc  # still label and comment, then say so
            with self._leased_writes(session_id, provider) as leased:
                runner.run(sync_stage_label(leased, state.issue_number, "needs_human"))
                if hasattr(leased, "add_comment"):
                    runner.run(
                        leased.add_comment(
                            str(state.issue_number),
                            "Task creation outcome unknown; check AIFactory before retrying.",
                        )
                    )
            if lost:
                raise lost
            return result
        state.current_stage = "building" if contract_result.get("ok") else "approved"
        if state.current_stage == "building":
            state.stage_status = "approved"
        result.stage_state = asdict(state)
        lost = None
        if state.current_stage == "building":
            try:
                self._save_after_effect(result, f"AIFactory task {result.aifactory_task_id}")
            except SessionStoreError as exc:
                lost = exc  # still label and comment, then say so
        else:
            self._save(result)
        if state.current_stage == "building":
            with self._leased_writes(session_id, provider) as leased:
                runner.run(sync_stage_label(leased, state.issue_number, "building"))
                if hasattr(leased, "add_comment"):
                    runner.run(
                        leased.add_comment(
                            str(state.issue_number),
                            f"Signed contract handed off as task {result.aifactory_task_id}.",
                        )
                    )
        if lost:
            raise lost
        return result

    def _emit(  # noqa: PLR0912, PLR0915 - one guarded emit path
        self,
        session_id: str,
        *,
        repo: str,
        dry_run: bool = True,
        gh=None,
        docs_connections: list[dict] | None = None,
        docs_selected: list[str] | None = None,
    ) -> PlanSession:
        from plan.emit.github_emitter import EmitResult, emit_to_github
        from plan.emit.labels import pfactory_meta_block, taxonomy_labels

        session = self.get(session_id)
        if session.issue_stage_requested or session.stage_state:
            raise PlanServiceError("staged plans emit only through the stage handoff")
        if session.epic is None:
            raise PlanServiceError("process the plan before emitting")
        # #450: `emit_to_github` refuses unless `review.ready_to_emit(plan)`, which
        # reads the readiness report — so it needs the same refresh as approve.
        if not dry_run:
            self._refresh_readiness(session)
        # A live emit needs a real `gh` runner (#52). Construct the default CLI
        # runner when none is injected; tests/callers may pass a fake. Dry-run
        # needs no runner — nothing is created.
        if gh is None and not dry_run:
            from plan.emit.gh_runner import GH_CALL_TIMEOUT_SECONDS, GhCliRunner

            # Renewed before every call, and no call outlasts the lease (#1234).
            gh = GhCliRunner(
                repo,
                before_call=partial(self._confirm_emit_lease, session_id),
                timeout=min(GH_CALL_TIMEOUT_SECONDS, _emit_lease_ttl() / 2),
            )
        # Apply the taxonomy (#H): pfactory + type/plan-type/priority/sev labels and
        # the machine-readable pfactory:meta block AIFactory/TFactory parse.
        labels = taxonomy_labels(session.plan, session.epic, session.review)
        meta = pfactory_meta_block(session.plan, session.epic, session.review)
        # Idempotent re-emit (#119): if a prior attempt already created the epic
        # (and possibly some children) for this session, reuse them instead of
        # creating duplicates. The numbers survive a partial failure because we
        # persist them below regardless of `result.errors`.
        prior = session.emit_result or {}
        existing_epic = session.emitted_issue_number or prior.get("epic_number")
        existing_children = prior.get("child_numbers") or {}
        # An epic with no record beside it: a dry run before #1273 overwrote it.
        record_lost = existing_epic is not None and prior.get("epic_number") is None
        lost = ""
        if record_lost and session.epic.children:
            lost = (
                f"epic #{existing_epic} exists, but this session's record of its child "
                "issues was lost, so a live emit could create them again. Search "
                f"{session.emit_repo or repo} for 'Part of #{existing_epic}' and create "
                "by hand only a child issue that is missing; this session cannot emit "
                "its issues again."
            )
            if not dry_run:
                raise PlanServiceError(lost)

        plan_hash = _plan_hash(session.epic)
        stale = "" if existing_epic is None else _stale_reuse(session, plan_hash, repo)
        if stale and not dry_run:
            raise PlanServiceError(stale)

        def _save_progress(epic_number: int, child_numbers: dict[str, int]) -> None:
            # Persist each number as its issue appears, so a kill mid-emit leaves
            # the #119 resume path something to resume from (#725).
            session.emitted_issue_number = epic_number
            session.emit_repo = repo
            made = EmitResult(dry_run=False, epic_number=epic_number, child_numbers=child_numbers)
            session.emit_result = {**made.model_dump(), "plan_hash": plan_hash}
            self._save(session, strict=False)  # the next write carries every number

        result = emit_to_github(
            session.epic,
            repo=repo,
            review=session.review,
            plan=session.plan,
            dry_run=dry_run,
            extra_labels=labels,
            meta_block=meta,
            gh=gh,
            existing_epic_number=existing_epic if not dry_run else None,
            existing_child_numbers=existing_children if not dry_run else None,
            on_progress=None if dry_run else _save_progress,
        )
        # A dry run: say so in the preview, before a live emit is tried.
        result.errors.extend(e for e in (lost, stale) if e)
        record = {**result.model_dump(), "plan_hash": plan_hash}
        if result.epic_number is None:
            # A dry run or a refusal created nothing: keep what a live emit made
            # (#1273). Taken from `prior` only, so a lost record stays visible.
            record["epic_number"] = prior.get("epic_number")
            record["child_numbers"] = existing_children
            record["plan_hash"] = prior.get("plan_hash")
        session.emit_result = record
        # Persist the epic number as soon as it exists — even on a PARTIAL emit
        # (some children failed). This is what makes a retry idempotent: the next
        # emit reuses this epic rather than spawning a duplicate (#119).
        if not dry_run and result.epic_number is not None:
            session.emitted_issue_number = result.epic_number
            session.emit_repo = repo
        if not dry_run and not result.errors:
            session.status = "emitted"
            # Persist the shared correlation key, then emit the terminal
            # completion event (#47).
            session.correlation_key = correlation_key_for(session)
            notify_completion(session)
            # Documentation emit (P1) — gated + best-effort. Default OFF, never
            # raises, so it cannot affect the GitHub emit / completion above.
            try:
                from plan.emit.docs import emit_docs, is_enabled

                if is_enabled():
                    session.docs_result = emit_docs(
                        session,
                        repo=repo,
                        connections=docs_connections,
                        selected=docs_selected,
                    )
            except Exception:
                logger.warning("plan docs emit failed", exc_info=True)
            # RFC-0016 #190: upload the plan's documents (plan/spec markdown +
            # audit pack) to the object store and stamp the artifacts[] URIs onto
            # the durable row (via _save -> _mirror -> upsert). Fail-open: never
            # blocks or changes the emit.
            try:
                from plan.emit.plan_artifacts import (  # noqa: PLC0415 - lazy by design
                    emit_plan_artifacts,
                )

                session.artifact_refs = emit_plan_artifacts(
                    session,
                    job_id=session.session_id,
                    correlation_key=session.correlation_key or session.emitted_issue_number,
                )
            except Exception:  # noqa: BLE001 — artifact emit must never break a plan emit
                logger.warning("plan artifact emit failed", exc_info=True)
        if dry_run or session.emitted_issue_number is None:
            self._save(session)
        else:
            numbers = (session.emit_result or {}).get("child_numbers") or {}
            children = "".join(f", #{n}" for n in numbers.values())
            self._save_after_effect(
                session, f"epic #{session.emitted_issue_number}{children} in {repo}"
            )
        return session

    def _emit_contract(  # noqa: PLR0912, PLR0915 - explicit security and handoff gates
        self,
        session_id: str,
        *,
        repo: str | None = None,
        project_id: str | None = None,
        dry_run: bool = True,
        http=None,
        base_url: str | None = None,
        key: str | None = None,
        require_user_approval: bool = False,
        stage_provider: Any = None,
        session_override: PlanSession | None = None,
        save_result: bool = True,
        stage_handoff: bool = False,
    ) -> PlanSession:
        """Emit the RFC-0002 signed Task Contract v2 for a session (#65).

        Assembles the full contract (plan + execution + tfactory + verification),
        validates + signs it, and (unless ``dry_run``) POSTs it to AIFactory's
        skip-planning ``/api/tasks/from-plan`` endpoint. Dry-run by default; the
        result is stored on ``session.contract_result``.
        """
        from plan.emit.contract_emit import emit_contract as _emit_contract

        session = session_override or self.get(session_id)
        artifact_session = session.source_artifacts is not None
        previous_result = session.contract_result or {}
        if artifact_session and previous_result.get("ok") and not previous_result.get("dry_run"):
            return session
        # A dry run never replaces a recorded live attempt (ok, rejected or unknown).
        if artifact_session and dry_run and previous_result and not previous_result.get("dry_run"):
            return session
        if artifact_session:
            from plan.repo_ref import qualify_repo  # noqa: PLC0415

            repo = qualify_repo(session.provider, session.repo)
            project_id = session.project_id
            require_user_approval = True
            if not project_id:
                raise ArtifactProjectError("artifact session needs a registered project")
        if (session.issue_stage_requested or session.stage_state) and not stage_handoff:
            raise PlanServiceError("staged plans emit only after PR approval in the stage machine")
        if session.epic is None:
            raise PlanServiceError("process the plan before emitting a contract")
        if session.stage_state and not dry_run:
            require_user_approval = True
        if require_user_approval and not dry_run:
            review = session.review
            approval = review.human_approval if review else None
            if (
                review is None
                or not approval
                or not approval.approved
                or (
                    (session.stage_state or approval.auth_kind != "user")
                    and not (
                        approval.auth_kind == "provider_review"
                        and approval.provider
                        and approval.provider == session.provider
                        and approval.provider_user_id
                        and approval.username
                        and approval.pr_number
                        and approval.approved_head_sha
                        and session.stage_state
                        and session.stage_state.get("pr_number") == approval.pr_number
                        and session.stage_state.get("approved_head_sha")
                        == approval.approved_head_sha
                    )
                )
                or not approval_is_valid(review, session.plan)
            ):
                raise UserApprovalRequiredError("authenticated user approval required")
        if artifact_session and not dry_run:
            from plan.emit.signing import key_from_env  # noqa: PLC0415

            try:
                signing_key = key or key_from_env("pfactory")[0]
            except ValueError as exc:
                raise PlanServiceError("artifact signing key configuration is invalid") from exc
            if not signing_key:
                raise PlanServiceError("artifact live emit requires a signing key")
        if session.stage_state and not dry_run:
            from runners.github.providers.factory import get_provider  # noqa: PLC0415

            state = session.stage_state
            provider_client: Any = stage_provider or get_provider(state["provider"], state["repo"])
            with asyncio.Runner() as runner:
                pr = runner.run(provider_client.fetch_pr(state["pr_number"]))
                if pr.state != "open" or pr.target_branch != state["base_ref"]:
                    raise UserApprovalRequiredError(
                        "stage PR is no longer open on the policy branch"
                    )
                if state["provider"] == "github":
                    live_head = runner.run(
                        provider_client._gh_client.get_pr_head_sha(state["pr_number"])
                    )
                else:
                    mr = runner.run(
                        provider_client.api_get(
                            f"/api/v4/projects/{provider_client._project_id}/merge_requests/{state['pr_number']}"
                        )
                    )
                    live_head = mr.get("sha") if isinstance(mr, dict) else None
            if live_head != state.get("approved_head_sha"):
                raise UserApprovalRequiredError("stage PR head changed after approval")
        signed_session = session.model_copy(deep=True)
        # RFC-0011 (#182): a `hard` tier means blocking — a live contract emit is
        # HELD until a human approves. (low/medium and dry-runs are unaffected.)
        # The GitHub epic emit is already gated by review.ready_to_emit; the
        # contract fast-path needs the same human gate so opus/migration work
        # cannot skip sign-off. "emitted" is accepted too: a hard session only
        # reaches it after emit_to_github enforced ready_to_emit (human approval
        # recorded), so approve -> emit issues -> emit-contract must not 400 (#317).
        if (
            not dry_run
            and signed_session.plan.autonomy_tier == "hard"
            and signed_session.status not in ("approved", "emitted")
        ):
            raise PlanServiceError(
                "tier=hard requires human approval before emitting the contract: "
                f"approve session '{session_id}' first (status={signed_session.status!r})"
            )
        # #326: the same hard readiness failures that block `approve` must block a
        # live emit, or skipping approve walks straight around the gate.
        if (
            not dry_run
            and signed_session.review is not None
            and signed_session.review.readiness is not None
        ):
            # #450: same refresh as approve — a live emit must be blocked by what
            # the checks say now, not by what a pre-fix build once said.
            refresh_readiness(
                signed_session.review, signed_session.plan, cast(EpicPlan, signed_session.epic)
            )
            unwaived = signed_session.review.readiness.unwaived_hard_failures(signed_session.plan)
            if unwaived:
                failing = ", ".join(r.check_id for r in unwaived)
                raise PlanServiceError(
                    f"cannot emit: unwaived hard readiness failures ({failing}). "
                    "Fix the plan or record a waiver first."
                )
        base = base_url or os.environ.get("PFACTORY_AIFACTORY_API_URL", "http://localhost:3101")
        pid = repo or project_id or signed_session.plan.plan_id
        corr = signed_session.correlation_key or correlation_key_for(signed_session)
        # RFC-0007 (#84): discover the access block from the snapshotted
        # .pfactory.yml for this spec. Best-effort — when no snapshot exists the
        # block is simply omitted (the task declares no external resource).
        access_config, access_spec_text = _load_access_inputs(pid, signed_session.plan.plan_id)
        digest: str | None = None

        def on_signed(contract: dict[str, Any]) -> dict[str, Any] | None:
            nonlocal digest
            self._confirm_emit_lease(session_id)
            # Last look before the POST: a discard may have landed (#1274).
            _refuse_final(self.get(session_id), "contract emits", _DISCARDED)
            digest = hashlib.sha256(
                _canonical(
                    {"contract": contract, "base_url": base.rstrip("/"), "project_id": pid}
                ).encode()
            ).hexdigest()
            record = session.contract_emit_records.get(digest)
            if record is None and (session.contract_emit_record or {}).get("digest") == digest:
                record = session.contract_emit_record
            result = record.get("result") if isinstance(record, dict) else None
            if isinstance(result, dict) and result.get("ok"):
                return {**result, "duplicate": True}
            if artifact_session:
                session.contract_emit_record = {
                    "digest": digest,
                    "outcome": "sent",
                    "at": datetime.now(UTC).isoformat(),
                }
                self._save(session)
            return None

        sender = (
            None
            if http is None
            else _LeasedHttp(http, partial(self._confirm_emit_lease, session_id))
        )
        try:
            result = _emit_contract(
                signed_session.plan,
                cast(EpicPlan, signed_session.epic),
                signed_session.review,
                http=sender,
                dry_run=dry_run,
                on_signed=on_signed if not dry_run else None,
                base_url=base,
                project_id=pid,
                key=key,
                repo=repo,
                correlation_key=corr,
                config=access_config,
                spec_text=access_spec_text,
                approvals=signed_session.access_approvals or None,
                tenant_id=signed_session.tenant_id,
                source_artifacts=signed_session.source_artifacts,
                submission_id=signed_session.submission_id,
                allow_fallback=not artifact_session,
                require_signed=artifact_session,
                max_retries=0 if artifact_session else 2,
                handoff=(
                    {
                        key: signed_session.stage_state[key]
                        for key in (
                            "project_id",
                            "provider",
                            "repo",
                            "base_ref",
                            "source_branch",
                            "approved_head_sha",
                            "pr_number",
                        )
                    }
                    if signed_session.stage_state
                    and signed_session.stage_state.get("approved_head_sha")
                    else None
                ),
                approval_timestamp=(
                    signed_session.review.human_approval.approved_at
                    if signed_session.review and signed_session.review.human_approval.approved_at
                    else signed_session.created_at
                ),
            )
        except PostRefused as exc:  # nothing left this process
            raise EmitInProgressError(str(exc.__cause__)) from exc
        if result.get("duplicate"):
            response = result.get("response")
            task_id = (
                (response.get("taskId") or response.get("task_id"))
                if isinstance(response, dict)
                else None
            )
            return session.model_copy(
                update={
                    "contract_result": result,
                    "aifactory_task_id": str(task_id) if task_id else None,
                }
            )
        if artifact_session and result.get("mismatches"):
            result["outcome"] = "unknown"
            result["errors"] = ["Task creation outcome unknown; check AIFactory before retrying"]
        # Signing may have triggered another session write; record the result on
        # the latest live copy, leaving the signed snapshot untouched.
        session = session_override or self.get(session_id)
        if (
            not dry_run
            and session.review is not None
            and session.review.readiness is not None
            and session.epic is not None
        ):
            refresh_readiness(session.review, session.plan, session.epic)
        session.contract_result = result
        if artifact_session and not dry_run:
            session.contract_emit_record = {
                "digest": digest,
                "outcome": "ok" if result.get("ok") else result.get("outcome", "rejected"),
                "result": result,
                "at": datetime.now(UTC).isoformat(),
            }
        if result.get("ok") and not dry_run:
            record = {
                "digest": digest,
                "outcome": "ok",
                "result": result,
                "at": datetime.now(UTC).isoformat(),
            }
            session.contract_emit_record = record
            session.contract_emit_records[cast(str, digest)] = record
            resp = result.get("response") if isinstance(result.get("response"), dict) else {}
            task_id = (resp or {}).get("taskId") or (resp or {}).get("task_id")
            if task_id:
                session.aifactory_task_id = str(task_id)
            session.status = "emitted"
            session.correlation_key = corr
            notify_completion(session)
        if save_result:
            if not dry_run and (result.get("ok") or result.get("outcome") == "unknown"):
                task = session.aifactory_task_id if result.get("ok") else "(outcome unknown)"
                self._save_after_effect(session, f"AIFactory task {task}")
            else:
                self._save(session)
        return session

    @_one_action_at_a_time
    def approve_access(
        self,
        session_id: str,
        resource: str,
        *,
        approved_by: str,
        scope: str,
        approved_at: str | None = None,
        ref_exists=None,
    ) -> dict:
        """Record a human-verified access approval for one resource (RFC-0007 #86).

        The resource must appear in the last emitted contract's ``access`` block
        (run ``emit_contract`` dry-run first to discover requirements). Runs the
        curation gate: a non-D requirement whose credential is present (probed,
        never resolved into the open) is curated, the approval is stored for the
        next emit to apply, and an RFC-0001a audit record is appended. Returns
        ``{ok, resource, state?, audit?, reason?}``. Never stores/logs a secret.
        """
        from pfactory_secrets.probe import probe_ref_exists
        from plan.access_discovery import curate_requirement

        session = self.get(session_id)
        self._refuse_before_bootstrap(session)
        with self._holding_row(session):
            _refuse_final(session, "access approvals", _DISCARDED)
            block = ((session.contract_result or {}).get("contract") or {}).get("access") or {}
            req = next(
                (r for r in (block.get("requirements") or []) if r.get("resource") == resource),
                None,
            )
            if req is None:
                raise PlanServiceError(
                    f"resource '{resource}' not in the contract access block; emit a "
                    "dry-run contract first to discover access requirements"
                )
            approval = {
                "approved_by": approved_by,
                "scope": scope,
                "approved_at": approved_at or datetime.now(UTC).isoformat(),
            }
            probe = ref_exists or probe_ref_exists

            def liveness(r) -> bool:  # credential must be present to curate at approval
                return probe(r.get("credential_ref")) is True

            _curated, audit = curate_requirement(req, approval=approval, liveness_check=liveness)
            if audit is None:
                return {
                    "ok": False,
                    "resource": resource,
                    "reason": "cannot curate now: class D (un-automatable), or the "
                    "credential is not present/verifiable at approval time",
                }
            session.access_approvals[resource] = approval
            session.access_audit.append(audit)
            self._save(session)
            return {"ok": True, "resource": resource, "state": "curated", "audit": audit}

    def classify_preview(self, session_id: str) -> dict:
        """Lightweight classification preview (no full pipeline run)."""
        session = self.get(session_id)
        return classify_plan(session.plan).__dict__


# Module-level singleton the route layer + MCP tool share.
#
# Lazily constructed on first access via module ``__getattr__`` (PEP 562, #194):
# importing this module no longer eagerly builds a ``PlanService`` (which, when
# ``PFACTORY_PLAN_PERSIST`` is set, reads the whole on-disk store). The instance
# is created the first time ``plan.service.SERVICE`` is read — e.g. by
# ``from plan.service import SERVICE`` — and cached as a real module attribute so
# subsequent reads (and ``monkeypatch.setattr``) behave exactly as before.


def __getattr__(name: str) -> object:
    """Lazily instantiate the shared :data:`SERVICE` singleton (PEP 562)."""
    if name == "SERVICE":
        service = PlanService()
        # Cache as a real module attribute so future lookups skip __getattr__.
        globals()["SERVICE"] = service
        return service
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
