"""A write the shared session store did not take is never answered as success (#1246)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from plan import service, stage_machine as sm, stage_policy
from plan.service import PlanService, PlanServiceError
from tests.conftest import persist
from tests.fake_session_store import FakeSessionStore
from tests.test_emit_resumable import _Gh
from tests.test_ingest_approved import _ready_artifacts
from tests.test_plan_row_writes_during_run import (
    _PLAN,
    _handoff_pending,
    _processed,
    _stage_provider,
    _stage_state,
    shared,
    store,
    url,
)

__all__ = ["shared", "store", "url"]  # fixtures, used by name

_Lost = getattr(service, "SessionStoreError", None) or type("_Missing", (Exception,), {})


def _unreadable(*_a, **_kw):
    raise ConnectionError("db down")


def _owed_setup(svc: PlanService) -> tuple[AsyncMock, str]:
    provider = AsyncMock()
    provider.get_default_branch.return_value = "main"
    sid = svc.ingest_text(
        _PLAN, title="Refund API", repo="o/r", origin_issue_number=1, issue_stage_requested=True
    ).session_id
    return provider, sid


class _Flaky(FakeSessionStore):
    """``down``: every write fails. ``fail``: that many writes fail, then it recovers."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False
        self.fail = 0

    def upsert(self, *args, **kwargs):
        if self.down or self.fail:
            self.fail = max(0, self.fail - 1)
            raise ConnectionError("db down")
        return super().upsert(*args, **kwargs)


@pytest.fixture
def db(monkeypatch) -> _Flaky:
    monkeypatch.delenv("DATABASE_URL", raising=False)  # CI sets it: no job store here
    monkeypatch.setattr(service, "_SAVE_RETRY_DELAYS", (0, 0), raising=False)
    return _Flaky()


@pytest.fixture
def svc(db) -> PlanService:
    return PlanService(persist=False, session_store=db)


def test_the_error_is_not_one_a_route_maps_to_4xx():
    assert _Lost.__module__ == "plan.service"
    assert not issubclass(_Lost, (PlanServiceError, RuntimeError, ValueError))


def test_a_failed_ingest_is_an_error_and_leaves_nothing(svc, db):
    db.down = True
    with pytest.raises(_Lost):
        svc.ingest_text(_PLAN, title="Refund API")
    assert (db.rows, svc._sessions) == ({}, {})


@pytest.mark.parametrize("reads_fail", [False, True])
def test_a_refused_approve_shows_nowhere(svc, db, monkeypatch, reads_fail):
    sid = _processed(svc)
    db.down = True
    with pytest.raises(_Lost):
        svc.approve(sid, approver="a")
    if reads_fail:  # this replica then serves its cache
        monkeypatch.setattr(db, "get", lambda _sid: (_ for _ in ()).throw(ConnectionError()))
    assert svc.get(sid).status == "processed"
    assert not svc.get(sid).review.human_approval.approved


def test_a_run_whose_result_is_lost_is_not_recorded_as_a_failed_plan(svc, db):
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    db.fail = 1
    with pytest.raises(_Lost):
        svc.process(sid)
    assert svc.get(sid).status == "ingested"


def test_an_approved_ingest_whose_result_is_lost_stays_ingested_and_retries(svc, db, monkeypatch):
    monkeypatch.setattr(PlanService, "_reconnoiter", lambda _self, _session, plan: plan)
    real, blips = db.upsert, [1]

    def upsert(*args, **kwargs):
        if '"submission_id":"' in kwargs["payload"] and blips:
            blips.pop()
            raise ConnectionError("db down")
        return real(*args, **kwargs)

    db.upsert = upsert

    def ingest():
        return svc.ingest_approved(
            _ready_artifacts(),
            provider="github",
            repo="o/r",
            base_ref="main",
            project_id="p1",
            external_runner=lambda _p, _e: [],
        )

    with pytest.raises(_Lost):
        ingest()
    # The pre-review record stays (the stale sweep takes it); it is not "failed".
    assert [(s.status, s.process_error) for s in svc._all_sessions()] == [("ingested", None)]
    ingest()
    assert sorted(s.status for s in svc._all_sessions()) == ["ingested", "processed"]


def test_a_live_emit_goes_on_and_names_what_it_could_not_store(svc, db):
    sid = _processed(svc)
    svc.approve(sid, approver="a")
    gh = _Gh()
    real = gh.create_issue

    def create(*args):
        db.down = True  # from the first issue on, nothing can be stored
        return real(*args)

    gh.create_issue = create
    with pytest.raises(_Lost, match=r"epic #101, #102") as lost:
        svc.emit(sid, repo="o/r", dry_run=False, gh=gh)
    assert len(gh.titles) == 1 + len(svc.get(sid).epic.children)  # not stopped half way
    assert f"#{100 + len(gh.titles)}" in str(lost.value)


