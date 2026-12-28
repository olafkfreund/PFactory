"""Only the granted run may move a ``running`` job row (#1223).

Real :class:`JobStateStore`: SQLite, or the throwaway PostgreSQL database named by
``ROW_WRITES_TEST_DB_URL`` (its ``job_states`` table is dropped; not for CI's shared one).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.error import URLError

import pytest

from plan import stage_machine as sm
from plan.decompose.models import ChildIssue
from plan.emit import contract_emit
from plan.service import EmitInProgressError, PlanService, PlanServiceError, StaleSessionError
from plan.stage_policy import StageJobState
from tests.test_emit_resumable import _approved, _Gh

pytest.importorskip("sqlalchemy")
_WEB = Path(__file__).resolve().parents[1] / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.append(str(_WEB))

from sqlalchemy import create_engine, text, update  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from server.jobstore import JobStateStore, PlanSessionStore  # noqa: E402
from server.jobstore.models import JobState  # noqa: E402
from server.jobstore.plan_session_models import PlanSessionCounter, PlanSessionRow  # noqa: E402

_PLAN = """# Refund API
Add a REST API endpoint to the payments microservice with auth and a Kubernetes
Helm deploy.
## Acceptance Criteria
- User can request a refund through the API
- Refunds are written to the audit log
- The endpoint requires a valid JWT
"""


_TABLES = (JobState.__table__, PlanSessionRow.__table__, PlanSessionCounter.__table__)


@pytest.fixture
def url(tmp_path):
    url = os.environ.get("ROW_WRITES_TEST_DB_URL") or f"sqlite+aiosqlite:///{tmp_path / 'jobs.db'}"

    async def _schema(*, create: bool) -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            for table in _TABLES:
                await conn.run_sync(table.drop, checkfirst=True)
                if create:
                    await conn.run_sync(table.create)
        await engine.dispose()

    asyncio.run(_schema(create=True))
    yield url
    asyncio.run(_schema(create=False))


@pytest.fixture
def store(url):
    job_store = JobStateStore(database_url=url, max_concurrent=4)
    yield job_store
    job_store.close()


@pytest.fixture(params=["memory", "shared_sessions"])
def svc(request, store, url, monkeypatch):
    """Without and with the shared session store every replica has in production."""
    monkeypatch.delenv("DATABASE_URL", raising=False)  # CI sets it; choose here
    if request.param == "memory":
        yield PlanService(persist=False, job_store=store)
        return
    sessions = PlanSessionStore(database_url=url)
    yield PlanService(persist=False, job_store=store, session_store=sessions)
    sessions.close()


def _processed(svc: PlanService) -> str:
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    svc.process(sid, external_runner=lambda _p, _e: [])
    return sid


def _approve(svc: PlanService, sid: str) -> None:
    svc.approve(sid, approver="olaf", user_id="u1", auth_kind="user")


def _reject(svc: PlanService, sid: str) -> None:
    svc.reject(sid, approver="olaf", feedback="no")


def _discard(svc: PlanService, sid: str) -> None:
    svc.discard(sid, actor="olaf", reason="duplicate")


def _boom(*_a, **_kw):
    raise RuntimeError("store down")


def _stage_state(**over) -> dict:
    fields = {
        "tenant_id": "default",
        "provider": "github",
        "repo": "o/r",
        "issue_number": 1,
        "project_id": None,
        "base_ref": "main",
        "base_sha": "a" * 40,
        "source_branch": "factory/1-x",
        "artifact_slug": "x",
        "stage_status": "draft",
        "pr_number": 2,
    }
    return asdict(StageJobState(**(fields | over)))


def _setup(svc: PlanService, sid: str, **changes) -> None:
    """Change the stored session, without touching the job row."""
    session = svc.get(sid)
    for name, value in changes.items():
        setattr(session, name, value)
    svc._upsert_session(session)


def _stage_pr_closed(svc: PlanService, sid: str) -> None:
    """The stage poller's write: a closed stage PR discards the session."""
    if not svc.get(sid).stage_state:  # staged beforehand when a run is parked
        _setup(svc, sid, stage_state=_stage_state())
    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="closed")
    svc.poll_issue_stage(sid, provider=provider)


ACTIONS = {"approve": _approve, "reject": _reject, "discard": _discard}
# action -> (session status, row lifecycle) once it has been applied
AFTER = {
    "approve": ("approved", "review"),
    "reject": ("rejected", "failed"),
    "discard": ("discarded", "failed"),
}


async def _during_run(svc: PlanService, sid: str, act) -> tuple[int, object]:
    """Run the pipeline, ``act`` while it is parked, then ask for a second run.

    Returns (pipelines started, what ``act`` raised).
    """
    entered, finish = threading.Event(), threading.Event()
    calls: list[int] = []
    raised: object = None

    def runner(_plan, _epic):
        calls.append(1)
        if len(calls) == 1:
            entered.set()
            assert finish.wait(timeout=20)
        return []

    run = asyncio.create_task(svc.process_async(sid, external_runner=runner))
    try:
        assert await asyncio.to_thread(entered.wait, 20)
        try:
            await asyncio.to_thread(act, svc, sid)
        except Exception as exc:  # noqa: BLE001 - asserted by the caller
            raised = exc
        try:
            await asyncio.wait_for(svc.process_async(sid, external_runner=runner), 10)
        except EmitInProgressError:
            pass
    finally:
        finish.set()
    await run
    return len(calls), raised


@pytest.mark.parametrize("name", ACTIONS)
async def test_action_during_a_run_is_refused_and_changes_nothing(svc, store, name):
    sid = _processed(svc)

    grants, raised = await _during_run(svc, sid, ACTIONS[name])

    assert grants == 1
    assert isinstance(raised, EmitInProgressError), raised
    session = svc.get(sid)
    assert session.status == "processed"
    assert session.discard is None
    assert not session.review.human_approval.approved
    assert store.get(sid)["service_status"] == "processed"


async def test_stage_write_during_a_run_leaves_the_row(svc):
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state())

    grants, raised = await _during_run(svc, sid, _stage_pr_closed)

    assert grants == 1
    assert isinstance(raised, EmitInProgressError), raised
    assert svc.get(sid).status == "processed"


async def test_superseded_run_cannot_move_the_newer_grant(svc, store):
    """Its lease lapsed and another grant took the row: the late write is refused."""
    sid = _processed(svc)
    stamps: list[str] = []

    def take_over(_svc, job_id):
        store.heartbeat(job_id, ttl_seconds=-1)
        store.reclaim_expired()
        stamps.append(store.try_start(job_id)["admission"]["started_at"])

    entered, finish = threading.Event(), threading.Event()

    def runner(_plan, _epic):
        entered.set()
        assert finish.wait(timeout=20)
        return []

    run = asyncio.create_task(svc.process_async(sid, external_runner=runner))
    try:
        assert await asyncio.to_thread(entered.wait, 20)
        take_over(svc, sid)
    finally:
        finish.set()
    if svc._session_store is None:
        await run
    else:
        with pytest.raises(StaleSessionError):
            await run

    row = store.get(sid)
    assert row["lifecycle_state"] == "running"
    assert row["admission"]["started_at"] == stamps[0]


@pytest.mark.parametrize("name", ACTIONS)
def test_crashed_run_can_still_be_cleaned_up(svc, store, name):
    sid = _processed(svc)
    store.try_start(sid)
    store.heartbeat(sid, ttl_seconds=-1)  # the owner died and its lease lapsed

    ACTIONS[name](svc, sid)

    status, lifecycle = AFTER[name]
    assert svc.get(sid).status == status
    assert store.get(sid)["lifecycle_state"] == lifecycle


def test_stage_write_ends_a_crashed_row(svc, store):
    sid = _processed(svc)
    store.try_start(sid)
    store.heartbeat(sid, ttl_seconds=-1)

    _stage_pr_closed(svc, sid)

    assert store.get(sid)["service_status"] == "discarded"


@pytest.mark.parametrize("name", ACTIONS)
def test_finished_plan_can_still_be_acted_on(svc, store, name):
    sid = _processed(svc)

    ACTIONS[name](svc, sid)

    status, lifecycle = AFTER[name]
    row = store.get(sid)
    assert svc.get(sid).status == status
    assert (row["service_status"], row["lifecycle_state"]) == (status, lifecycle)
    assert bool(row["ended_at"]) == (lifecycle == "failed")
    if name == "reject":
        assert row["error"] == "plan rejected at review"
    if lifecycle == "failed":
        assert row["error"]


