"""The plan routes answer 409 for the two cross-replica conflicts (#758).

``EmitInProgressError`` (another replica holds the emit lease, or it cannot be
confirmed) and ``StaleSessionError`` (another replica changed the session) are
``PlanServiceError`` subclasses, so without their own ``except`` arm they fall
into the generic 400/404 and tell the caller the request was wrong rather than
"retry". SERVICE is replaced by a stub that raises, so no store is needed.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

_WEB = Path(__file__).parent.parent / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.insert(0, str(_WEB))

pytest.importorskip("fastapi")

from fastapi import HTTPException  # noqa: E402

from plan.annotate.models import AnnotationResult, SuggestedEdit  # noqa: E402
from plan.annotate.remediate import with_replacements  # noqa: E402
from plan.review.approval import ApprovalError  # noqa: E402
from plan.service import PlanService  # noqa: E402
from server.routes import plan_pipeline as pp  # noqa: E402
from tests.conftest import persist  # noqa: E402
from tests.test_plan_service_durable_state import FakeStore  # noqa: E402


class _Request:
    headers: ClassVar[dict[str, str]] = {}


class _Session:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _RaisingService:
    """Every SERVICE method a route calls raises the configured error."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def __getattr__(self, name: str):
        if name == "get":
            return lambda _session_id: SimpleNamespace(project_id=None, repo=None)

        def _raise(*_args, **_kwargs):
            raise self._exc

        return _raise


def _call(route: str):
    sid = "PLAN-1"
    calls = {
        "emit": lambda: pp.emit(sid, pp.EmitBody(repo="o/r", dry_run=False), None, _Session()),
        "emit_contract": lambda: pp.emit_contract(
            sid, pp.EmitContractBody(dry_run=False), _Request(), None
        ),
        "re_gate": lambda: pp.re_gate(sid, _Request(), _Session()),
        "approve": lambda: pp.approve(sid, pp.ApproveBody(approver="a"), _Request(), _Session()),
        "discard": lambda: pp.discard(
            sid, pp.DiscardBody(actor="a", reason="r"), _Request(), _Session()
        ),
        "reject": lambda: pp.reject(
            sid, pp.RejectBody(approver="a", feedback="f"), _Request(), _Session()
        ),
        "process": lambda: pp.process(sid, _Request(), None),
        "waive": lambda: pp.waive(
            sid, pp.WaiveBody(check_ids=["c"], reason="r", waived_by="a"), _Request(), _Session()
        ),
        "approve_access": lambda: pp.approve_access(
            sid,
            pp.ApproveAccessBody(resource="db", approved_by="a", scope="read"),
            _Request(),
            _Session(),
        ),
        "apply_suggestions": lambda: pp.apply_suggestions(
            sid, pp.ApplySuggestionsBody(accepted=[]), _Request(), None
        ),
    }
    return asyncio.run(calls[route]())


def _status(monkeypatch, route: str, exc: Exception) -> int:
    monkeypatch.setattr(pp, "SERVICE", _RaisingService(exc))

    async def allow(*_args, **_kwargs):
        return SimpleNamespace(project_id="o-r", org_id="default")

    monkeypatch.setattr(pp, "_guard_session", allow)
    monkeypatch.setattr(pp, "require_repo_project_role", allow)
    monkeypatch.setattr(pp, "_load_docs_connections", allow)
    with pytest.raises(HTTPException) as info:
        _call(route)
    assert info.value.detail  # the curated message reaches the caller
    return info.value.status_code


@pytest.mark.parametrize("route", ["emit", "emit_contract"])
@pytest.mark.parametrize("error", ["EmitInProgressError", "StaleSessionError"])
def test_emit_conflicts_are_409(monkeypatch, route, error):
    exc = getattr(pp, error)("another replica is on it")
    assert _status(monkeypatch, route, exc) == 409


def test_emit_releases_db_before_service_runs(monkeypatch):
    db = _Session()
    observed = []

    class _Service:
        def get(self, _session_id):
            return SimpleNamespace(project_id=None, repo=None)

        def emit(self, *_args, **_kwargs):
            observed.append(db.closed)
            return {"ok": True}

    monkeypatch.setattr(pp, "SERVICE", _Service())
    monkeypatch.setattr(pp, "_session_dict", lambda session: session)

    async def no_guard(*_args):
        pass

    monkeypatch.setattr(pp, "_guard_session", no_guard)

    async def allow_repo(*_args, **_kwargs):
        return SimpleNamespace(project_id="o-r", org_id="default")

    monkeypatch.setattr(pp, "require_repo_project_role", allow_repo)
    monkeypatch.setattr(pp, "_load_docs_connections", no_guard)

    result = asyncio.run(pp.emit("PLAN-1", pp.EmitBody(repo="o/r"), None, db))
    assert result == {"ok": True}
    assert observed == [True]


