"""A stop ends the planning run and fences everything it writes afterwards (CFactory #584).

Real :class:`JobStateStore` and :class:`PlanSessionStore` on SQLite (the fixtures
of the row-writes tests).
"""

# ruff: noqa: F811, I001 - shared fixtures; server.jobstore needs the path they set
from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from plan.service import (
    EmitInProgressError,
    PlanService,
    SessionFinalError,
    StaleSessionError,
    StatusMismatchError,
)
from tests.test_plan_discard_expected_status import _discard as _route_discard
from tests.test_plan_row_writes_during_run import (  # noqa: F401 - fixtures
    _PLAN,
    _approve,
    _processed,
    _reject,
    store,
    url,
)

from server import tenancy
from server.jobstore import JobStateStore, PlanSessionStore, SlotDenied
from server.routes import plan_pipeline as pp
from server.routes import project_authz
from server.services import project_paths


@pytest.fixture
def sessions(url):
    session_store = PlanSessionStore(database_url=url)
    yield session_store
    session_store.close()


@pytest.fixture
def svc(store, sessions, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return PlanService(persist=False, job_store=store, session_store=sessions)


def _stop(svc: PlanService, sid: str):
    return svc.discard(sid, actor="cfactory", reason="stopped", stop_run=True)


def _new(svc: PlanService) -> str:
    return svc.ingest_text(_PLAN, title="Refund API").session_id


class _Run:
    """A processing run parked inside the review runner."""

    def __init__(self, svc: PlanService, sid: str) -> None:
        self.entered, self.finish = threading.Event(), threading.Event()
        self.raised: BaseException | None = None

        def runner(_plan, _epic):
            self.entered.set()
            assert self.finish.wait(timeout=20)
            return []

        def go() -> None:
            try:
                asyncio.run(svc.process_async(sid, external_runner=runner))
            except BaseException as exc:  # noqa: BLE001 - asserted by the test
                self.raised = exc

        self.thread = threading.Thread(target=go)
        self.thread.start()
        assert self.entered.wait(20)

    def end(self) -> BaseException | None:
        self.finish.set()
        self.thread.join(20)
        assert not self.thread.is_alive()
        return self.raised


# ── the job store ────────────────────────────────────────────────────────────


def _granted(store) -> str:
    store.mirror_unless_running("s1", service_status="ingested")
    return store.try_start("s1")["admission"]["started_at"]


def test_take_over_moves_the_grant_to_a_hold(store):
    first = _granted(store)
    assert store.take_over_run("s1", "another stamp") is None
    held = store.take_over_run("s1", first)
    assert held and held != first
    row = store.get("s1")
    assert row["lifecycle_state"] == "running"
    assert row["admission"]["hold"] == row["admission"]["started_at"] == held
    assert store.heartbeat("s1", holder=first) is False
    assert store.mirror_unless_running("s1", service_status="processed", holder=first) is False
    assert store.take_over_run("s1", held) is None  # a hold is not a run


def test_take_over_needs_a_running_row(store):
    stamp = _granted(store)
    assert store.mirror_unless_running("s1", service_status="processed", holder=stamp)
    assert store.take_over_run("s1", stamp) is None
    assert store.take_over_run("missing", stamp) is None


# ── the stop ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("processed_before", [False, True], ids=["first run", "re-process"])
def test_stop_during_a_run(svc, store, sessions, processed_before):
    sid = _processed(svc) if processed_before else _new(svc)
    run = _Run(svc, sid)

    stopped = _stop(svc, sid)

    assert stopped.status == "discarded"
    assert store.get(sid)["lifecycle_state"] == "failed"
    assert store.in_flight_count() == 0  # the slot is free while the thread still runs
    written = sessions.get(sid)
    row = store.get(sid)
    assert isinstance(run.end(), StaleSessionError)
    assert sessions.get(sid) == written
    assert store.get(sid)["service_status"] == row["service_status"] == "discarded"
    for act in (_approve, _reject):
        with pytest.raises(SessionFinalError):
            act(svc, sid)
    with pytest.raises(SessionFinalError):
        svc.emit(sid, repo="o/r", dry_run=True)


def test_the_old_run_writes_right_after_the_take_over(svc, store, monkeypatch):
    sid = _processed(svc)
    run = _Run(svc, sid)
    real = store.take_over_run

    def take_then_let_the_run_write(*args):
        held = real(*args)
        assert isinstance(run.end(), StaleSessionError)
        return held

    monkeypatch.setattr(store, "take_over_run", take_then_let_the_run_write)

    assert _stop(svc, sid).status == "discarded"
    assert svc.get(sid).status == "discarded"
    assert store.get(sid)["service_status"] == "discarded"


def test_the_run_ends_between_the_read_and_the_take_over(svc, store, monkeypatch):
    sid = _new(svc)
    run = _Run(svc, sid)
    real = store.take_over_run

    def end_first(*args):
        assert run.end() is None
        return real(*args)

    monkeypatch.setattr(store, "take_over_run", end_first)

    stopped = _stop(svc, sid)
    assert stopped.status == "discarded"
    assert stopped.discard["from_status"] == "processed"


def test_the_run_is_replaced_between_the_read_and_the_take_over(svc, store, monkeypatch):
    sid = _new(svc)
    run = _Run(svc, sid)
    real = store.take_over_run
    later: list[_Run] = []

    def replace_first(*args):
        assert run.end() is None
        later.append(_Run(svc, sid))
        return real(*args)

    monkeypatch.setattr(store, "take_over_run", replace_first)

    with pytest.raises(EmitInProgressError):
        _stop(svc, sid)
    assert later[0].end() is None  # the other run was not touched
    assert svc.get(sid).status == "processed"


def test_a_run_waiting_for_a_slot_never_starts(url, sessions, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    one_slot = JobStateStore(database_url=url, max_concurrent=1)
    svc = PlanService(persist=False, job_store=one_slot, session_store=sessions)
    sid = _new(svc)
    one_slot.mirror_unless_running("other", service_status="ingested")
    other = one_slot.try_start("other")["admission"]["started_at"]
    waiting, calls, raised = threading.Event(), [], []
    real = one_slot.try_start

    def asked(job_id, **kwargs):
        try:
            return real(job_id, **kwargs)
        except SlotDenied:
            waiting.set()
            raise

    monkeypatch.setattr(one_slot, "try_start", asked)

    def go() -> None:
        try:
            asyncio.run(svc.process_async(sid, external_runner=lambda *_a: calls.append(1) or []))
        except SessionFinalError as exc:
            raised.append(exc)

    run = threading.Thread(target=go)
    run.start()
    assert waiting.wait(20)

    assert _stop(svc, sid).status == "discarded"
    one_slot.mirror_unless_running("other", service_status="processed", holder=other)
    run.join(20)

    assert raised and not calls
    assert svc.get(sid).status == "discarded"
    assert one_slot.in_flight_count() == 0
    one_slot.close()


@pytest.mark.parametrize("status", ["approved", "emitted"])
def test_an_accepted_plan_is_refused_and_no_run_is_ended(svc, store, monkeypatch, status):
    sid = _processed(svc)
    session = svc.get(sid)
    session.status = status
    svc._save(session)
    monkeypatch.setattr(store, "take_over_run", lambda *_a: pytest.fail("a run was ended"))

    with pytest.raises(StatusMismatchError) as err:
        _stop(svc, sid)

    assert (err.value.status, err.value.expected) == (status, "not approved")
    assert svc.get(sid).status == status


def test_an_approval_that_lands_before_the_hold_is_kept(svc, monkeypatch):
    sid = _processed(svc)
    real = svc._holding_row

    def approve_first(session, **kwargs):
        monkeypatch.setattr(svc, "_holding_row", real)
        _approve(svc, sid)
        return real(session, **kwargs)

    monkeypatch.setattr(svc, "_holding_row", approve_first)
    with pytest.raises(StatusMismatchError):
        _stop(svc, sid)
    assert svc.get(sid).status == "approved"


def test_a_plan_approved_and_re_run_between_the_two_reads_is_left_alone(svc, store, monkeypatch):
    sid = _new(svc)
    run = _Run(svc, sid)
    later: list[_Run] = []
    done = threading.Event()

    def after_the_first_read(real):
        def read(*args):
            got = real(*args)
            if not done.is_set():
                done.set()
                assert run.end() is None
                _approve(svc, sid)
                later.append(_Run(svc, sid))
            return got

        return read

    # Whichever the stop reads first, the job row or the session.
    monkeypatch.setattr(store, "get", after_the_first_read(store.get))
    monkeypatch.setattr(svc, "get", after_the_first_read(svc.get))

    with pytest.raises(StatusMismatchError):
        _stop(svc, sid)

    assert later[0].end() is None  # the re-run kept its grant


def test_an_unreadable_status_ends_no_run(svc, store, sessions, monkeypatch):
    sid = _processed(svc)
    stopping = PlanService(persist=False, job_store=store, session_store=sessions)
    stopping.get(sid)  # this replica holds the plan as processed
    _approve(svc, sid)
    run = _Run(svc, sid)
    grant = store.get(sid)["admission"]
    real = sessions.get

    def fail_once(_session_id):
        monkeypatch.setattr(sessions, "get", real)
        raise RuntimeError("store down")

    monkeypatch.setattr(sessions, "get", fail_once)

    with pytest.raises(EmitInProgressError, match="cannot confirm"):
        _stop(stopping, sid)

    assert store.get(sid)["admission"] == grant
    assert run.end() is None


def test_stopping_twice_changes_nothing(svc):
    sid = _new(svc)
    run = _Run(svc, sid)
    first = _stop(svc, sid).discard
    run.end()

    assert _stop(svc, sid).discard == first


def test_a_persons_hold_is_not_taken_over(svc, store):
    sid = _processed(svc)
    with svc._holding_row(svc.get(sid)):
        stamp = store.get(sid)["admission"]["started_at"]
        other = PlanService(persist=False, job_store=store, session_store=svc._session_store)
        # A plain thread: another request does not share the holder's context.
        with ThreadPoolExecutor(1) as pool, pytest.raises(EmitInProgressError):
            pool.submit(_stop, other, sid).result(20)
        assert store.get(sid)["admission"]["started_at"] == stamp
    assert svc.get(sid).status == "processed"


@pytest.mark.parametrize("job_store", [True, False], ids=["job store only", "no store"])
def test_without_both_stores_a_stop_during_a_run_is_refused(store, monkeypatch, job_store):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    svc = PlanService(persist=False, job_store=store if job_store else None)
    sid = _new(svc)
    run = _Run(svc, sid)

    with pytest.raises(EmitInProgressError):
        _stop(svc, sid)

    assert run.end() is None
    assert svc.get(sid).status == "processed"
    assert _stop(svc, sid).status == "discarded"  # once idle, today's discard


@pytest.mark.parametrize("delete", [False, True], ids=["kept", "deleted"])
def test_a_late_save_leaves_the_disk_copy_as_the_stop_left_it(
    store, sessions, monkeypatch, tmp_path, delete
):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    svc = PlanService(persist=True, store_dir=tmp_path, job_store=store, session_store=sessions)
    sid = _new(svc)
    saved, go_on = threading.Event(), threading.Event()
    real = svc._mirror

    def pause_after_the_upsert(session):
        if session.status == "processed" and not saved.is_set():
            saved.set()
            assert go_on.wait(timeout=20)
        real(session)

    monkeypatch.setattr(svc, "_mirror", pause_after_the_upsert)
    run = threading.Thread(
        target=lambda: asyncio.run(svc.process_async(sid, external_runner=lambda _p, _e: []))
    )
    run.start()
    assert saved.wait(20)

    _stop(svc, sid)
    if delete:
        svc.delete_session(sid, actor="olaf")
    go_on.set()
    run.join(20)

    copy = tmp_path / f"{sid}.json"
    if delete:
        assert not copy.exists()
    else:
        assert json.loads(copy.read_text())["status"] == "discarded"


def test_a_deleted_plans_id_can_be_persisted_again(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def boot() -> PlanService:
        return PlanService(persist=True, store_dir=tmp_path)

    first = boot()
    gone, sid = _new(first), _new(first)
    first.discard(gone, actor="olaf", reason="probe")
    first.delete_session(gone, actor="olaf")

    again = boot()  # one file left, so its next id is the one just freed by this delete
    again.discard(sid, actor="olaf", reason="probe")
    again.delete_session(sid, actor="olaf")
    assert _new(again) == sid

    assert boot().get(sid).status == "ingested"


def test_the_database_wins_over_a_stale_disk_copy(sessions, monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    first = PlanService(persist=True, store_dir=tmp_path, session_store=sessions)
    sid = _new(first)
    stale = (tmp_path / f"{sid}.json").read_text()
    first.discard(sid, actor="olaf", reason="probe")
    (tmp_path / f"{sid}.json").write_text(stale)  # another writer got there last

    rebooted = PlanService(persist=True, store_dir=tmp_path, session_store=sessions)

    assert rebooted.get(sid).status == "discarded"
    listed, _complete = rebooted._list_sessions()
    assert [s.status for s in listed if s.session_id == sid] == ["discarded"]


# ── the route ────────────────────────────────────────────────────────────────


def test_the_route_stops_a_running_plan(svc, monkeypatch):
    sid = _new(svc)
    run = _Run(svc, sid)

    assert _route_discard(monkeypatch, svc, sid, stop_run=True)["status"] == "discarded"
    run.end()


def test_a_caller_outside_the_project_cannot_stop_its_plan(svc, store, monkeypatch):
    sid = _new(svc)
    session = svc.get(sid)
    session.project_id = "p1"
    svc._save(session)
    run = _Run(svc, sid)
    grant = store.get(sid)["admission"]
    denied: list[str] = []

    async def audit(*_args, **_kw):
        denied.append("project")

    monkeypatch.setattr(pp, "SERVICE", svc)
    monkeypatch.setattr(project_paths, "load_projects", lambda: {"p1": {"org_id": "o1"}})
    monkeypatch.setattr(project_authz, "_auth_disabled", lambda: False)
    monkeypatch.setattr(project_authz, "_audit_denial", audit)
    no_membership = SimpleNamespace(scalar_one_or_none=lambda: None)
    db = SimpleNamespace(
        execute=AsyncMock(return_value=no_membership), rollback=AsyncMock(), close=AsyncMock()
    )
    request = SimpleNamespace(headers={}, state=SimpleNamespace(user={"id": "outsider"}))
    body = pp.DiscardBody(actor="cfactory", reason="stopped", stop_run=True)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(pp.discard(sid, body, request, db))

    assert caught.value.status_code == 404
    assert denied == ["project"]
    assert store.get(sid)["admission"] == grant
    assert run.end() is None


def test_the_route_refuses_both_preconditions(svc, monkeypatch):
    sid = _new(svc)
    with pytest.raises(ValidationError):
        _route_discard(monkeypatch, svc, sid, stop_run=True, expected_status="ingested")
    assert svc.get(sid).status == "ingested"


def test_the_route_names_the_status_of_an_accepted_plan(svc, monkeypatch):
    sid = _processed(svc)
    _approve(svc, sid)
    with pytest.raises(Exception) as err:
        _route_discard(monkeypatch, svc, sid, stop_run=True)
    assert err.value.status_code == 409
    assert err.value.detail["code"] == "status_mismatch"
    assert err.value.detail["status"] == "approved"


def test_another_tenant_cannot_stop_a_plan(svc, monkeypatch):
    sid = svc.ingest_text(_PLAN, title="Refund API", tenant_id="acme").session_id
    monkeypatch.setattr(pp, "SERVICE", svc)
    monkeypatch.setattr(pp, "multi_tenant_enabled", lambda: True)
    monkeypatch.setattr(tenancy, "multi_tenant_enabled", lambda: True)
    request = SimpleNamespace(
        headers={"X-Tenant-Id": "intruder"},
        state=SimpleNamespace(user={"id": "tenant-test", "is_service": True}),
    )
    body = pp.DiscardBody(actor="cfactory", reason="stopped", stop_run=True)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(pp.discard(sid, body, request, None))

    assert caught.value.status_code == 404
    assert svc.get(sid).status == "ingested"