@pytest.mark.parametrize("name", ACTIONS)
def test_no_run_is_granted_while_an_action_is_being_applied(svc, store, monkeypatch, name):
    """A grant cannot land between the action's gate and its save."""
    sid = _processed(svc)
    save, seen = svc._save, []

    def save_after_a_grant_attempt(session, **kw):
        seen.append(store.try_start(sid)["granted"])
        save(session, **kw)

    monkeypatch.setattr(svc, "_save", save_after_a_grant_attempt)

    ACTIONS[name](svc, sid)

    assert seen and not any(seen)
    assert (store.get(sid)["service_status"], store.get(sid)["lifecycle_state"]) == AFTER[name]


def test_stage_plan_approval_during_a_run_changes_nothing(svc, store, monkeypatch):
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state(current_stage="plan", stage_status="handoff_pending"))
    store.try_start(sid)  # a run holds the row
    handoff = []
    monkeypatch.setattr(svc, "_finish_stage_handoff", lambda *a: handoff.append(1))
    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="open")
    provider._gh_client.get_pr_head_sha.return_value = "b" * 40

    with pytest.raises(EmitInProgressError):
        svc.poll_issue_stage(sid, provider=provider)

    assert not handoff
    assert not svc.get(sid).review.human_approval.approved
    assert store.get(sid)["lifecycle_state"] == "running"


@pytest.mark.parametrize("name", ACTIONS)
def test_action_is_refused_when_the_store_cannot_answer(svc, store, monkeypatch, name):
    sid = _processed(svc)
    monkeypatch.setattr(store, "mirror_unless_running", _boom)
    events = []
    monkeypatch.setattr("plan.service.notify_completion", events.append)

    with pytest.raises(EmitInProgressError):
        ACTIONS[name](svc, sid)

    assert svc.get(sid).status == "processed"
    assert not events


@pytest.mark.parametrize("name", ACTIONS)
def test_action_is_refused_when_the_job_store_never_attached(svc, monkeypatch, name):
    """A shared session store but no job store: another replica may hold a run."""
    sid = _processed(svc)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://unready/db")
    monkeypatch.setattr(svc, "_job_store", None)
    monkeypatch.setattr(svc, "_session_store", SimpleNamespace(get=_boom))

    with pytest.raises(EmitInProgressError):
        ACTIONS[name](svc, sid)


def test_a_save_without_a_grant_never_creates_a_running_row(svc, store):
    sid = _processed(svc)

    assert not store.mirror_unless_running(sid, service_status="reviewing")
    assert not store.mirror_unless_running("plan-none", service_status="reviewing")
    assert store.get("plan-none") is None
    assert store.try_start(sid)["granted"]


def test_a_reclaimed_grant_cannot_return_the_row_to_running(svc, store):
    sid = _processed(svc)
    stamp = store.try_start(sid)["admission"]["started_at"]
    store.heartbeat(sid, ttl_seconds=-1)

    assert not store.mirror_unless_running(sid, service_status="reviewing", holder=stamp)
    assert store.get(sid)["lifecycle_state"] == "failed"


def test_a_superseded_grant_cannot_renew_the_newer_one(svc, store):
    sid = _processed(svc)
    old = store.try_start(sid)["admission"]["started_at"]
    store.heartbeat(sid, ttl_seconds=-1)
    store.reclaim_expired()
    new = store.try_start(sid)["admission"]["started_at"]

    assert not store.heartbeat(sid, holder=old)
    assert store.heartbeat(sid, holder=new)


def test_a_held_row_keeps_its_lease_while_the_action_runs(svc, store, monkeypatch):
    """A slow handoff must not let the lease lapse and a run be granted."""
    sid = _processed(svc)
    monkeypatch.setattr("server.jobstore.lease_heartbeat_interval", lambda: 0.05)
    renewed = threading.Event()
    heartbeat = store.heartbeat

    def spy(job_id, **kw):
        ok = heartbeat(job_id, **kw)
        if ok:
            renewed.set()
        return ok

    monkeypatch.setattr(store, "heartbeat", spy)

    with svc._holding_row(svc.get(sid)):
        assert renewed.wait(timeout=10)


def test_a_refused_stage_poll_does_not_consume_the_approval(svc, store, monkeypatch):
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state(current_stage="plan", head_sha="b" * 40))
    store.try_start(sid)  # a run holds the row

    async def verify(state, *_args):
        state.consumed_comment_ids.append(7)
        return SimpleNamespace(stage="plan")

    monkeypatch.setattr("plan.stage_policy.verify_bound_approval", verify)
    monkeypatch.setattr("plan.stage_machine.load_stage_policy", lambda *_a: None)
    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="open")
    provider._gh_client.get_pr_head_sha.return_value = "b" * 40
    provider.fetch_pr_comments.return_value = [object()]

    with pytest.raises(EmitInProgressError):
        svc.poll_issue_stage(sid, provider=provider)

    assert not svc.get(sid).stage_state.get("consumed_comment_ids")


def test_a_superseded_run_cannot_overwrite_the_finished_replacement(svc, store):
    sid = _processed(svc)
    old = store.try_start(sid)["admission"]["started_at"]
    store.heartbeat(sid, ttl_seconds=-1)
    store.reclaim_expired()
    new = store.try_start(sid)["admission"]["started_at"]
    assert store.mirror_unless_running(sid, service_status="processed", holder=new)

    assert not store.mirror_unless_running(sid, service_status="failed", holder=old)
    assert store.get(sid)["service_status"] == "processed"


def test_repeat_discard_during_a_run_is_refused(svc, store):
    sid = _processed(svc)
    _discard(svc, sid)
    _discard(svc, sid)  # idle: still a no-op
    store.try_start(sid)  # re-processing: granted before the session status moves

    with pytest.raises(EmitInProgressError):
        _discard(svc, sid)


def test_stage_poll_during_a_run_changes_nothing(svc, store):
    """A closed stage PR would discard the session: not while a run holds the row."""
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state())
    store.try_start(sid)
    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="closed")

    with pytest.raises(EmitInProgressError):
        svc.poll_issue_stage(sid, provider=provider)

    assert svc.get(sid).status == "processed"
    assert not provider.method_calls


def test_a_crashed_session_still_saying_reviewing_can_be_discarded(svc, store):
    sid = _processed(svc)
    _setup(svc, sid, status="reviewing")
    store.try_start(sid)
    store.heartbeat(sid, ttl_seconds=-1)

    _discard(svc, sid)

    assert store.get(sid)["service_status"] == "discarded"


def test_an_idle_repeat_discard_leaves_the_row_alone(svc, store):
    sid = _processed(svc)
    _discard(svc, sid)
    before = store.get(sid)

    _discard(svc, sid)

    assert store.get(sid) == before


def test_a_grant_during_the_provider_call_stops_the_stage_save(svc, store):
    """The poll's early check passed; a run is granted while it asks the provider."""
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state(current_stage="spec", head_sha="a" * 40))
    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="open")

    async def head_sha(_pr):
        store.try_start(sid)
        return "b" * 40

    provider._gh_client.get_pr_head_sha.side_effect = head_sha

    with pytest.raises(EmitInProgressError):
        svc.poll_issue_stage(sid, provider=provider)

    assert svc.get(sid).stage_state["head_sha"] == "a" * 40


def test_repeat_discard_is_refused_when_the_row_cannot_be_read(svc, store, monkeypatch):
    sid = _processed(svc)
    _discard(svc, sid)
    monkeypatch.setattr(store, "get", _boom)

    with pytest.raises(EmitInProgressError):
        _discard(svc, sid)


def _unattached(svc, monkeypatch) -> None:
    """Boot found ``job_states`` unready: shared sessions, but no job store."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://unready/db")
    monkeypatch.setattr(svc, "_job_store", None)
    monkeypatch.setattr(svc, "_session_store", SimpleNamespace(get=_boom))


@pytest.mark.parametrize("entry", ["process_async", "process", "ingest_approved_async"])
async def test_no_planning_when_the_job_store_never_attached(svc, monkeypatch, caplog, entry):
    """Planning unguarded could run beside another replica's run of the same plan."""
    sid = _processed(svc)
    _unattached(svc, monkeypatch)
    touched: list[str] = []
    for name in ("get", "ingest_approved"):
        monkeypatch.setattr(svc, name, lambda *_a, _n=name, **_k: touched.append(_n))
    calls = {
        "process_async": lambda: svc.process_async(sid),
        "process": lambda: asyncio.to_thread(svc.process, sid),
        "ingest_approved_async": lambda: svc.ingest_approved_async([]),
    }

    with pytest.raises(EmitInProgressError, match="cannot confirm"):
        await calls[entry]()

    assert not touched  # refused before anything is read or changed
    assert "job-state store is not attached" in caplog.text


