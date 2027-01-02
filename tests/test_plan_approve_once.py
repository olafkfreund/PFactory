"""A second approve or reject is refused and keeps the first record (#1286)."""

from __future__ import annotations

import pytest

from plan import service as service_module
from plan.review.approval import ApprovalError
from plan.service import PlanService
from tests.test_plan_service import _SOFTWARE_PLAN


def _approved() -> tuple[PlanService, str]:
    svc = PlanService()
    sid = svc.ingest_text(_SOFTWARE_PLAN, title="Refund API").session_id
    svc.process(sid)
    svc.approve(sid, approver="first")
    return svc, sid


def test_second_approve_is_refused_and_the_first_stays():
    svc, sid = _approved()
    before = svc.get(sid).review.human_approval.model_dump()

    with pytest.raises(ApprovalError, match="already approved by first"):
        svc.approve(sid, approver="second")

    assert svc.get(sid).review.human_approval.model_dump() == before


def test_a_signed_in_user_may_approve_after_a_token_approval():
    svc, sid = _approved()
    again = svc.approve(sid, approver="me", user_id="u1", auth_kind="user")
    assert again.review.human_approval.user_id == "u1"

    with pytest.raises(ApprovalError):
        svc.approve(sid, approver="me", user_id="u1", auth_kind="user")


def test_approve_again_after_reject():
    svc, sid = _approved()
    svc.reject(sid, approver="first", feedback="no")
    assert svc.approve(sid, approver="second").status == "approved"


def test_second_reject_is_refused_and_the_first_stays(monkeypatch):
    notified = []
    monkeypatch.setattr(service_module, "notify_completion", notified.append)
    svc, sid = _approved()
    svc.reject(sid, approver="first", feedback="no")
    before = svc.get(sid).review.human_approval.model_dump()
    notified.clear()

    with pytest.raises(ApprovalError, match="already rejected by first"):
        svc.reject(sid, approver="second", feedback="again")

    assert svc.get(sid).review.human_approval.model_dump() == before
    assert not notified


def test_the_stage_machine_may_apply_an_approval_again():
    svc, sid = _approved()
    again = svc.approve(sid, approver="bot", auth_kind="provider_review")
    assert again.review.human_approval.approved_by == "bot"


def test_approve_again_after_the_plan_changed():
    svc, sid = _approved()
    session = svc.get(sid)
    session.plan.description += "\n\nOne more line."
    svc._save(session)  # with a shared store, get() returns a fresh copy
    assert svc.approve(sid, approver="second").review.human_approval.approved_by == "second"
