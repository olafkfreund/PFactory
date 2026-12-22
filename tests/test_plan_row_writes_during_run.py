"""Only the granted run may move a ``running`` job row (#1223).

Real :class:`JobStateStore`: SQLite, or the throwaway PostgreSQL database named by
``ROW_WRITES_TEST_DB_URL`` (its ``job_states`` table is dropped; not for CI's shared one).
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from plan.decompose.models import ChildIssue
from plan.service import EmitInProgressError, PlanService, PlanServiceError
from plan.stage_policy import StageJobState

from tests.test_emit_resumable import _Gh

pytest.importorskip("sqlalchemy")
_WEB = Path(__file__).resolve().parents[1] / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.append(str(_WEB))

from server.jobstore import JobStateStore, PlanSessionStore  # noqa: E402
from server.jobstore.models import JobState  # noqa: E402
from server.jobstore.plan_session_models import PlanSessionCounter, PlanSessionRow  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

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