async def test_planning_still_works_without_a_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    local = PlanService(persist=False)
    sid = local.ingest_text(_PLAN, title="Refund API").session_id

    session = await local.process_async(sid, external_runner=lambda _p, _e: [])

    assert session.status == "processed"


def test_the_refusal_comment_is_posted_while_the_row_is_held(svc, store, monkeypatch):
    """And a failing provider releases the row, with the comment id still consumed."""
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state(current_stage="plan", head_sha="b" * 40))

    async def refuse(state, *_args):
        state.consumed_comment_ids.append(7)

    owners = SimpleNamespace(owners_for=lambda *_a: ([], "CODEOWNERS"))
    monkeypatch.setattr("plan.stage_policy.verify_bound_approval", refuse)
    monkeypatch.setattr("plan.stage_machine.load_stage_policy", lambda *_a: owners)
    seen: list[str] = []

    async def comment(*_args):
        seen.append(store.get(sid)["lifecycle_state"])
        raise RuntimeError("provider down")

    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="open")
    provider._gh_client.get_pr_head_sha.return_value = "b" * 40
    provider.fetch_pr_comments.return_value = [object()]
    provider.add_comment.side_effect = comment

    with pytest.raises(RuntimeError, match="provider down"):
        svc.poll_issue_stage(sid, provider=provider)

    assert seen == ["running"]
    assert store.get(sid)["lifecycle_state"] != "running"
    assert svc.get(sid).stage_state["consumed_comment_ids"] == [7]


# ── waive, access approval and emit hold the row too (#1230) ─────────

_REQUIREMENT = {
    "resource": "db",
    "auth_class": "B",
    "bootstrap": "human",
    "credential_ref": "env:EXAMPLE_DB",
}


class _Http:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def post(self, *args, **kw):
        self.calls.append((args, kw))
        return {"taskId": "t-1", "status": "accepted"}


HELD = {
    "waive": lambda svc, sid, gh: svc.waive(
        sid, check_ids=["ac-child-coverage"], reason="accepted", waived_by="olaf"
    ),
    "access": lambda svc, sid, gh: svc.approve_access(
        sid, "db", approved_by="olaf", scope="read", ref_exists=lambda _r: True
    ),
    "emit_live": lambda svc, sid, gh: svc.emit(sid, repo="o/r", dry_run=False, gh=gh),
    "emit_dry": lambda svc, sid, gh: svc.emit(sid, repo="o/r"),
    "contract_dry": lambda svc, sid, gh: svc.emit_contract(sid, repo="o/r", dry_run=True),
}


def _prepare(svc: PlanService, sid: str, name: str) -> None:
    """Make ``HELD[name]`` an action that would succeed on an idle plan."""
    if name == "waive":  # an epic that covers no criterion: a hard failure to waive
        epic = svc.get(sid).epic
        epic.children = [ChildIssue(key="C1", title="Unrelated chore", kind="chore")]
        _setup(svc, sid, epic=epic)
    elif name == "access":
        contract = {"access": {"requirements": [_REQUIREMENT]}}
        _setup(svc, sid, contract_result={"contract": contract})
    elif name == "emit_live":
        _approve(svc, sid)


def _outcome(svc: PlanService, sid: str) -> dict:
    """What these actions write, copied."""
    session = svc.get(sid)
    out = session.model_dump(
        include={
            "access_approvals",
            "access_audit",
            "emit_result",
            "contract_result",
            "contract_emit_record",
            "emitted_issue_number",
        }
    )
    out["waivers"] = [w.model_dump() for w in session.review.readiness.waivers]
    return out


@pytest.mark.parametrize("name", HELD)
async def test_held_action_during_a_run_is_refused_and_changes_nothing(svc, store, name):
    sid = _processed(svc)
    _prepare(svc, sid, name)
    gh, seen = _Gh(), []

    def act(svc, sid):
        seen.append(_outcome(svc, sid))
        try:
            HELD[name](svc, sid, gh)
        finally:
            seen.append(_outcome(svc, sid))

    grants, raised = await _during_run(svc, sid, act)

    assert grants == 1
    assert isinstance(raised, EmitInProgressError), raised
    assert seen[0] == seen[1]
    assert not gh.titles
    assert svc.get(sid).status == "processed"
    assert store.get(sid)["service_status"] == "processed"


@pytest.mark.parametrize("name", HELD)
def test_no_run_is_granted_while_a_held_action_is_applied(svc, store, monkeypatch, name):
    sid = _processed(svc)
    _prepare(svc, sid, name)
    save, seen = svc._save, []

    def save_after_a_grant_attempt(session, **kw):
        seen.append(store.try_start(sid)["granted"])
        save(session, **kw)

    monkeypatch.setattr(svc, "_save", save_after_a_grant_attempt)

    HELD[name](svc, sid, _Gh())

    assert seen and not any(seen)
    assert store.get(sid)["lifecycle_state"] != "running"


async def test_a_run_during_a_live_emit_is_refused_and_the_emit_completes(svc):
    sid = _processed(svc)
    _approve(svc, sid)
    gate = threading.Event()
    gh, runs = _Gh(gate=gate), []

    emit = asyncio.create_task(asyncio.to_thread(HELD["emit_live"], svc, sid, gh))
    try:
        assert await asyncio.to_thread(gh.started.wait, 20)
        with pytest.raises(EmitInProgressError):
            await svc.process_async(sid, external_runner=lambda _p, _e: runs.append(1) or [])
        with pytest.raises(EmitInProgressError):  # the emit holds the row: no edit either
            svc.update_plan(sid, title="Edited during the emit")
    finally:
        gate.set()
    await emit

    assert not runs
    assert svc.get(sid).status == "emitted"
    again = _Gh()
    HELD["emit_live"](svc, sid, again)
    assert not again.titles


async def test_live_contract_emit_during_a_run_sends_nothing(svc):
    sid = _processed(svc)
    _approve(svc, sid)
    http = _Http()

    def act(svc, sid):
        svc.emit_contract(sid, repo="o/r", http=http, key="not-a-real-key", dry_run=False)

    _grants, raised = await _during_run(svc, sid, act)

    assert isinstance(raised, EmitInProgressError), raised
    assert not http.calls


@pytest.mark.parametrize("name", HELD)
def test_nothing_takes_the_row_before_the_first_bootstrap(svc, store, monkeypatch, name):
    sid = _processed(svc)
    _prepare(svc, sid, name)
    _setup(svc, sid, issue_stage_requested=True)
    before, taken = _outcome(svc, sid), []
    monkeypatch.setattr(store, "try_start", lambda *a, **kw: taken.append(a))
    # waive and access approval are refused for now; a staged plan never emits here.
    expected = EmitInProgressError if name in {"waive", "access"} else PlanServiceError
    gh = _Gh()

    with pytest.raises(PlanServiceError) as info:
        HELD[name](svc, sid, gh)

    assert type(info.value) is expected  # a retry (409) is not a bad request (400)
    assert not taken
    assert not gh.titles
    assert _outcome(svc, sid) == before


@pytest.mark.parametrize("name", ["waive", "access"])
def test_an_action_cannot_take_the_row_from_a_parked_first_bootstrap(svc, monkeypatch, name):
    """Processing has saved a review and the bootstrap has not held the row yet."""
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    _setup(svc, sid, issue_stage_requested=True, repo="o/r", origin_issue_number=1)
    process, raised = svc.process_async, []

    async def parked(session_id):
        out = await process(session_id, external_runner=lambda _p, _e: [])
        _prepare(svc, sid, name)
        try:
            HELD[name](svc, sid, _Gh())
        except Exception as exc:  # noqa: BLE001 - asserted below
            raised.append(exc)
        return out

    async def publish(state, *_args, **_kw):
        return state

    monkeypatch.setattr(svc, "process_async", parked)
    monkeypatch.setattr(
        "plan.stage_machine.load_stage_policy", lambda *_a: SimpleNamespace(base_sha="a" * 40)
    )
    monkeypatch.setattr("plan.stage_machine.bootstrap_intent_pr", publish)
    provider = AsyncMock()
    provider.get_default_branch.return_value = "main"

    session = svc.bootstrap_issue_stage(sid, provider=provider)

    assert [type(exc) for exc in raised] == [EmitInProgressError], raised
    assert session.stage_state["stage_status"] == "bootstrap_pending"


