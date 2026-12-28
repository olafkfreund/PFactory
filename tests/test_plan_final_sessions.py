"""An emitted or discarded plan is final (#1274)."""

# ruff: noqa: F811 - the fixtures are imported from the row-writes tests
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

import plan.service as module
from plan.service import PlanServiceError
from tests.test_plan_row_writes_during_run import (  # noqa: F401
    _PLAN,
    _approve,
    _processed,
    _setup,
    _stage_state,
    shared,
    store,
    svc,
    url,
)

_NO_FINDINGS = {"external_runner": lambda _p, _e: []}


def _final(svc, status: str) -> str:
    sid = _processed(svc)
    _approve(svc, sid)
    session = svc.get(sid)
    session.status = status
    svc._save(session)
    return sid


_REFUSED = {
    "approve": _approve,
    "reject": lambda s, sid: s.reject(sid, approver="olaf", feedback="no"),
    "process": lambda s, sid: s.process(sid, **_NO_FINDINGS),
    "process_async": lambda s, sid: asyncio.run(s.process_async(sid, **_NO_FINDINGS)),
    "edit": lambda s, sid: s.update_plan(sid, title="other"),
}
_REFUSED_WHEN_DISCARDED = {
    "waive": lambda s, sid: s.waive(sid, check_ids=["x"], reason="r", waived_by="olaf"),
    "re_gate": lambda s, sid: s.re_gate(sid),
    "access": lambda s, sid: s.approve_access(sid, "db", approved_by="olaf", scope="read"),
    "emit": lambda s, sid: s.emit(sid, repo="o/r", dry_run=True),
    "emit_contract": lambda s, sid: s.emit_contract(sid, dry_run=True),
}


def _unchanged(svc, sid: str, action) -> None:
    events = Mock()
    before = svc.get(sid).model_dump()
    row = svc._job_store.get(sid)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(module, "notify_completion", events)
        with pytest.raises(PlanServiceError, match="no longer apply"):
            action(svc, sid)
    events.assert_not_called()
    assert svc.get(sid).model_dump() == before
    after = svc._job_store.get(sid)
    assert after["lifecycle_state"] == row["lifecycle_state"]
    assert after["service_status"] == row["service_status"]


@pytest.mark.parametrize("status", ["emitted", "discarded"])
@pytest.mark.parametrize("name", _REFUSED)
def test_a_final_session_is_not_changed(svc, status, name):
    _unchanged(svc, _final(svc, status), _REFUSED[name])


@pytest.mark.parametrize("name", _REFUSED_WHEN_DISCARDED)
def test_a_discarded_session_is_not_changed(svc, name):
    _unchanged(svc, _final(svc, "discarded"), _REFUSED_WHEN_DISCARDED[name])


def test_an_emitted_session_is_not_discarded(svc):
    _unchanged(svc, _final(svc, "emitted"), lambda s, sid: s.discard(sid, actor="a", reason="r"))


def test_a_refusal_after_the_grant_keeps_the_row(svc, monkeypatch):
    """Emit or discard finishes while the caller waits for a slot."""
    sid = _final(svc, "emitted")
    monkeypatch.setattr("plan.service._refuse_final", _skip_first())
    row = svc._job_store.get(sid)
    with pytest.raises(PlanServiceError, match="no longer apply"):
        asyncio.run(svc.process_async(sid, **_NO_FINDINGS))
    assert svc.get(sid).status == "emitted"
    assert svc._job_store.get(sid)["lifecycle_state"] == row["lifecycle_state"]