@pytest.mark.parametrize("route", ["approve", "discard", "reject", "process"])
def test_stale_write_is_409(monkeypatch, route):
    exc = pp.StaleSessionError("changed by another replica; reload and retry")
    assert _status(monkeypatch, route, exc) == 409


@pytest.mark.parametrize("route", ["process", "apply_suggestions"])
def test_process_of_a_running_session_is_409(monkeypatch, route):
    """#1209: "already being processed" is a retry, not a missing session (404)."""
    exc = pp.EmitInProgressError("session 'PLAN-1' is already being processed; retry")
    assert _status(monkeypatch, route, exc) == 409


@pytest.mark.parametrize(
    ("route", "status"),
    [("emit", 400), ("emit_contract", 400), ("approve", 400), ("discard", 400), ("process", 404)],
)
def test_plain_service_error_keeps_its_status(monkeypatch, route, status):
    assert _status(monkeypatch, route, pp.PlanServiceError("no such session")) == status


@pytest.mark.parametrize(
    ("auth_kind", "dry_run", "allowed"),
    [
        ("user", False, True),
        ("shared_token", False, False),
        ("unknown", False, False),
        ("shared_token", True, True),
        ("unknown", True, True),
    ],
)
def test_mcp_emit_passes_server_side_approval_requirement(monkeypatch, auth_kind, dry_run, allowed):
    observed = {}

    class Service:
        def get(self, _session_id):
            return SimpleNamespace(project_id=None, repo=None)

        def emit_contract(self, *_args, **kwargs):
            observed.update(kwargs)
            if kwargs["require_user_approval"] and not dry_run and auth_kind != "user":
                raise pp.UserApprovalRequiredError("private detail")
            return {"ok": True}

    async def no_guard(*_args):
        pass

    monkeypatch.setattr(pp, "SERVICE", Service())
    monkeypatch.setattr(pp, "_guard_session", no_guard)
    monkeypatch.setattr(pp, "_session_dict", lambda session: session)
    request = SimpleNamespace(headers={})
    call = pp.emit_contract(
        "PLAN-1", pp.EmitContractBody(dry_run=dry_run), request, None, require_user_approval=True
    )
    if allowed:
        assert asyncio.run(call) == {"ok": True}
    else:
        with pytest.raises(HTTPException) as info:
            asyncio.run(call)
        assert info.value.status_code == 409
        assert "private detail" not in info.value.detail
    assert observed["require_user_approval"] is True


@pytest.mark.parametrize(
    ("user", "expected_kind"),
    [
        ({"id": "user-123", "org_id": "org-1"}, "user"),
        ({"id": "default", "is_service": True}, "shared_token"),
        ({"id": "default"}, "shared_token"),
        ({"id": " ", "is_service": False}, "shared_token"),
    ],
)
def test_approve_uses_authenticated_principal_and_commits_audit(monkeypatch, user, expected_kind):
    observed = {}

    class Service:
        def approve(self, *_args, **kwargs):
            observed.update(kwargs)
            return {"ok": True}

    class DB:
        async def close(self):
            pass

        async def commit(self):
            observed["committed"] = True

    async def no_guard(*_args):
        pass

    async def audit(*_args, **kwargs):
        observed["audit"] = kwargs

    monkeypatch.setattr(pp, "SERVICE", Service())
    monkeypatch.setattr(pp, "_guard_session", no_guard)
    monkeypatch.setattr(pp, "_session_dict", lambda session: session)
    monkeypatch.setattr(pp, "log_audit_event", audit)
    request = SimpleNamespace(state=SimpleNamespace(user=user), client=None)
    result = asyncio.run(pp.approve("PLAN-1", pp.ApproveBody(approver="label"), request, DB()))
    assert result == {"ok": True}
    assert observed["user_id"] == ("user-123" if expected_kind == "user" else None)
    assert observed["auth_kind"] == expected_kind
    assert observed["audit"]["org_id"] == user.get("org_id")
    assert observed["audit"]["action"] == "plan_session.approve"
    assert observed["committed"] is True


# ── a real second request while the first run is in progress (#1209) ─────────

_PLAN = """# Refund API
Add a REST API endpoint to the payments microservice.
## Acceptance Criteria
- User can request a refund through the API
"""