# ── #1234: re-gate, outcome events, a lost lease and early actions ──────────


@pytest.fixture
def shared(store, url, monkeypatch):
    """A service with the shared session store, which leases and versions rows."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    sessions = PlanSessionStore(database_url=url)
    yield PlanService(persist=False, job_store=store, session_store=sessions)
    sessions.close()


def _emit_lease(url: str, sid: str, until: object, owner: str = "dead:1:aaaa") -> None:
    """Set the emit lease directly: lapsing or holding it needs no waiting."""

    async def _write() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(
                update(PlanSessionRow)
                .where(PlanSessionRow.session_id == sid)
                .values(emit_lease_owner=owner, emit_lease_until=until)
            )
        await engine.dispose()

    asyncio.run(_write())


_PAST, _FUTURE = datetime(2000, 1, 1), datetime(2999, 1, 1)


def _lapse(url: str, sid: str) -> None:
    """The emit lease of ``sid`` runs out, whoever holds it."""

    async def _write() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.execute(
                update(PlanSessionRow)
                .where(PlanSessionRow.session_id == sid)
                .values(emit_lease_until=_PAST)
            )
        await engine.dispose()

    asyncio.run(_write())


def _crashed(store: JobStateStore, url: str, sid: str) -> None:
    """A dead emitter: a ``running`` row and both leases expired."""
    assert store.try_start(sid, capped=False)["granted"]
    store.heartbeat(sid, ttl_seconds=-1)
    _emit_lease(url, sid, _PAST)


def _run_now(svc: PlanService, sid: str) -> None:
    asyncio.run(svc.process_async(sid, external_runner=lambda _p, _e: []))


async def test_regate_during_a_run_is_refused(svc, store):
    sid = _processed(svc)

    grants, raised = await _during_run(svc, sid, lambda s, i: s.re_gate(i))

    assert grants == 1
    assert isinstance(raised, EmitInProgressError), raised
    assert store.get(sid)["service_status"] == "processed"


def _event(svc: PlanService, sid: str, service: str = "aifactory") -> dict:
    return {
        "correlation_key": svc.get(sid).correlation_key,
        "correlation": {"session_id": sid},
        "service": service,
        "status": "completed",
    }


def _rejected(svc: PlanService) -> str:
    """A plan with a correlation key, ready to run again."""
    sid = _processed(svc)
    _reject(svc, sid)
    return sid


async def test_outcome_event_during_a_run_is_stored(svc, store):
    sid = _rejected(svc)
    event = _event(svc, sid)

    grants, raised = await _during_run(svc, sid, lambda s, _i: s.record_downstream(event))

    assert (grants, raised) == (1, None)
    session = svc.get(sid)
    assert session.status == "processed"
    assert session.downstream.aifactory_status == "completed"


def test_two_racing_outcome_events_are_both_stored(shared, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from server.routes import contract_events, project_authz

    monkeypatch.setattr(project_authz, "_auth_disabled", lambda: True)  # no caller here
    sid = _rejected(shared)
    first, second = _event(shared, sid), _event(shared, sid, "tfactory")
    monkeypatch.setattr(contract_events, "SERVICE", shared)
    upsert = shared._session_store.upsert
    raced = []

    def racing(session_id, **kw):
        if not raced:
            raced.append(1)
            assert shared.record_downstream(second)
        return upsert(session_id, **kw)

    monkeypatch.setattr(shared._session_store, "upsert", racing)
    app = FastAPI()
    app.include_router(contract_events.router)

    assert TestClient(app).post("/api/contract-events", json=first).status_code == 200

    stored = shared.get(sid).downstream
    assert (stored.aifactory_status, stored.tfactory_status) == ("completed", "completed")


def test_a_change_beside_the_feedback_still_conflicts(shared):
    sid = _rejected(shared)
    stale = shared.get(sid)
    _setup(shared, sid, selected_category="changed")

    stale.selected_template = "mine"
    with pytest.raises(StaleSessionError):
        shared._save(stale)


def test_unversioned_copy_never_overwrites(shared, store, url, monkeypatch):
    sid = _rejected(shared)
    other = PlanSessionStore(database_url=url)
    try:
        shared._list_sessions()  # caches copies that carry no version
        writer = PlanService(persist=False, job_store=store, session_store=other)
        assert writer.record_downstream(_event(writer, sid))
        with monkeypatch.context() as patch:
            patch.setattr(shared._session_store, "get", _boom)
            copy = shared.get(sid)
        with pytest.raises(StaleSessionError):
            shared._save(copy)
        assert shared.get(sid).downstream is not None
    finally:
        other.close()


class _HeldGh(_Gh):
    """Parks inside the first child's create, after GitHub took it."""

    def __init__(self) -> None:
        super().__init__()
        self.parked, self.release = threading.Event(), threading.Event()

    def create_issue(self, title, body, labels):
        number = super().create_issue(title, body, labels)
        if len(self.titles) == 2:
            self.parked.set()
            assert self.release.wait(20)
        return number


def test_no_run_is_granted_while_a_live_emit_lost_its_row(shared, store):
    sid = _approved(shared)
    gh, out = _HeldGh(), {}
    emit = threading.Thread(
        target=lambda: out.update(s=shared.emit(sid, repo="o/r", dry_run=False, gh=gh))
    )
    emit.start()
    try:
        assert gh.parked.wait(20)
        store.heartbeat(sid, ttl_seconds=-1)
        with pytest.raises(EmitInProgressError):
            _run_now(shared, sid)
    finally:
        gh.release.set()
        emit.join(30)

    session = shared.get(sid)
    assert len(session.emit_result["child_numbers"]) == len(session.epic.children)
    assert store.get(sid)["service_status"] == "emitted"


def test_a_lease_expiring_this_second_is_live(shared, store, url):
    if not url.startswith("sqlite"):
        pytest.skip("needs the whole-second SQLite clock")
    sid = _processed(shared)
    engine = create_engine(url.replace("+aiosqlite", ""))

    def second() -> str:
        with engine.connect() as conn:
            return conn.execute(text("select datetime('now')")).scalar_one()

    for _ in range(20):
        store.mirror_unless_running(sid, service_status="ingested")
        assert store.try_start(sid, capped=False)["granted"]
        store.heartbeat(sid, ttl_seconds=-1)
        before = second()
        with engine.begin() as conn:
            conn.execute(
                text(
                    "update plan_sessions set emit_lease_owner='x', "
                    "emit_lease_until=datetime('now') where session_id=:s"
                ),
                {"s": sid},
            )
        reclaimed = store.reclaim_expired()
        renewed = shared._session_store.renew_emit_lease(sid, "x", 60)
        if second() == before:
            break
        store.heartbeat(sid, ttl_seconds=-1)
        _emit_lease(url, sid, _PAST)
        store.reclaim_expired()
    engine.dispose()
    assert (reclaimed, renewed) == (0, True)


def test_another_holders_live_lease_protects_the_row(shared, store, url):
    sid = _processed(shared)
    assert store.try_start(sid, capped=False)["granted"]
    store.heartbeat(sid, ttl_seconds=-1)
    _emit_lease(url, sid, _FUTURE, "live:1:bbbb")

    assert store.reclaim_expired() == 0
    assert store.try_start(sid, capped=False)["granted"] is False
    assert store.reclaim_expired(emit_owner="other:2:cccc") == 0
    assert store.try_start(sid, capped=False, emit_owner="other:2:cccc")["granted"] is False
    assert store.get(sid)["lifecycle_state"] == "running"
    assert store.reclaim_expired(emit_owner="live:1:bbbb") == 1


def test_lone_emit_retry_recovers_a_crashed_emit(shared, store, url):
    sid = _approved(shared)
    _crashed(store, url, sid)

    assert shared.emit(sid, repo="o/r", dry_run=False, gh=_Gh()).status == "emitted"


def test_the_refusal_says_how_a_dead_hold_ends(shared, store):
    sid = _processed(shared)
    assert store.try_start(sid, capped=False)["granted"]

    with pytest.raises(EmitInProgressError, match="next time any plan is processed"):
        shared.re_gate(sid)