def _skip_first():
    """The real guard, but blind on its first call: the check before admission."""
    real = getattr(module, "_refuse_final", None)
    calls = []

    def guard(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1 and real:
            real(*args, **kwargs)

    return guard


def test_a_discarded_session_is_not_polled(svc):
    sid = _final(svc, "discarded")
    _setup(svc, sid, stage_state=_stage_state())
    before = svc.get(sid).model_dump()
    provider = AsyncMock()
    provider.fetch_pr.return_value.state = "closed"
    svc.poll_issue_stage(sid, provider=provider)
    assert provider.method_calls == []
    assert svc.get(sid).model_dump() == before


def test_a_rejected_session_can_be_processed_again(svc):
    sid = _processed(svc)
    svc.reject(sid, approver="olaf", feedback="no")
    assert svc.process(sid, **_NO_FINDINGS).status == "processed"


def _during(svc, sid: str, result):
    """An async provider call that a discard overtakes."""

    async def call(*_a, **_k):
        svc.discard(sid, actor="a", reason="r")
        return result

    return call


@pytest.mark.parametrize(
    ("pr", "live_sha", "stage"),
    [
        ({"target_branch": "elsewhere"}, "a", {}),  # needs a human
        ({"state": "closed"}, "a", {}),
        ({}, "b", {}),  # the head moved
        (
            {},
            "a",
            {
                "current_stage": "approved",
                "stage_status": "handoff_pending",
                "approved_head_sha": "a",
            },
        ),
    ],
    ids=["retargeted", "closed", "moved_head", "handoff_pending"],
)
def test_a_discard_during_the_poll_is_not_undone(svc, monkeypatch, pr, live_sha, stage):
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state(head_sha="a", **stage))
    stored = svc.get(sid).stage_state
    emit = Mock()
    monkeypatch.setattr(svc, "_emit_contract", emit)
    provider = AsyncMock()
    answer = MagicMock(**{"state": "open", "target_branch": "main", **pr})
    provider.fetch_pr.side_effect = _during(svc, sid, answer)
    provider._gh_client = provider
    provider.get_pr_head_sha.return_value = live_sha

    assert svc.poll_issue_stage(sid, provider=provider).status == "discarded"
    assert svc.get(sid).status == "discarded"
    assert svc.get(sid).stage_state == stored
    emit.assert_not_called()
    provider.add_comment.assert_not_called()
    provider.apply_labels.assert_not_called()


def _commented(svc, monkeypatch, verdict: str | None, **stage):
    """A staged session with one PR comment; ``verdict`` is the stage it approves."""
    sid = _processed(svc)
    _setup(svc, sid, stage_state=_stage_state(head_sha="a", **stage))
    provider = AsyncMock()
    provider.fetch_pr.return_value = MagicMock(state="open", target_branch="main")
    provider._gh_client = provider
    provider.get_pr_head_sha.return_value = "a"
    provider.fetch_pr_comments.return_value = [object()]

    async def verify(state, *_a):
        if verdict is None:  # refused, but consumed
            state.consumed_comment_ids.append(9)
            return None
        return SimpleNamespace(stage=verdict, username="olaf", provider_user_id=7, pr_number=2)

    policy = MagicMock(verify_lanes=[])
    policy.owners_for.return_value = ([], "CODEOWNERS")
    monkeypatch.setattr("plan.stage_policy.verify_bound_approval", verify)
    monkeypatch.setattr("plan.stage_machine.load_stage_policy", lambda *_a: policy)
    return sid, provider


def _assert_discard_stands(svc, sid, provider, returned) -> None:
    assert returned.status == "discarded"
    assert svc.get(sid).status == "discarded"
    provider.add_comment.assert_not_called()
    provider.apply_labels.assert_not_called()


@pytest.mark.parametrize("verdict", [None, "intent", "plan"], ids=["refused", "intent", "plan"])
def test_a_discard_while_comments_are_read_is_not_undone(svc, monkeypatch, verdict):
    sid, provider = _commented(svc, monkeypatch, verdict, current_stage=verdict or "intent")
    stored = svc.get(sid).stage_state
    provider.fetch_pr_comments.side_effect = _during(svc, sid, [object()])
    advance = AsyncMock()
    monkeypatch.setattr("plan.stage_machine.advance_stage_on_pr", advance)

    _assert_discard_stands(svc, sid, provider, svc.poll_issue_stage(sid, provider=provider))
    assert svc.get(sid).stage_state == stored
    advance.assert_not_called()


@pytest.mark.parametrize("when", ["before_the_revision", "before_the_run"])
def test_a_discard_around_a_spec_revision_is_not_undone(svc, monkeypatch, when):
    sid, provider = _commented(svc, monkeypatch, "spec", current_stage="spec")
    stored = svc.get(sid).plan
    real_run = svc.process_async

    @contextmanager
    def clone(*_a, **_k):
        if when == "before_the_revision":
            svc.discard(sid, actor="a", reason="r")
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "spec").mkdir()
            (Path(tmp) / "spec" / "x.md").write_text(_PLAN, encoding="utf-8")
            yield SimpleNamespace(ok=True, path=Path(tmp), commit="a")

    async def run(session_id, **kwargs):
        svc.discard(sid, actor="a", reason="r")
        return await real_run(session_id, **kwargs)

    monkeypatch.setattr("plan.recon.clone.clone_for_recon", clone)
    if when == "before_the_run":
        monkeypatch.setattr(svc, "process_async", run)

    _assert_discard_stands(svc, sid, provider, svc.poll_issue_stage(sid, provider=provider))
    if when == "before_the_revision":
        assert svc.get(sid).plan == stored


