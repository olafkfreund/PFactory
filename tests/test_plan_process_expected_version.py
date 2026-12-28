"""New text for a plan goes in only over the version the caller read (#1316).

A caller reads a session, then sends changed text. An approval, emit or edit that
lands between the two must win, also while the run waits to be admitted.
"""

# ruff: noqa: F811 - the fixtures are imported from the row-writes tests
from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path

import pytest

_WEB = Path(__file__).parent.parent / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.insert(0, str(_WEB))

pytest.importorskip("fastapi")

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from plan import service as plan_service  # noqa: E402
from plan.ingest.channels import ingest_text  # noqa: E402
from plan.service import EmitInProgressError, PlanService  # noqa: E402
from server.jobstore import PlanSessionStore  # noqa: E402
from server.routes import plan_pipeline as pp  # noqa: E402
from tests.test_plan_row_writes_during_run import (  # noqa: E402, F401
    _approve,
    _discard,
    _processed,
    _setup,
    store,
    svc,
    url,
)

_NEW = """# Refund API
Add a partial refund endpoint to the payments microservice.
## Acceptance Criteria
- User can request a partial refund through the API
- The endpoint requires a valid JWT
"""
_OTHER = _NEW.replace("partial", "delayed")
_GHERKIN = """{}Feature: Refund API
  Scenario: Refund
    Given a paid order
    When the user requests a refund
    Then the refund is written to the audit log
"""


@pytest.fixture(autouse=True)
def route(svc, monkeypatch):
    monkeypatch.setattr(pp, "SERVICE", svc)

    async def _allow(*_a):
        return None

    monkeypatch.setattr(pp, "_guard_session", _allow)


def _version(sid: str) -> str:
    return pp._session_dict(pp.SERVICE.get(sid))["plan_version"]


async def _send(sid: str, version: str, text: str = _NEW) -> dict:
    body = pp.PlanUpdateBody(text=text, expected_version=version)
    return await pp.process(sid, None, None, body)


def _revise(sid: str, version: str, text: str = _NEW) -> dict:
    return asyncio.run(_send(sid, version, text))


def _refused(sid: str, version: str, text: str = _NEW, code: int = 409) -> object:
    with pytest.raises(HTTPException) as err:
        _revise(sid, version, text)
    assert err.value.status_code == code, err.value.detail
    return err.value.detail


def _texts(session) -> tuple:
    plan = session.plan
    return plan.description, [(c.id, c.text) for c in plan.criteria], plan.raw_text


# ── a match ────────────────────────────────────────────────────────────


def test_the_whole_text_is_replaced_and_planned_again(svc, store):
    sid = _processed(svc)
    before = svc.get(sid).model_copy(deep=True)
    version = _version(sid)

    out = _revise(sid, version)

    after = svc.get(sid)
    wanted = ingest_text(_NEW, source_channel="portal", title="Refund API")
    assert _texts(after) == (
        wanted.description,
        [(c.id, c.text) for c in wanted.criteria],
        _NEW,
    )
    assert out["status"] == after.status == "processed"
    assert out["plan_version"] == _version(sid) != version
    assert not after.review.human_approval.approved
    assert store.get(sid)["service_status"] == "processed"
    for name in ("title", "source_channel", "content_trust", "plan_id"):
        assert getattr(after.plan, name) == getattr(before.plan, name)
    assert after.repo == before.repo


def test_an_approved_plan_read_as_approved_loses_its_approval(svc):
    sid = _processed(svc)
    _approve(svc, sid)
    _revise(sid, _version(sid))
    after = svc.get(sid)
    assert after.status == "processed"
    assert not after.review.human_approval.approved


# ── the version ────────────────────────────────────────────────────────


def test_the_version_survives_a_reload_and_is_the_same_on_another_replica(svc, store, url):
    sid = _processed(svc)
    session = svc.get(sid)
    copy = type(session).model_validate_json(session.model_dump_json())
    assert pp._session_dict(copy)["plan_version"] == _version(sid)
    if svc._session_store is not None:
        sessions = PlanSessionStore(database_url=url)
        try:
            other = PlanService(persist=False, job_store=store, session_store=sessions)
            assert pp._session_dict(other.get(sid))["plan_version"] == _version(sid)
        finally:
            sessions.close()