def test_lone_poll_recovers_a_crashed_emit(shared, store, url):
    sid = _processed(shared)
    _setup(shared, sid, stage_state=_stage_state())
    _crashed(store, url, sid)

    _stage_pr_closed(shared, sid)

    assert shared.get(sid).status == "discarded"


def _staged(svc: PlanService) -> str:
    return svc.ingest_text(
        _PLAN,
        title="Refund API",
        repo="o/r",
        origin_issue_number=1,
        issue_stage_requested=True,
    ).session_id


@pytest.fixture
def published(monkeypatch) -> list[str]:
    """The status of each session whose intent draft PR was published."""
    calls: list[str] = []

    async def publish(state, _provider, session, **_kw):
        calls.append(session.status)
        state.pr_number, state.stage_status = 2, "draft"
        return state

    monkeypatch.setattr("plan.stage_machine.bootstrap_intent_pr", publish)
    monkeypatch.setattr(
        "plan.stage_machine.load_stage_policy", lambda *_a: SimpleNamespace(base_sha="a" * 40)
    )
    return calls


def _provider() -> AsyncMock:
    provider = AsyncMock()
    provider.get_default_branch.return_value = "main"
    return provider


def _boot(svc: PlanService, sid: str, **kw) -> None:
    svc.bootstrap_issue_stage(sid, provider=_provider(), **kw)


def test_lone_first_setup_recovers(shared, store, url, published):
    sid = _staged(shared)
    _crashed(store, url, sid)

    _boot(shared, sid)

    assert published == ["processed"]


def _fake_gh(monkeypatch, on_create):
    """Replace the ``gh`` subprocess; returns the titles of the issues created."""
    from plan.emit import gh_runner

    created: list[str] = []

    def run(argv, **_kw):
        out = ""
        if argv[1:3] == ["issue", "create"]:
            created.append(argv[argv.index("--title") + 1])
            out = f"https://github.com/o/r/issues/{100 + len(created)}"
            on_create(len(created))
        elif argv[1] == "api":
            out = "1"
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    monkeypatch.setattr(gh_runner, "_default_runner_fn", run)
    return created


def test_emit_stops_when_its_lease_lapsed(shared, url, monkeypatch):
    sid = _approved(shared)
    lapse = [True]

    def on_create(count):
        if count == 2 and lapse:
            lapse.clear()
            _lapse(url, sid)

    created = _fake_gh(monkeypatch, on_create)

    first = shared.emit(sid, repo="o/r", dry_run=False)

    assert len(created) == 2
    assert first.status != "emitted"
    assert first.emitted_issue_number == 101
    assert len(shared.get(sid).emit_result["child_numbers"]) == 1
    assert shared.emit(sid, repo="o/r", dry_run=False).status == "emitted"
    assert len(created) == len(set(created)) == 1 + len(shared.get(sid).epic.children)


class _LapsingHttp:
    """The emit lease lapses inside the first POST."""

    def __init__(self, lapse, *, fail: bool = False) -> None:
        self.posts = 0
        self._lapse, self._fail = lapse, fail

    def post(self, *_a, **_kw):
        self.posts += 1
        if self.posts == 1:
            self._lapse()
            if self._fail:
                raise URLError("connection reset")
        return {"taskId": "t-1"}

    def get(self, *_a, **_kw):
        return {}  # never matches, so the read-back asks for another send


@pytest.mark.parametrize("mode", ["readback", "fallback"])
def test_no_post_after_the_lease_lapses(shared, url, monkeypatch, mode):
    sid = _approved(shared)
    if mode == "readback":
        monkeypatch.setenv(contract_emit._HANDSHAKE_ENV, "1")
    else:
        monkeypatch.setenv("PFACTORY_EMIT_FALLBACK", "1")
    http = _LapsingHttp(lambda: _lapse(url, sid), fail=mode == "fallback")

    out = shared.emit_contract(sid, dry_run=False, http=http)

    assert http.posts == 1
    assert out.contract_result["outcome"] == "unknown"
    if mode == "readback":  # the id the first POST returned is not lost
        assert out.contract_result["correlation"]["task_id"] == "t-1"


def test_gh_create_in_flight_is_killed_before_the_lease_lapses(
    shared, store, tmp_path, monkeypatch
):
    from plan.emit.github_emitter import _is_retryable

    sid = _approved(shared)
    marker = tmp_path / "creates"
    fake = tmp_path / "bin" / "gh"
    fake.parent.mkdir()
    fake.write_text(
        f'#!/bin/sh\nif [ "$1 $2" = "issue create" ]; then echo x >> {marker}; exec sleep 30; fi\n'
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PFACTORY_EMIT_LEASE_TTL_SECONDS", "4")
    out: dict = {}
    emit = threading.Thread(
        target=lambda: out.update(s=shared.emit(sid, repo="o/r", dry_run=False))
    )
    emit.start()
    deadline = time.monotonic() + 20
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)  # wait for the create to be in flight
    started = time.monotonic()
    store.heartbeat(sid, ttl_seconds=-1)
    with pytest.raises(EmitInProgressError):
        _run_now(shared, sid)
    emit.join(60)

    assert time.monotonic() - started < 4
    errors = out["s"].emit_result["errors"]
    assert "gh timed out" in errors[0]
    assert not _is_retryable(RuntimeError(errors[0]))
    assert marker.read_text().count("x") == 1


def _handoff_pending(svc: PlanService) -> str:
    """A staged plan whose approved handoff is still to be sent (needs a signing key)."""
    sid = _processed(svc)
    svc.approve(
        sid,
        approver="a",
        user_id="7",
        auth_kind="provider_review",
        provider="github",
        provider_user_id=7,
        username="a",
        pr_number=2,
        approved_head_sha="a" * 40,
    )
    _setup(
        svc,
        sid,
        issue_stage_requested=True,
        stage_state=_stage_state(
            current_stage="approved",
            stage_status="handoff_pending",
            head_sha="a" * 40,
            approved_head_sha="a" * 40,
            plan_hash=svc.get(sid).plan.compute_hash(),
        ),
    )
    return sid


def _stage_provider(on_fetch=lambda: None) -> AsyncMock:
    provider = AsyncMock()

    async def fetch_pr(_number):
        await asyncio.to_thread(on_fetch)
        return SimpleNamespace(target_branch="main", state="open")

    provider.fetch_pr.side_effect = fetch_pr
    provider._gh_client.get_pr_head_sha.return_value = "a" * 40
    return provider


def _outside_writes(provider: AsyncMock) -> int:
    return sum(
        m.await_count for m in (provider.apply_labels, provider.remove_labels, provider.add_comment)
    )


def test_unsent_handoff_stays_pending(shared, url, monkeypatch):
    monkeypatch.setenv("AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY", "test-key")
    sid = _handoff_pending(shared)
    posts: list[int] = []
    http = SimpleNamespace(post=lambda *_a, **_kw: posts.append(1) or {"taskId": "t-1"})
    monkeypatch.setattr("plan.emit.http_transport._UrllibHttp", lambda: http)
    lapse = [True]
    provider = _stage_provider(lambda: _lapse(url, sid) if lapse else None)

    with pytest.raises(EmitInProgressError):
        shared.poll_issue_stage(sid, provider=provider)

    assert (len(posts), _outside_writes(provider)) == (0, 0)
    assert shared.get(sid).stage_state["stage_status"] == "handoff_pending"
    lapse.clear()
    shared.poll_issue_stage(sid, provider=provider)
    assert len(posts) == 1
    assert shared.get(sid).stage_state["current_stage"] == "building"


@pytest.mark.parametrize("answer", ["retry", "success"])
def test_sent_handoff_without_the_lease_writes_nothing_outside(shared, url, monkeypatch, answer):
    monkeypatch.setenv("AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY", "test-key")
    sid = _handoff_pending(shared)
    if answer == "retry":
        monkeypatch.setenv(contract_emit._HANDSHAKE_ENV, "1")
    http = _LapsingHttp(lambda: _lapse(url, sid))
    monkeypatch.setattr("plan.emit.http_transport._UrllibHttp", lambda: http)
    provider = _stage_provider()

    shared.poll_issue_stage(sid, provider=provider)

    assert (http.posts, _outside_writes(provider)) == (1, 0)
    stage = shared.get(sid).stage_state["current_stage"]
    assert stage == ("needs_human" if answer == "retry" else "building")


@pytest.fixture
def stages_on(monkeypatch):
    from server.background import stage_poller

    monkeypatch.setattr(
        stage_poller, "get_settings", lambda: SimpleNamespace(ISSUE_STAGES_ENABLED=True)
    )
    monkeypatch.setattr("runners.github.providers.factory.get_provider", lambda *_a: _provider())
    return stage_poller.poll_active_issue_stages