def test_a_blip_on_the_last_emit_write_is_retried_away(svc, db):
    sid = _processed(svc)
    svc.approve(sid, approver="a")
    real, blips = db.upsert, [1]

    def upsert(*args, **kwargs):
        if json.loads(kwargs["payload"])["status"] == "emitted" and blips:
            blips.pop()
            raise ConnectionError("db down")
        return real(*args, **kwargs)

    db.upsert = upsert
    done = svc.emit(sid, repo="o/r", dry_run=False, gh=_Gh())
    stored = PlanService(persist=False, session_store=db).get(sid)
    assert not blips
    assert (done.status, stored.status, stored.emitted_issue_number) == ("emitted", "emitted", 101)


def test_a_retried_write_is_what_this_replica_then_serves(svc, db, monkeypatch):
    sid = _processed(svc)
    session = svc.get(sid)
    session.emitted_issue_number = 101
    db.fail = 1
    svc._save_after_effect(session, "issue #101")
    monkeypatch.setattr(db, "get", _unreadable)  # this replica now serves its cache
    assert svc.get(sid).emitted_issue_number == 101


@pytest.mark.parametrize("fails_at", ["before_push", "after_push", "after_pr"])
def test_stage_setup_pushes_nothing_unrecorded_and_names_the_pr(svc, db, monkeypatch, fails_at):
    pushed: list[int] = []

    async def bootstrap(state, _provider, _session, *, before_push, after_push):
        db.down = fails_at == "before_push"
        before_push("c" * 40)
        pushed.append(1)
        db.down = fails_at == "after_push"
        after_push("2026-12-23T00:00:00+00:00")
        db.down = True
        state.pr_number = 7
        return state

    monkeypatch.setattr(sm, "bootstrap_intent_pr", bootstrap)
    monkeypatch.setattr(sm, "load_stage_policy", lambda *_a: SimpleNamespace(base_sha="a" * 40))
    provider, sid = _owed_setup(svc)

    with pytest.raises(_Lost, match=None if fails_at == "before_push" else r"PR #7"):
        svc.bootstrap_issue_stage(sid, provider=provider)

    assert pushed == ([] if fails_at == "before_push" else [1])


@pytest.mark.parametrize(
    "action",
    [lambda s, sid: s.update_plan(sid, title="Other"), lambda s, sid: s.approve(sid, approver="a")],
    ids=["edit", "approve"],
)
def test_a_refused_change_leaves_the_job_row(shared, store, monkeypatch, action):
    sid = _processed(shared)
    before = store.get(sid)["lifecycle_state"]
    monkeypatch.setattr(shared._session_store, "upsert", _unreadable)
    with pytest.raises(_Lost):
        action(shared, sid)
    assert store.get(sid)["lifecycle_state"] == before
    assert shared.get(sid).plan.title == "Refund API"


def test_a_refused_edit_of_a_disk_copy_leaves_the_job_row(shared, store, monkeypatch):
    sid = _processed(shared)
    before = store.get(sid)["lifecycle_state"]
    copy = shared._sessions[sid]
    copy._store_version, copy._store_raw = None, None  # as loaded from the disk mirror
    monkeypatch.setattr(shared._session_store, "get", _unreadable)
    monkeypatch.setattr(shared._session_store, "upsert", _unreadable)
    with pytest.raises(_Lost):
        shared.update_plan(sid, title="Other")
    assert store.get(sid)["lifecycle_state"] == before


@pytest.mark.parametrize(
    "action",
    [
        lambda s, sid: s.discard(sid, actor="a", reason="r"),
        lambda s, sid: s.reject(sid, approver="a", feedback="f"),
        lambda s, sid: s.approve(sid, approver="a"),
    ],
    ids=["discard", "reject", "approve"],
)
def test_a_refused_decision_on_a_disk_copy_leaves_the_job_row(shared, store, monkeypatch, action):
    sid = _processed(shared)
    before = store.get(sid)["lifecycle_state"]
    copy = shared._sessions[sid]
    copy._store_version, copy._store_raw = None, None  # as loaded from the disk mirror
    monkeypatch.setattr(shared._session_store, "get", _unreadable)
    monkeypatch.setattr(shared._session_store, "upsert", _unreadable)
    with pytest.raises(_Lost):
        action(shared, sid)
    assert store.get(sid)["lifecycle_state"] == before


def test_a_handoff_that_cannot_be_stored_still_comments_and_names_the_task(shared, monkeypatch):
    monkeypatch.setattr(service, "_SAVE_RETRY_DELAYS", (0, 0), raising=False)
    monkeypatch.setenv("AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY", "test-key")
    sid = _handoff_pending(shared)
    sessions = shared._session_store

    def post(*_a, **_kw):
        def down(*_a, **_kw):
            raise ConnectionError("db down")

        monkeypatch.setattr(sessions, "upsert", down)
        return {"taskId": "t-1"}

    monkeypatch.setattr("plan.emit.http_transport._UrllibHttp", lambda: SimpleNamespace(post=post))
    provider = _stage_provider()

    with pytest.raises(_Lost, match="t-1"):
        shared.poll_issue_stage(sid, provider=provider)

    assert provider.add_comment.await_count == 1