@pytest.mark.parametrize(
    ("path", "when"),
    [  # only the approval path writes a failure of its own
        ("approval", "before_push"),
        ("approval", "after_push"),
        ("approval", "failed"),
        ("recovery", "before_push"),
        ("recovery", "after_push"),
    ],
)
def test_a_discard_during_the_push_stops_what_follows(svc, monkeypatch, path, when):
    status = "advance_pending" if path == "recovery" else "draft"
    sid, provider = _commented(
        svc, monkeypatch, "intent", current_stage="intent", stage_status=status
    )
    pushed, published = Mock(), Mock()

    async def advance(state, *_a, before_push, after_push, **_k):
        if when != "after_push":
            svc.discard(sid, actor="a", reason="r")
        if when == "failed":
            raise ValueError("push failed")
        before_push("c" * 40)
        pushed()
        if when == "after_push":
            svc.discard(sid, actor="a", reason="r")
        after_push("2026-01-01T00:00:00+00:00")
        published()  # the labels and the comment
        return state

    monkeypatch.setattr("plan.stage_machine.advance_stage_on_pr", advance)

    _assert_discard_stands(svc, sid, provider, svc.poll_issue_stage(sid, provider=provider))
    assert pushed.called == (when == "after_push")
    published.assert_not_called()


def test_a_discard_just_before_the_handoff_sends_no_contract(svc, monkeypatch):
    """The last look is at the POST itself."""
    monkeypatch.setenv("AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY", "test-signing-key")
    sid = _processed(svc)
    svc.approve(
        sid,
        approver="olaf",
        user_id="7",
        auth_kind="provider_review",
        provider="github",
        provider_user_id=7,
        username="olaf",
        pr_number=2,
        approved_head_sha="a",
    )
    state = _stage_state(
        head_sha="a",
        approved_head_sha="a",
        current_stage="approved",
        stage_status="handoff_pending",
    )
    _setup(svc, sid, stage_state=state)
    http = MagicMock()
    monkeypatch.setattr("plan.emit.http_transport._UrllibHttp", lambda: http)

    def discard_elsewhere(*_a):
        _setup(svc, sid, status="discarded")
        return None, None

    monkeypatch.setattr(module, "_load_access_inputs", discard_elsewhere)
    provider = AsyncMock()
    provider.fetch_pr.return_value = MagicMock(state="open", target_branch="main")
    provider._gh_client = provider
    provider.get_pr_head_sha.return_value = "a"

    assert svc.poll_issue_stage(sid, provider=provider).status == "discarded"
    assert svc.get(sid).status == "discarded"
    http.post.assert_not_called()


@pytest.mark.parametrize(
    ("route", "body", "code"),
    [
        ("approve", {"approver": "olaf"}, 400),
        ("reject", {"approver": "olaf", "feedback": "no"}, 400),
        ("process", None, 404),
    ],
)
def test_each_route_keeps_its_own_code(svc, monkeypatch, route, body, code):
    """MCP proxies the same route functions."""
    pytest.importorskip("fastapi")
    for path in ("apps/web-server", "apps/backend"):
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / path))
    from server.routes import plan_pipeline as pp  # noqa: PLC0415

    sid = _final(svc, "emitted")
    monkeypatch.setattr(pp, "SERVICE", svc)
    monkeypatch.setattr(pp, "_guard_session", AsyncMock())
    monkeypatch.setattr(pp, "_user", lambda _request: None)
    request, db = MagicMock(), AsyncMock()
    if route == "process":
        args = (sid, request, db)
    else:
        model = pp.ApproveBody if route == "approve" else pp.RejectBody
        args = (sid, model(**body), request, db)
    with pytest.raises(pp.HTTPException) as refused:
        asyncio.run(getattr(pp, route)(*args))
    assert refused.value.status_code == code
    assert "no longer apply" in str(refused.value.detail)


def test_the_task_contract_tool_says_why_a_discarded_plan_has_none(svc, monkeypatch):
    pytest.importorskip("fastapi")
    for path in ("apps/web-server", "apps/backend"):
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / path))
    from server.routes import mcp_rpc  # noqa: PLC0415

    sid = _final(svc, "discarded")
    monkeypatch.setattr("plan.service.SERVICE", svc)
    with pytest.raises(mcp_rpc._ToolError, match="no longer apply"):
        mcp_rpc._tool_get_task_contract({"session_id": sid})