def test_setup_refused_by_a_holder_is_retried_by_the_poller(shared, published, stages_on):
    sid = _staged(shared)
    refused: list[Exception] = []

    def boot():
        try:
            _boot(shared, sid)
        except EmitInProgressError as exc:
            refused.append(exc)

    with shared._holding_row(shared.get(sid)):
        thread = threading.Thread(target=boot)
        thread.start()
        thread.join(20)
    assert refused

    stages_on(shared)

    assert published == ["processed"]


def test_failed_setup_is_not_retried(shared, published, stages_on, monkeypatch):
    sid = _staged(shared)
    attempts: list[int] = []

    def broken(*_a):
        attempts.append(1)
        raise RuntimeError("provider down")

    monkeypatch.setattr("runners.github.providers.factory.get_provider", broken)
    with pytest.raises(RuntimeError):
        shared.bootstrap_issue_stage(sid)

    stages_on(shared)
    stages_on(shared)

    assert (len(attempts), published) == (1, [])


def test_sweep_during_intake_keeps_the_obligation(shared, published, stages_on, monkeypatch):
    save = shared._save
    swept = []

    def save_then_sweep(session, **kw):
        save(session, **kw)
        if not swept:
            swept.append(1)
            stages_on(shared)

    monkeypatch.setattr(shared, "_save", save_then_sweep)
    sid = _staged(shared)

    assert shared.get(sid).bootstrap_owed is True
    stages_on(shared)
    assert published == ["processed"]


@pytest.mark.parametrize("name", ["reject", "discard"])
@pytest.mark.parametrize("when", ["before_grant", "after_run"])
def test_dropped_plan_gets_no_draft_pr(shared, store, published, monkeypatch, name, when):
    sid = _staged(shared)
    if name == "reject" or when == "after_run":
        _run_now(shared, sid)
    real = type(shared).process_async

    async def around(session_id, **kw):
        if when == "before_grant":
            await asyncio.to_thread(ACTIONS[name], shared, session_id)
        result = await real(shared, session_id, external_runner=lambda _p, _e: [])
        if when == "after_run":
            await asyncio.to_thread(ACTIONS[name], shared, session_id)
        return result

    monkeypatch.setattr(shared, "process_async", around)

    _boot(shared, sid)

    session = shared.get(sid)
    assert published == []
    assert session.status == AFTER[name][0]
    assert session.bootstrap_owed is False
    assert store.get(sid)["lifecycle_state"] != "running"


def test_a_session_stored_before_the_change_is_not_swept(shared, published, stages_on):
    sid = _staged(shared)
    row = shared._session_store.get(sid)
    payload = json.loads(row[0])
    del payload["bootstrap_owed"]
    shared._session_store.upsert(
        sid, payload=json.dumps(payload), seq=1, tenant_id="default", expected_version=row[1]
    )

    stages_on(shared)

    assert published == []


@pytest.mark.parametrize("when", ["before_setup", "before_grant"])
def test_a_selected_sweep_respects_a_cleared_obligation(shared, published, monkeypatch, when):
    sid = _staged(shared)
    _run_now(shared, sid)
    real = type(shared).process_async

    def drop_and_reprocess():
        _setup(shared, sid, bootstrap_owed=False)
        asyncio.run(real(shared, sid, external_runner=lambda _p, _e: []))

    async def around(session_id, **kw):
        # A plain thread: the person's run does not inherit the setup's context.
        await asyncio.get_running_loop().run_in_executor(None, drop_and_reprocess)
        return await real(shared, session_id, external_runner=lambda _p, _e: [])

    if when == "before_setup":
        drop_and_reprocess()
    else:
        monkeypatch.setattr(shared, "process_async", around)

    _boot(shared, sid, owed_only=True)

    assert published == []
    assert shared.get(sid).status == "processed"


# ── #1234, first diff review ────────────────────────────────────────────────


@pytest.mark.parametrize("when", ["before_grant", "after_run"])
def test_a_setup_finished_by_another_is_not_published_again(
    shared, store, published, monkeypatch, when
):
    sid = _staged(shared)
    real = type(shared).process_async
    runs: list[int] = []

    def other_finishes():
        _setup(shared, sid, stage_state=_stage_state())

    async def around(session_id, **_kw):
        if when == "before_grant":
            await asyncio.to_thread(other_finishes)
        result = await real(shared, session_id, external_runner=lambda _p, _e: runs.append(1) or [])
        if when == "after_run":
            await asyncio.to_thread(other_finishes)
        return result

    monkeypatch.setattr(shared, "process_async", around)

    _boot(shared, sid)

    assert published == []
    assert shared.get(sid).stage_state == _stage_state()
    assert store.get(sid)["lifecycle_state"] != "running"
    if when == "before_grant":
        assert runs == []


@pytest.mark.parametrize("path", ["building", "needs_human"])
@pytest.mark.parametrize("lapses_in", ["remove_labels", "apply_labels"])
def test_every_handoff_write_needs_the_lease(shared, url, monkeypatch, path, lapses_in):
    monkeypatch.setenv("AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY", "test-key")
    sid = _handoff_pending(shared)

    def post(*_a, **_kw):
        if path == "needs_human":
            raise URLError("connection reset")
        return {"taskId": "t-1"}

    monkeypatch.setattr("plan.emit.http_transport._UrllibHttp", lambda: SimpleNamespace(post=post))
    provider = _stage_provider()

    async def lapse(*_a):
        await asyncio.to_thread(_lapse, url, sid)

    getattr(provider, lapses_in).side_effect = lapse

    shared.poll_issue_stage(sid, provider=provider)

    assert shared.get(sid).stage_state["current_stage"] == path
    assert (
        provider.remove_labels.await_count,
        provider.apply_labels.await_count,
        provider.add_comment.await_count,
    ) == (1, int(lapses_in == "apply_labels"), 0)


def test_a_poller_setup_does_not_wait_for_a_slot(shared, store, published, stages_on):
    sid = _staged(shared)
    busy = [f"busy-{n}" for n in range(4)]
    for job in busy:
        store.upsert(job, service_status="ingested")
        assert store.try_start(job)["granted"]

    def free() -> None:
        for job in busy:
            store.heartbeat(job, ttl_seconds=-1)
        store.reclaim_expired()

    sweep = threading.Thread(target=lambda: stages_on(shared), daemon=True)
    sweep.start()
    sweep.join(10)
    waited = sweep.is_alive()
    owed = shared.get(sid).bootstrap_owed
    free()
    sweep.join(20)

    assert (waited, owed, published) == (False, True, [])
    stages_on(shared)
    assert published == ["processed"]


@pytest.mark.parametrize("where", ["payload", "downstream"])
def test_a_newer_replicas_field_is_not_merged_away(shared, where):
    sid = _rejected(shared)
    stale = shared.get(sid)
    if where == "downstream":
        assert shared.record_downstream(_event(shared, sid))
    raw, version = shared._session_store.get(sid)
    payload = json.loads(raw)
    target = payload if where == "payload" else payload["downstream"]
    target["from_a_newer_replica"] = 1
    shared._session_store.upsert(
        sid, payload=json.dumps(payload), seq=1, tenant_id="default", expected_version=version
    )

    with pytest.raises(StaleSessionError):
        shared._save(stale)

    assert "from_a_newer_replica" in shared._session_store.get(sid)[0]


# ── #1234, second diff review ───────────────────────────────────────────────


def _rewrite(svc: PlanService, sid: str, change) -> None:
    """Write the stored row as another replica's code would."""
    raw, version = svc._session_store.get(sid)
    payload = json.loads(raw)
    change(payload)
    assert svc._session_store.upsert(
        sid, payload=json.dumps(payload), seq=1, tenant_id="default", expected_version=version
    )


def test_an_outcome_event_on_a_pre_upgrade_row_is_merged(shared):
    sid = _rejected(shared)
    _rewrite(shared, sid, lambda p: p.pop("bootstrap_owed"))
    stale = shared.get(sid)
    assert shared.record_downstream(_event(shared, sid))

    stale.selected_template = "mine"
    shared._save(stale)

    stored = shared.get(sid)
    assert (stored.selected_template, stored.downstream.aifactory_status) == ("mine", "completed")