def test_a_refused_write_on_a_disk_copy_is_not_served(svc, db, monkeypatch):
    sid = _processed(svc)
    copy = svc._sessions[sid]
    copy._store_version, copy._store_raw = None, None  # as loaded from the disk mirror
    monkeypatch.setattr(db, "get", _unreadable)
    db.down = True
    with pytest.raises(_Lost):
        svc.approve(sid, approver="a")
    assert sid not in svc._sessions


def test_a_setup_whose_first_record_is_lost_stays_owed(svc, db, monkeypatch):
    monkeypatch.setattr(sm, "load_stage_policy", lambda *_a: SimpleNamespace(base_sha="a" * 40))
    provider, sid = _owed_setup(svc)
    db.fail = 1
    with pytest.raises(_Lost):
        svc.bootstrap_issue_stage(sid, provider=provider)
    assert PlanService(persist=False, session_store=db).get(sid).bootstrap_owed


@pytest.mark.parametrize("path", ["recovery", "advance"])
@pytest.mark.parametrize("fails_at", ["before_push", "after_push", "after_advance"])
def test_a_stage_push_is_recorded_first_and_named_after(svc, db, monkeypatch, path, fails_at):
    pushed: list[int] = []

    async def advance(state, _provider, _session, *, before_push, after_push, **_kw):
        db.down = fails_at == "before_push"
        before_push("c" * 40)
        pushed.append(1)
        db.down = fails_at == "after_push"
        after_push("2026-12-23T00:00:00+00:00")
        db.down = True
        return state

    async def approval(*_a):
        return SimpleNamespace(stage="intent")

    monkeypatch.setattr(sm, "advance_stage_on_pr", advance)
    monkeypatch.setattr(sm, "load_stage_policy", lambda *_a: SimpleNamespace(verify_lanes=[]))
    monkeypatch.setattr(stage_policy, "verify_bound_approval", approval)
    sid = _processed(svc)
    session = svc.get(sid)
    session.stage_state = _stage_state(
        head_sha="a" * 40,
        stage_status="advance_pending" if path == "recovery" else "draft",
        current_stage="intent",
    )
    persist(svc, session)
    provider = _stage_provider()
    provider.fetch_pr_comments.return_value = ["/approve intent"]

    with pytest.raises(_Lost, match=None if fails_at == "before_push" else r"push to .*PR #2"):
        svc.poll_issue_stage(sid, provider=provider)

    assert pushed == ([] if fails_at == "before_push" else [1])


def test_a_handoff_of_unknown_outcome_that_cannot_be_stored_still_comments(svc, db, monkeypatch):
    sid = _processed(svc)
    session = svc.get(sid)
    state = sm.StageJobState("default", "github", "o/r", 1, current_stage="approved")

    def unknown(_sid, **_kw):
        db.down = True
        session.contract_result = {"ok": False, "outcome": "unknown"}
        return session

    monkeypatch.setattr(svc, "_emit_contract", unknown)
    provider = AsyncMock()
    with asyncio.Runner() as runner, pytest.raises(_Lost, match="outcome unknown"):
        svc._finish_stage_handoff(sid, session, state, provider, runner)
    assert provider.add_comment.await_count == 1


def test_a_contract_emit_that_cannot_be_stored_names_the_task(svc, db):
    sid = _processed(svc)
    svc.approve(sid, approver="a")

    def post(*_a, **_kw):
        db.down = True
        return {"taskId": "t-9"}

    with pytest.raises(_Lost, match="t-9"):
        svc.emit_contract(sid, repo="o/r", http=SimpleNamespace(post=post), key="k", dry_run=False)


def test_the_stale_sweep_goes_on_past_a_lost_discard(svc, db):
    svc.ingest_text(_PLAN, title="Refund API")
    db.down = True
    assert svc.discard_stale_ingested(-1) == []


def test_the_app_answers_503(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from server.main import create_app  # noqa: PLC0415

    handler = create_app().exception_handlers[_Lost]
    response = asyncio.run(handler(None, _Lost("the plan could not be saved; retry")))
    assert response.status_code == 503


def test_the_contract_tool_says_that_a_retry_can_work(monkeypatch):
    from server.routes import mcp_rpc  # noqa: PLC0415

    def emit_contract(*_a, **_kw):
        raise _Lost("the plan could not be saved; retry")

    session = SimpleNamespace(session_id="PLAN-1", contract_result=None, epic=object())
    monkeypatch.setattr(mcp_rpc, "_resolve_session", lambda _args: session)
    fake = SimpleNamespace(emit_contract=emit_contract)
    monkeypatch.setattr(service, "SERVICE", fake, raising=False)
    with pytest.raises(mcp_rpc._ToolError, match="retry"):
        mcp_rpc._tool_get_task_contract({})


def test_an_intake_waits_between_tries_for_a_claim(svc, db, monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(service.time, "sleep", waits.append)
    monkeypatch.setattr(db, "acquire_emit_lease", lambda *_a, **_kw: False)
    with pytest.raises(service.EmitInProgressError):
        svc.ingest_from_issue(_PLAN, title="Refund API", repo="o/r", issue_number=1)
    assert len(waits) == 39 and min(waits) > 0