def test_the_version_is_never_newer_than_the_text_beside_it(svc, monkeypatch):
    """An approval that lands while the answer is made must not get its version sent."""
    session = svc.get(_processed(svc))
    before = pp.plan_version(session)
    real = type(session).model_dump

    def dump(self, *args, **kwargs):
        data = real(self, *args, **kwargs)
        if self is session:
            session.status = "approved"
        return data

    monkeypatch.setattr(type(session), "model_dump", dump)
    assert pp._session_dict(session)["plan_version"] == before


def test_a_line_break_in_a_criterion_is_not_a_second_criterion(svc):
    session = svc.get(_processed(svc))
    one = session.plan.criteria[0]
    session.plan.criteria = [one.model_copy(update={"id": "AC1", "text": "First\nAC2:Second"})]
    joined = pp.plan_version(session)
    session.plan.criteria = [
        one.model_copy(update={"id": "AC1", "text": "First"}),
        one.model_copy(update={"id": "AC2", "text": "Second"}),
    ]
    assert pp.plan_version(session) != joined


def test_the_source_format_follows_the_new_text(svc):
    sid = _processed(svc)
    before = svc.get(sid).plan.source_format
    _revise(sid, _version(sid), _GHERKIN.format(""))
    fresh = svc.ingest_text(_GHERKIN.format(""), title="Refund API").plan.source_format
    assert svc.get(sid).plan.source_format == fresh != before


async def test_the_new_text_is_parsed_off_the_event_loop(svc, monkeypatch):
    sid = _processed(svc)
    real, threads = plan_service._parse_revision, []

    def parse(*args):
        threads.append(threading.current_thread())
        return real(*args)

    monkeypatch.setattr(plan_service, "_parse_revision", parse)
    await _send(sid, _version(sid))
    assert threads and threading.main_thread() not in threads


def test_a_comment_only_in_the_original_text_changes_the_version(svc):
    seen = set()
    for comment in ("", "# mind the audit log\n"):
        plan = ingest_text(_GHERKIN.format(comment), source_channel="portal", title="R")
        sid = _processed(svc)
        session = svc.get(sid)
        plan = plan.model_copy(update={"plan_id": "p", "target_kind": session.plan.target_kind})
        seen.add(
            (
                plan.compute_hash(),
                pp._session_dict(session.model_copy(update={"plan": plan, "review": None}))[
                    "plan_version"
                ],
            )
        )
    assert len({plan_hash for plan_hash, _ in seen}) == 1
    assert len({version for _, version in seen}) == 2


@pytest.mark.parametrize("change", ["edit", "approve", "user_approval", "waive", "re_gate"])
def test_every_change_a_person_can_make_changes_the_version(svc, change):
    sid = _processed(svc)
    if change == "user_approval":
        svc.approve(sid, approver="token", auth_kind="shared_token")
    version = _version(sid)
    if change == "edit":
        svc.update_plan(sid, description="other")
    elif change in ("approve", "user_approval"):
        _approve(svc, sid)
    else:  # a waiver and a new readiness check both write the stored readiness report
        review = svc.get(sid).review.model_copy(deep=True)
        review.readiness.plan_hash = change
        _setup(svc, sid, review=review)
    assert _version(sid) != version


# ── a mismatch ─────────────────────────────────────────────────────────


def _emitted(svc, sid):
    _approve(svc, sid)
    _setup(svc, sid, status="emitted")


CHANGES = {
    "approved": _approve,
    "emitted": _emitted,
    "discarded": _discard,
    "processed": lambda _svc, sid: _revise(sid, _version(sid), _OTHER),
}


@pytest.mark.parametrize("status", CHANGES)
def test_what_happened_after_the_read_stays(svc, store, status):
    sid = _processed(svc)
    version = _version(sid)
    CHANGES[status](svc, sid)
    before, row = svc.get(sid).model_dump_json(), store.get(sid)["service_status"]

    detail = _refused(sid, version)

    assert detail["code"] == "plan_mismatch"
    assert (detail["status"], detail["plan_version"]) == (status, _version(sid))
    assert svc.get(sid).model_dump_json() == before
    assert store.get(sid)["service_status"] == row