@pytest.mark.parametrize("route", ["process", "apply_suggestions"])
def test_edit_then_process_during_a_run_is_409_and_runs_nothing(monkeypatch, route):
    """No stubbed error: the durable row says the session is running."""
    store = FakeStore(max_concurrent=4)
    svc = PlanService(persist=False, job_store=store)
    session = svc.ingest_text(_PLAN, title="Refund API")
    sid = session.session_id
    session.annotation = AnnotationResult(
        suggestions=with_replacements(
            [SuggestedEdit(id="s1", suggestion="missing required tag 'owner'")]
        )
    )
    persist(svc, session)
    entered, finish = threading.Event(), threading.Event()
    runs: list[str] = []

    def pipeline(session_id, **_kwargs):
        runs.append(session_id)
        entered.set()
        assert finish.wait(timeout=5.0)
        return svc.get(session_id)

    async def allow(*_args, **_kwargs):
        return SimpleNamespace(project_id="o-r", org_id="default")

    monkeypatch.setattr(svc, "process", pipeline)
    monkeypatch.setattr(pp, "SERVICE", svc)
    monkeypatch.setattr(pp, "_guard_session", allow)
    monkeypatch.setattr(pp, "_session_dict", lambda s: s)

    async def second_request():
        if route == "process":
            body = pp.PlanUpdateBody(title="Edited during the run")
            return await pp.process(sid, _Request(), None, body)
        accepted = [pp.AcceptedSuggestion(id="s1")]
        return await pp.apply_suggestions(
            sid, pp.ApplySuggestionsBody(accepted=accepted), _Request(), None
        )

    async def scenario() -> int:
        first = asyncio.create_task(pp.process(sid, _Request(), None))
        assert await asyncio.to_thread(entered.wait, 5)
        try:
            with pytest.raises(HTTPException) as info:
                await asyncio.wait_for(second_request(), 3)
        finally:
            finish.set()
        await first
        return info.value.status_code

    before = (session.plan.title, session.plan.description)
    assert asyncio.run(scenario()) == 409
    assert runs == [sid]  # one pipeline run, not two
    assert (svc.get(sid).plan.title, svc.get(sid).plan.description) == before


@pytest.mark.parametrize("route", ["process", "apply_suggestions"])
def test_grant_after_the_edit_is_saved_says_so(monkeypatch, route):
    """#1209: the edit is in, only its re-run is refused, and the 409 says which."""
    store = FakeStore(max_concurrent=4)
    svc = PlanService(persist=False, job_store=store)
    session = svc.ingest_text(_PLAN, title="Refund API")
    sid = session.session_id
    session.annotation = AnnotationResult(
        suggestions=with_replacements(
            [SuggestedEdit(id="s1", suggestion="missing required tag 'owner'")]
        )
    )
    persist(svc, session)
    real = store.mirror_unless_running

    def write_then_another_grant(job_id, **kwargs):
        written = real(job_id, **kwargs)
        store.try_start(job_id)
        return written

    runs: list[str] = []

    async def allow(*_args, **_kwargs):
        return SimpleNamespace(project_id="o-r", org_id="default")

    monkeypatch.setattr(store, "mirror_unless_running", write_then_another_grant)
    monkeypatch.setattr(svc, "process", lambda s, **_k: runs.append(s))
    monkeypatch.setattr(pp, "SERVICE", svc)
    monkeypatch.setattr(pp, "_guard_session", allow)

    async def request():
        if route == "process":
            body = pp.PlanUpdateBody(title="Edited")
            return await pp.process(sid, _Request(), None, body)
        accepted = [pp.AcceptedSuggestion(id="s1")]
        return await pp.apply_suggestions(
            sid, pp.ApplySuggestionsBody(accepted=accepted), _Request(), None
        )

    before = (session.plan.title, session.plan.description, list(session.plan.criteria))
    with pytest.raises(HTTPException) as info:
        asyncio.run(request())
    assert info.value.status_code == 409
    assert info.value.detail.startswith("the edit was saved; ")
    plan = svc.get(sid).plan
    assert (plan.title, plan.description, list(plan.criteria)) != before
    assert not runs


@pytest.mark.parametrize(
    "route", ["approve", "reject", "discard", "waive", "approve_access", "re_gate"]
)
def test_an_action_during_a_run_is_409(monkeypatch, route):
    exc = pp.EmitInProgressError("a run holds the row")
    assert _status(monkeypatch, route, exc) == 409


def test_mcp_task_contract_during_a_run_says_to_retry(monkeypatch):
    """#1230: the dry-run emit is refused while a run holds the plan."""
    from plan import service
    from server.routes import mcp_rpc

    session = SimpleNamespace(session_id="PLAN-1", contract_result=None, epic=object())
    monkeypatch.setattr(mcp_rpc, "_resolve_session", lambda _args: session)
    exc = service.EmitInProgressError("session 'PLAN-1' is being processed; retry")
    monkeypatch.setattr(service, "SERVICE", _RaisingService(exc), raising=False)

    with pytest.raises(mcp_rpc._ToolError, match="retry"):
        mcp_rpc._tool_get_task_contract({})


def test_a_repeat_reject_is_409(monkeypatch):
    monkeypatch.setattr(pp, "SERVICE", _RaisingService(ApprovalError("already rejected")))
    with pytest.raises(HTTPException) as err:
        _call("reject")
    assert err.value.status_code == 409