def test_a_run_over_a_pre_upgrade_row_survives_an_outcome_event(shared, monkeypatch):
    sid = _rejected(shared)
    event = _event(shared, sid)
    _rewrite(shared, sid, lambda p: p.pop("bootstrap_owed"))
    upsert = shared._session_store.upsert
    raced: list[int] = []

    def racing(session_id, **kw):
        if not raced:  # before the run's first write, so its base is the old row
            raced.append(1)
            assert shared.record_downstream(event)
        return upsert(session_id, **kw)

    monkeypatch.setattr(shared._session_store, "upsert", racing)

    _run_now(shared, sid)

    session = shared.get(sid)
    assert (session.status, session.downstream.aifactory_status) == ("processed", "completed")


def test_a_field_already_there_at_the_read_is_not_merged_away(shared):
    sid = _rejected(shared)
    assert shared.record_downstream(_event(shared, sid))
    feedback = json.loads(shared._session_store.get(sid)[0])["downstream"]
    _rewrite(shared, sid, lambda p: p.update(from_a_newer_replica=1, downstream=None))
    stale = shared.get(sid)
    _rewrite(shared, sid, lambda p: p.update(downstream=feedback))  # its outcome event

    with pytest.raises(StaleSessionError):
        shared._save(stale)

    assert "from_a_newer_replica" in shared._session_store.get(sid)[0]


def test_one_refused_label_write_stops_the_rest(shared, monkeypatch):
    monkeypatch.setenv("AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY", "test-key")
    sid = _handoff_pending(shared)
    renew = shared._session_store.renew_emit_lease
    fail_once: list[int] = []

    def post(*_a, **_kw):
        fail_once.append(1)  # the next confirmation fails, later ones succeed
        return {"taskId": "t-1"}

    def flaky(*args):
        if fail_once:
            fail_once.clear()
            raise ConnectionError("db blip")
        return renew(*args)

    monkeypatch.setattr(shared._session_store, "renew_emit_lease", flaky)
    monkeypatch.setattr("plan.emit.http_transport._UrllibHttp", lambda: SimpleNamespace(post=post))
    provider = _stage_provider()

    shared.poll_issue_stage(sid, provider=provider)

    assert shared.get(sid).stage_state["current_stage"] == "building"
    assert _outside_writes(provider) == 0


# ── #1238: a superseded run writes nothing, a rejected plan stays unpublished ─


def _take_over(store, url: str, sid: str) -> str:
    """Both leases lapse and another grant takes the row; returns its stamp."""
    # Its own thread: some callers sit inside a running event loop.
    lapse = threading.Thread(target=_emit_lease, args=(url, sid, _PAST))
    lapse.start()
    lapse.join()
    store.heartbeat(sid, ttl_seconds=-1)
    store.reclaim_expired()
    grant = store.try_start(sid)
    assert grant["granted"]
    return grant["admission"]["started_at"]


def _parked():
    entered, finish = threading.Event(), threading.Event()

    def runner(_plan, _epic):
        entered.set()
        assert finish.wait(timeout=20)
        return []

    return runner, entered, finish


async def test_superseded_run_writes_nothing(shared, store):
    sid = _processed(shared)
    (run_a, in_a, end_a), (run_b, in_b, end_b) = _parked(), _parked()
    first = asyncio.create_task(shared.process_async(sid, external_runner=run_a))
    assert await asyncio.to_thread(in_a.wait, 20)
    store.heartbeat(sid, ttl_seconds=-1)  # its heartbeat is late
    assert store.reclaim_expired() == 1
    second = asyncio.create_task(shared.process_async(sid, external_runner=run_b))
    assert await asyncio.to_thread(in_b.wait, 20)
    before = shared._session_store.get(sid)

    end_a.set()
    with pytest.raises(StaleSessionError):
        await first
    assert shared._session_store.get(sid) == before

    end_b.set()
    assert (await second).status == "processed"
    assert store.get(sid)["lifecycle_state"] == "review"


async def test_late_run_nobody_replaced_is_kept(shared, store):
    sid = _processed(shared)
    runner, entered, finish = _parked()
    run = asyncio.create_task(shared.process_async(sid, external_runner=runner))
    assert await asyncio.to_thread(entered.wait, 20)
    store.heartbeat(sid, ttl_seconds=-1)
    assert store.reclaim_expired() == 1
    assert store.get(sid)["error"]

    finish.set()
    assert (await run).status == "processed"
    row = store.get(sid)
    assert (row["lifecycle_state"], row["error"]) == ("review", None)


def test_superseded_hold_writes_nothing(shared, store, url, monkeypatch):
    sid = _processed(shared)
    real, seen = shared._holding_row, []

    @contextmanager
    def taken_over(session):
        with real(session):
            _take_over(store, url, sid)
            seen.append(shared._session_store.get(sid))
            yield

    monkeypatch.setattr(shared, "_holding_row", taken_over)
    with pytest.raises(StaleSessionError):
        _reject(shared, sid)
    assert seen == [shared._session_store.get(sid)]


@pytest.mark.parametrize("taken", [True, False])
@pytest.mark.usefixtures("published")
def test_setup_callbacks_carry_the_grant(shared, store, url, monkeypatch, taken):
    sid = _staged(shared)
    versions: list = []

    async def publish(state, _provider, _session, before_push, **_kw):
        if taken:
            _take_over(store, url, sid)
        versions.append(shared._session_store.get(sid)[1])
        try:
            before_push("b" * 40)
        finally:
            versions.append(shared._session_store.get(sid)[1])
        state.pr_number, state.stage_status = 2, "draft"
        return state

    monkeypatch.setattr(sm, "bootstrap_intent_pr", publish)
    with pytest.raises(StaleSessionError) if taken else nullcontext():
        _boot(shared, sid)
    assert versions[1] - versions[0] == (0 if taken else 1)


@pytest.mark.parametrize("path", ["recovery", "approval"])
def test_superseded_poll_callbacks_write_nothing(shared, store, url, monkeypatch, path):
    sid = _staged(shared)
    _run_now(shared, sid)
    state = _stage_state(
        stage_status="advance_pending" if path == "recovery" else "draft",
        current_stage="intent",
        head_sha="h",
    )
    _setup(shared, sid, stage_state=state, bootstrap_owed=False)
    seen: dict = {}

    async def advance(state, _p, _s, before_push, **_kw):
        _take_over(store, url, sid)
        seen["version"] = shared._session_store.get(sid)[1]
        before_push("b" * 40)
        return state

    async def approve(*_a):
        return SimpleNamespace(stage="intent")

    monkeypatch.setattr(sm, "advance_stage_on_pr", advance)
    monkeypatch.setattr("plan.stage_policy.verify_bound_approval", approve)
    monkeypatch.setattr(sm, "load_stage_policy", lambda *_a: SimpleNamespace(verify_lanes=()))
    provider = AsyncMock()
    provider.fetch_pr.return_value = SimpleNamespace(target_branch="main", state="open")
    provider._gh_client.get_pr_head_sha.return_value = "h"
    provider.fetch_pr_comments.return_value = [object()]
    with suppress(StaleSessionError):
        shared.poll_issue_stage(sid, provider=provider)
    assert shared._session_store.get(sid)[1] == seen["version"], "superseded poll wrote"


@pytest.mark.parametrize("when", ["after_hold", "before_hold", "uncontested"])
@pytest.mark.usefixtures("published")
def test_failed_setup_cleanup(shared, store, url, monkeypatch, when):
    sid = _staged(shared)

    def fail(*_a):
        if when == "after_hold":
            _take_over(store, url, sid)
        raise RuntimeError("policy")

    if when == "before_hold":

        def get_provider(*_a):
            assert store.try_start(sid)["granted"]  # another run holds the row
            raise RuntimeError("provider")

        monkeypatch.setattr("runners.github.providers.factory.get_provider", get_provider)
        with pytest.raises(RuntimeError):
            shared.bootstrap_issue_stage(sid)
    else:
        monkeypatch.setattr(sm, "load_stage_policy", fail)
        with pytest.raises(RuntimeError):
            _boot(shared, sid)
    assert shared.get(sid).bootstrap_owed is (when != "uncontested")


def _publish_failed_once(svc: PlanService, monkeypatch) -> str:
    """A staged plan whose first draft PR failed: ``bootstrap_pending``."""

    async def fail(*_a, **_kw):
        raise RuntimeError("provider down")

    sid = _staged(svc)
    with monkeypatch.context() as patch:
        patch.setattr(sm, "bootstrap_intent_pr", fail)
        with pytest.raises(RuntimeError):
            _boot(svc, sid)
    assert svc.get(sid).stage_state["stage_status"] == "bootstrap_pending"
    return sid


