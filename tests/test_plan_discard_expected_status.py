"""A discard may name the status it expects (#1271).

A caller reads a session, then discards it. An approval that lands between the
two must win: the discard answers 409 and the session stays approved.
"""

# ruff: noqa: F811 - the fixtures are imported from the row-writes tests
from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import get_args

import pytest

_WEB = Path(__file__).parent.parent / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.insert(0, str(_WEB))

pytest.importorskip("fastapi")

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from server.routes import plan_pipeline as pp  # noqa: E402
from tests.test_plan_row_writes_during_run import (  # noqa: E402, F401
    _PLAN,
    _approve,
    _processed,
    shared,
    store,
    svc,
    url,
)


class _Db:
    async def close(self) -> None:
        pass


def _discard(monkeypatch, service, sid: str, **extra) -> dict:
    monkeypatch.setattr(pp, "SERVICE", service)

    async def _allow(*_a):
        return None

    monkeypatch.setattr(pp, "_guard_session", _allow)
    body = pp.DiscardBody(actor="cfactory", reason="stopped", **extra)
    return asyncio.run(pp.discard(sid, body, None, _Db()))


def _refused(monkeypatch, service, sid: str, expected: str) -> object:
    with pytest.raises(HTTPException) as err:
        _discard(monkeypatch, service, sid, expected_status=expected)
    assert err.value.status_code == 409
    return err.value.detail


def test_an_approval_after_the_callers_read_wins(svc, monkeypatch):
    sid = _processed(svc)
    read = svc.get(sid).status
    _approve(svc, sid)
    detail = _refused(monkeypatch, svc, sid, read)
    assert detail["code"] == "status_mismatch"
    assert (detail["status"], detail["expected_status"]) == ("approved", "processed")
    assert svc.get(sid).status == "approved"
    assert svc.get(sid).discard is None


def _before_the_row(monkeypatch, service, action) -> None:
    """Another replica runs ``action`` after the discard's first read."""
    real = service._holding_row

    def act_first(session):
        monkeypatch.setattr(service, "_holding_row", real)
        action(
            type(service)(
                persist=False,
                job_store=service._job_store,
                session_store=service._session_store,
            )
        )
        return real(session)

    monkeypatch.setattr(service, "_holding_row", act_first)


def test_an_approval_just_before_the_row_is_taken_wins(shared, monkeypatch):
    sid = _processed(shared)
    _before_the_row(monkeypatch, shared, lambda other: _approve(other, sid))
    assert _refused(monkeypatch, shared, sid, "processed")["status"] == "approved"
    assert shared.get(sid).status == "approved"


def test_another_replicas_discard_just_before_is_a_no_op(shared, monkeypatch):
    sid = _processed(shared)
    _before_the_row(
        monkeypatch, shared, lambda other: other.discard(sid, actor="olaf", reason="first")
    )
    out = _discard(monkeypatch, shared, sid, expected_status="processed")
    assert out["status"] == "discarded"
    assert shared.get(sid).discard["actor"] == "olaf"


def test_the_stale_sweep_keeps_a_plan_approved_after_its_check(svc, monkeypatch):
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    real = svc.discard

    def approve_first(session_id, **kw):
        if session_id == sid:
            svc.process(sid, external_runner=lambda _p, _e: [])
            _approve(svc, sid)
        return real(session_id, **kw)

    monkeypatch.setattr(svc, "discard", approve_first)
    swept = svc.discard_stale_ingested(1, now=datetime.now(UTC) + timedelta(days=30))
    assert sid not in swept
    assert svc.get(sid).status == "approved"


def test_refused_while_an_emit_runs(svc, monkeypatch):
    """Emit takes its own lock, not the one approve and discard share."""
    sid = _processed(svc)
    _approve(svc, sid)
    with svc._emit_lock(sid):
        detail = _refused(monkeypatch, svc, sid, "approved")
    assert isinstance(detail, str)
    assert svc.get(sid).status == "approved"


def test_a_held_session_still_answers_a_plain_text_409(svc, monkeypatch):
    sid = _processed(svc)
    with svc._holding_row(svc.get(sid)):
        pass
    svc._job_store.try_start(sid, capped=False)
    assert isinstance(_refused(monkeypatch, svc, sid, "processed"), str)


def test_the_expected_status_discards(svc, monkeypatch):
    sid = _processed(svc)
    out = _discard(monkeypatch, svc, sid, expected_status="processed")
    assert out["status"] == "discarded"
    # A retry of the same call stays a no-op.
    out = _discard(monkeypatch, svc, sid, expected_status="processed")
    assert out["status"] == "discarded"


def test_without_the_field_an_approved_plan_is_still_discarded(svc, monkeypatch):
    sid = _processed(svc)
    _approve(svc, sid)
    assert _discard(monkeypatch, svc, sid)["status"] == "discarded"


def test_without_the_field_the_emit_lock_is_not_taken(svc, monkeypatch):
    sid = _processed(svc)
    with svc._emit_lock(sid):
        assert _discard(monkeypatch, svc, sid)["status"] == "discarded"


def test_an_unknown_status_is_rejected():
    with pytest.raises(ValidationError) as err:
        pp.DiscardBody(actor="a", reason="r", expected_status="aproved")
    assert err.value.errors()[0]["type"] == "literal_error"


def test_every_session_status_can_be_expected():
    assert set(get_args(pp.KnownStatus)) == {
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
    }