@pytest.mark.parametrize("status", ["approved", "discarded"])
async def test_a_change_while_the_run_waits_for_admission_wins(svc, store, monkeypatch, status):
    """The first check has passed; the other caller finishes before the grant."""
    sid = _processed(svc)
    version = _version(sid)
    waiting, go = threading.Event(), threading.Event()
    real = store.try_start

    def slow(job_id, **kw):
        if not waiting.is_set():
            waiting.set()
            assert go.wait(20)
        return real(job_id, **kw)

    monkeypatch.setattr(store, "try_start", slow)
    run = asyncio.create_task(_send(sid, version))
    try:
        assert await asyncio.to_thread(waiting.wait, 20)
        if status == "approved":
            await _send(sid, version, _OTHER)
            await asyncio.to_thread(_approve, svc, sid)
        else:
            await asyncio.to_thread(_discard, svc, sid)
    finally:
        go.set()
    with pytest.raises(HTTPException) as err:
        await run

    assert err.value.detail["code"] == "plan_mismatch"
    after = svc.get(sid)
    assert after.status == status
    if status == "approved":
        assert after.plan.raw_text == _OTHER
        assert after.review.human_approval.approved
    assert store.get(sid)["lifecycle_state"] != "running"
    assert store.get(sid)["service_status"] == status


@pytest.mark.parametrize(
    "act",
    [
        _approve,
        _discard,
        lambda svc, sid: svc.update_plan(sid, description="late"),
        lambda svc, sid: svc.emit(sid, repo="o/r", dry_run=True),
        lambda svc, sid: svc.waive(sid, check_ids=["x"], reason="r", waived_by="o"),
    ],
    ids=["approve", "discard", "edit", "emit", "waive"],
)
@pytest.mark.parametrize("replica", ["same", "another"])
async def test_nothing_gets_in_after_the_check(  # noqa: PLR0913 - fixtures
    svc, store, url, monkeypatch, act, replica
):
    writer = svc
    if replica == "another":
        if svc._session_store is None:
            pytest.skip("two replicas share their sessions")
        sessions = PlanSessionStore(database_url=url)
        writer = PlanService(persist=False, job_store=store, session_store=sessions)
    sid = _processed(svc)
    version = _version(sid)
    checked, go = threading.Event(), threading.Event()
    real = svc._detect_and_plan_type

    def parked(session):
        checked.set()
        assert go.wait(20)
        return real(session)

    monkeypatch.setattr(svc, "_detect_and_plan_type", parked)
    run = asyncio.create_task(_send(sid, version))
    try:
        assert await asyncio.to_thread(checked.wait, 20)
        with pytest.raises(EmitInProgressError):
            await asyncio.to_thread(act, writer, sid)
    finally:
        go.set()
    out = await run
    if writer is not svc:
        sessions.close()
    assert store.get(sid)["service_status"] == "processed"

    after = svc.get(sid)
    assert out["status"] == after.status == "processed"
    assert after.plan.raw_text == _NEW
    assert not after.review.human_approval.approved


def test_without_a_job_store_an_approval_still_wins(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    alone = PlanService(persist=False)
    monkeypatch.setattr(pp, "SERVICE", alone)
    sid = _processed(alone)
    version = _version(sid)
    _approve(alone, sid)
    assert _refused(sid, version)["code"] == "plan_mismatch"
    assert alone.get(sid).status == "approved"


def test_a_running_plan_and_a_running_emit_refuse_the_text(svc, store):
    sid = _processed(svc)
    version, before = _version(sid), svc.get(sid).model_dump_json()
    with svc._emit_lock(sid):
        assert isinstance(_refused(sid, version), str)
    assert store.get(sid)["service_status"] == "processed"
    store.try_start(sid)
    assert isinstance(_refused(sid, version), str)
    assert svc.get(sid).model_dump_json() == before


# ── the input ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", ["", "  \n", "# Only a title\nand no criteria"])
def test_text_the_intake_would_refuse_changes_nothing(svc, text):
    sid = _processed(svc)
    before = svc.get(sid).model_dump_json()
    _refused(sid, _version(sid), text, code=400)
    assert svc.get(sid).model_dump_json() == before


@pytest.mark.parametrize(
    "body",
    [
        {"text": _NEW},
        {"expected_version": "v"},
        {"text": _NEW, "expected_version": "v", "title": "t"},
        {"text": _NEW, "expected_version": "v", "description": "d"},
        {"text": _NEW, "expected_version": "v", "criteria": []},
        {"description": "d", "expected_version": "v"},
    ],
)
def test_the_new_fields_only_come_together_and_alone(svc, monkeypatch, body):
    sid = _processed(svc)
    monkeypatch.setattr(svc, "process", lambda *_a, **_k: pytest.fail("planned"))
    app = FastAPI()
    app.include_router(pp.router)

    @app.middleware("http")
    async def _principal(request, call_next):
        request.state.user = {"id": "route-test", "is_service": True}
        return await call_next(request)

    resp = TestClient(app).post(f"/api/plan/sessions/{sid}/process", json=body)
    assert resp.status_code == 422