def test_rejected_plan_is_not_published_by_the_poller(shared, published, stages_on, monkeypatch):
    sid = _publish_failed_once(shared, monkeypatch)
    _reject(shared, sid)
    _run_now(shared, sid)
    assert stages_on(shared) == []  # not even tried
    assert published == []


def test_rejected_plan_is_not_published_by_a_delayed_setup(shared, published):
    sid = _staged(shared)
    _run_now(shared, sid)  # a person's run, before the setup the intake spawned
    _reject(shared, sid)
    _run_now(shared, sid)
    _boot(shared, sid)
    assert published == []


def test_edited_rejected_plan_is_published_once(shared, published, stages_on):
    sid = _staged(shared)
    _run_now(shared, sid)
    _reject(shared, sid)
    shared.update_plan(sid, description="A different refund plan")
    stages_on(shared)
    assert published == []  # edited, not processed yet
    _run_now(shared, sid)
    stages_on(shared)
    stages_on(shared)
    assert published == ["processed"]


@pytest.mark.parametrize("path", ["edit_then_poll", "same_text_reprocess"])
def test_old_reject_survives_an_edit(shared, published, stages_on, monkeypatch, path):
    sid = _publish_failed_once(shared, monkeypatch)
    _reject(shared, sid)
    _rewrite(shared, sid, lambda p: p.pop("rejected_text", None))  # stored before #1238
    shared.update_plan(sid, title=shared.get(sid).plan.title)
    if path == "same_text_reprocess":
        _run_now(shared, sid)
    stages_on(shared)
    assert published == []


async def _from_issue(shared, monkeypatch, spawned, **over):
    """The real route, with access and project lookups stubbed."""
    from server.routes import plan_pipeline as pp, projects

    async def org(*_a, **_k):
        return None

    async def access(*_a, **_k):
        return SimpleNamespace(project_id="p1")

    monkeypatch.setattr(pp, "SERVICE", shared)
    monkeypatch.setattr(pp, "_ingest_org", org)
    monkeypatch.setattr(pp, "require_repo_project_role", access)
    monkeypatch.setattr(pp.project_paths, "load_projects", dict)
    monkeypatch.setattr(pp, "resolve_tenant", lambda _r: "default")
    monkeypatch.setattr(pp, "_user", lambda _r: None)
    monkeypatch.setattr(
        pp, "_attribution", lambda *_a, **_k: {"originator": None, "agent_identity": None}
    )
    monkeypatch.setattr(pp, "get_settings", lambda: SimpleNamespace(ISSUE_STAGES_ENABLED=True))
    monkeypatch.setattr(pp, "spawn", lambda coro, name: spawned.append(coro))
    monkeypatch.setattr(projects, "ensure_tracked_project", lambda *_a: None)
    body = pp.FromIssueBody(
        repo="o/r",
        issue_number=1,
        title="Refund API",
        body="# Refund API\nAdd it.\n## Acceptance Criteria\n- refunds work\n",
        **over,
    )
    return await pp.ingest_from_issue(body, request=None, db=None)


@pytest.mark.parametrize("edit", ["same_text_ok", "edited_then_failed"])
async def test_rejected_plan_is_not_published_by_a_redelivery(shared, published, monkeypatch, edit):
    sid = await asyncio.to_thread(_staged, shared)
    await asyncio.to_thread(_run_now, shared, sid)
    await asyncio.to_thread(_reject, shared, sid)
    if edit == "edited_then_failed":
        await asyncio.to_thread(shared.update_plan, sid, description="changed")
        real = shared._decompose
        monkeypatch.setattr(shared, "_decompose", _boom)
        with pytest.raises(RuntimeError):
            await asyncio.to_thread(_run_now, shared, sid)
        monkeypatch.setattr(shared, "_decompose", real)
        assert shared.get(sid).status == "failed"
    else:
        await asyncio.to_thread(_run_now, shared, sid)
    monkeypatch.setattr("runners.github.providers.factory.get_provider", lambda *_a: _provider())
    spawned: list = []
    result = await _from_issue(shared, monkeypatch, spawned)
    for coro in spawned:
        await coro
    assert (result["session_id"], published) == (sid, [])


@pytest.fixture
def pushed(shared, monkeypatch, tmp_path):
    """A real ``bootstrap_intent_pr`` whose push landed and whose PR call failed."""
    remote: dict = {}
    opened: list = []

    def git(args, **_kw):
        if args[0] == "clone":
            (tmp_path / "w").mkdir(exist_ok=True)
        if args[0] == "push":
            remote["branch"] = dict(remote["staged"])
        return SimpleNamespace(stdout="c" * 40 + "\n")

    def write(_work, stage, slug, content):
        remote["staged"] = {f"{stage}/{slug}": content}
        return f"{stage}/{slug}.md"

    @contextmanager
    def clone(*_a, **_k):
        ok = "branch" in remote
        yield SimpleNamespace(ok=ok, path=tmp_path if ok else None, commit="c" * 40 if ok else None)

    async def open_pr(**_kw):
        if not opened:
            opened.append(None)
            raise RuntimeError("PR API down")
        opened.append(1)
        return 7, "u"

    monkeypatch.setattr(sm, "_run_git", git)
    monkeypatch.setattr(sm, "_write_stage_file", write)
    monkeypatch.setattr(
        sm, "_read_stage_file", lambda _p, s, slug: remote["branch"].get(f"{s}/{slug}")
    )
    monkeypatch.setattr(sm, "clone_for_recon", clone)
    monkeypatch.setattr(sm, "_open_draft_pr", open_pr)
    monkeypatch.setattr(sm, "sync_stage_label", AsyncMock())
    monkeypatch.setattr(sm, "load_stage_policy", lambda *_a: SimpleNamespace(base_sha="a" * 40))
    sid = _staged(shared)
    provider = _provider()
    provider.fetch_prs.return_value = []
    with pytest.raises(RuntimeError):
        shared.bootstrap_issue_stage(sid, provider=provider)
    return SimpleNamespace(sid=sid, provider=provider, remote=remote, opened=opened)


def test_pushed_branch_is_recovered(shared, pushed):
    shared.bootstrap_issue_stage(pushed.sid, provider=pushed.provider)
    assert shared.get(pushed.sid).stage_state["pr_number"] == 7
    assert pushed.opened == [None, 1]


def test_pushed_branch_with_old_text_gets_a_new_branch(shared, pushed, stages_on, monkeypatch):
    """The way out of a reject: edit and reprocess; the pushed branch stays."""
    monkeypatch.setattr(
        "runners.github.providers.factory.get_provider", lambda *_a: pushed.provider
    )
    first = shared.get(pushed.sid).stage_state["source_branch"]
    _reject(shared, pushed.sid)
    shared.update_plan(pushed.sid, description="A different refund plan")
    _run_now(shared, pushed.sid)
    assert stages_on(shared) == [pushed.sid]
    state = shared.get(pushed.sid).stage_state
    assert state["pr_number"] == 7
    assert state["source_branch"] == f"{first}-{'c' * 8}"
    assert pushed.opened == [None, 1]


def test_superseded_recovery_opens_no_pr(shared, store, url, pushed):
    async def no_pr(*_a):
        _take_over(store, url, pushed.sid)  # while the lookup was slow
        return []

    pushed.provider.fetch_prs.side_effect = no_pr
    with pytest.raises(StaleSessionError):
        shared.bootstrap_issue_stage(pushed.sid, provider=pushed.provider)
    assert pushed.opened == [None]


def test_superseded_setup_leaves_a_finished_replacement_alone(shared, store, url, monkeypatch):
    """Its own run fails after another run took the row and ended."""
    sid = _staged(shared)
    real = shared._decompose

    def replaced(*_a, **_kw):
        monkeypatch.setattr(shared, "_decompose", real)
        _take_over(store, url, sid)
        store.heartbeat(sid, ttl_seconds=-1)
        store.reclaim_expired()
        other = threading.Thread(target=_run_now, args=(shared, sid))
        other.start()
        other.join()
        assert shared.get(sid).status == "processed"
        raise RuntimeError("late failure")

    monkeypatch.setattr(shared, "_decompose", replaced)
    with pytest.raises(StaleSessionError):
        _boot(shared, sid)
    session = shared.get(sid)
    assert (session.status, session.bootstrap_owed) == ("processed", True)
