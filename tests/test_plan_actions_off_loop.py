"""Plan actions run off the event loop and still one at a time per plan (#1258)."""

from __future__ import annotations

import ast
import asyncio
import contextvars
import sys
import threading
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

import pytest

from plan import service as service_module
from plan.service import EmitInProgressError, PlanService, StaleSessionError

pytest.importorskip("sqlalchemy")
_WEB = Path(__file__).resolve().parents[1] / "apps" / "web-server"
if str(_WEB) not in sys.path:
    sys.path.append(str(_WEB))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from server.jobstore import JobStateStore, PlanSessionStore  # noqa: E402
from server.jobstore.models import JobState  # noqa: E402
from server.jobstore.plan_session_models import PlanSessionCounter, PlanSessionRow  # noqa: E402
from server.routes import plan_pipeline as pp  # noqa: E402

_PLAN = """# Refund API
Add a REST API endpoint to the payments microservice with auth and a Kubernetes
Helm deploy.
## Acceptance Criteria
- User can request a refund through the API
- Refunds are written to the audit log
- The endpoint requires a valid JWT
"""

# ── routes ─────────────────────────────────────────────────────────────

_REQUEST_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("test_1258", default="")


class _Db:
    closed = False
    committed = False

    async def close(self):
        self.closed = True

    async def commit(self):
        self.committed = True


class _Request:
    client = None

    class state:  # noqa: N801 - stands in for request.state
        user = None


_CALLS = {
    "re_gate": (),
    "approve": (pp.ApproveBody(approver="a"),),
    "reject": (pp.RejectBody(approver="a", feedback="no"),),
    "discard": (pp.DiscardBody(actor="a", reason="r"),),
}


@pytest.fixture
def routes(monkeypatch):
    async def allow(*_args):
        return None

    async def audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(pp, "_guard_session", allow)
    monkeypatch.setattr(pp, "_session_dict", lambda session: session)
    monkeypatch.setattr(pp, "log_audit_event", audit)


@pytest.mark.usefixtures("routes")
@pytest.mark.parametrize("route", list(_CALLS))
def test_a_slow_store_does_not_stop_the_loop(monkeypatch, route):
    db, other_request_ran, seen = _Db(), threading.Event(), {}

    def slow(*_args, **_kwargs):
        seen["closed"] = db.closed
        seen["context"] = _REQUEST_VAR.get()
        seen["answered"] = other_request_ran.wait(5)
        return {"ok": True}

    monkeypatch.setattr(pp.SERVICE, route, slow)

    async def _run():
        _REQUEST_VAR.set("tenant-a")
        call = asyncio.create_task(getattr(pp, route)("s1", *_CALLS[route], _Request(), db))
        await asyncio.sleep(0.05)
        other_request_ran.set()  # only reached while the loop is free
        return await call

    assert asyncio.run(_run()) == {"ok": True}
    assert seen == {"closed": True, "context": "tenant-a", "answered": True}


@pytest.mark.parametrize(
    ("module", "allowed"), [("plan_pipeline", {"process_async"}), ("contract_events", set())]
)
def test_no_route_calls_the_service_on_the_loop(module, allowed):
    """Every store call is handed to ``to_thread``; ``process_async`` is a coroutine."""
    direct = set()
    source = Path(pp.__file__).with_name(f"{module}.py").read_text()
    for handler in ast.parse(source).body:
        if not isinstance(handler, ast.AsyncFunctionDef):
            continue
        for node in ast.walk(handler):
            if not isinstance(node, ast.Call):
                continue
            if ast.unparse(node.func) in ("find_existing", "ingest_issue"):  # service methods
                direct.add(ast.unparse(node.func))
            if not isinstance(node.func, ast.Attribute):
                continue
            owner = ast.unparse(node.func.value)
            if owner in ("SERVICE", "service", "cast(PlanService, SERVICE)"):
                direct.add(node.func.attr)
    assert direct == allowed


def test_the_read_before_a_run_is_off_the_loop(monkeypatch):
    svc, loop_thread, readers = PlanService(), threading.get_ident(), []

    def get(_session_id):
        readers.append(threading.get_ident())
        raise RuntimeError("read")

    monkeypatch.setattr(svc, "get", get)
    with pytest.raises(RuntimeError, match="read"):
        asyncio.run(svc.process_async("s1"))
    assert readers and loop_thread not in readers


def test_a_lock_goes_when_no_action_uses_it():
    svc = PlanService()
    with svc._action_lock("s1"):
        assert svc._action_lock("s1") is svc._action_lock("s1")
        assert list(svc._action_locks) == ["s1"]
    assert not list(svc._action_locks)


def test_the_guard_read_does_not_stop_the_loop(monkeypatch):
    other_request_ran, answered = threading.Event(), []

    def slow(_sid):
        answered.append(other_request_ran.wait(5))
        raise service_module.PlanServiceError("unknown")

    monkeypatch.setattr(pp.SERVICE, "get", slow)

    async def _run():
        call = asyncio.create_task(pp._guard_session("s1", _Request(), _Db()))
        await asyncio.sleep(0.05)
        other_request_ran.set()
        with pytest.raises(pp.HTTPException) as refused:
            await call
        return refused.value.status_code

    assert asyncio.run(_run()) == 404
    assert answered == [True]


# ── two actions at once, one replica ───────────────────────────────────


@pytest.fixture
def db_url(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url = f"sqlite+aiosqlite:///{tmp_path / 'jobs.db'}"

    async def _schema() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            for model in (JobState, PlanSessionRow, PlanSessionCounter):
                await conn.run_sync(model.__table__.create)
        await engine.dispose()

    asyncio.run(_schema())
    return url


@pytest.fixture
def make(db_url):
    opened = []

    def _make(kind: str) -> PlanService:
        if kind == "no_database":
            return PlanService(persist=False)
        jobs = JobStateStore(database_url=db_url, max_concurrent=4)
        sessions = PlanSessionStore(database_url=db_url)
        opened.extend((jobs, sessions))
        return PlanService(persist=False, job_store=jobs, session_store=sessions)

    yield _make
    for store in opened:
        store.close()


def _processed(svc: PlanService) -> str:
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    svc.process(sid, external_runner=lambda _p, _e: [])
    return sid


def _race(monkeypatch, *calls):
    """Run the calls in two threads that wait for each other after reading.

    Returns ``(met, errors)``: ``met`` is True when both had read the session
    before either saved it.
    """
    barrier, met, errors = threading.Barrier(2), [], {}
    real_get = PlanService.get
    waited = threading.local()

    def get(self, sid):
        session = real_get(self, sid)
        if not getattr(waited, "done", True):
            waited.done = True
            with suppress(threading.BrokenBarrierError):
                barrier.wait(timeout=1)
                met.append(True)
        return session

    monkeypatch.setattr(PlanService, "get", get)

    def run(index, call):
        waited.done = False
        try:
            call()
        except Exception as exc:  # noqa: BLE001 - reported to the test
            errors[index] = exc

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    monkeypatch.setattr(PlanService, "get", real_get)
    return bool(met), errors


_PAIRS = {
    "approve-reject": (
        lambda s, i: s.approve(i, approver="a"),
        lambda s, i: s.reject(i, approver="b", feedback="no"),
    ),
    "approve-approve": (
        lambda s, i: s.approve(i, approver="a"),
        lambda s, i: s.approve(i, approver="a"),
    ),
    "reject-reject": (
        lambda s, i: s.reject(i, approver="a", feedback="no"),
        lambda s, i: s.reject(i, approver="a", feedback="no"),
    ),
    "re_gate-approve": (
        lambda s, i: s.re_gate(i),
        lambda s, i: s.approve(i, approver="a"),
    ),
    "discard-discard": (
        lambda s, i: s.discard(i, actor="a", reason="first"),
        lambda s, i: s.discard(i, actor="b", reason="second"),
    ),
    "edit-approve": (
        lambda s, i: s.update_plan(i, title="Other title"),
        lambda s, i: s.approve(i, approver="a"),
    ),
}


@pytest.mark.parametrize("kind", ["no_database", "database"])
@pytest.mark.parametrize("pair", list(_PAIRS))
def test_actions_on_one_plan_run_one_at_a_time(monkeypatch, make, kind, pair):
    svc = make(kind)
    sid = _processed(svc)
    notified = []
    monkeypatch.setattr(service_module, "notify_completion", notified.append)

    met, errors = _race(monkeypatch, *(lambda a=a: a(svc, sid) for a in _PAIRS[pair]))

    assert not met, "the second action read the plan before the first saved it"
    session = svc.get(sid)
    if pair == "edit-approve":
        # Never approved text that was not reviewed.
        assert (session.status, session.review) == ("ingested", None)
        assert all("process the plan" in str(e) for e in errors.values())
    elif pair == "approve-approve":
        assert ["already approved" in str(e) for e in errors.values()] == [True]  # #1286
    elif pair == "reject-reject":
        assert ["already rejected" in str(e) for e in errors.values()] == [True]
        assert len(notified) == 1
    else:
        assert not errors  # the same answers as when the loop ran them in turn
    if pair == "discard-discard":
        assert len(notified) == 1


_OTHER_PAIRS = {
    "waive-approve": (
        lambda s, i: s.waive(i, check_ids=["x"], reason="r", waived_by="a"),
        _PAIRS["approve-approve"][0],
    ),
    "approve_access-approve": (
        lambda s, i: s.approve_access(i, "db", approved_by="a", scope="read"),
        _PAIRS["approve-approve"][0],
    ),
    "delete-discard": (
        lambda s, i: s.delete_session(i, actor="a"),
        _PAIRS["discard-discard"][0],
    ),
}


@pytest.mark.parametrize("pair", list(_OTHER_PAIRS))
def test_the_other_locked_actions_take_turns(monkeypatch, make, pair):
    svc = make("database")
    sid = _processed(svc)
    monkeypatch.setattr(service_module, "notify_completion", lambda _s: None)
    if pair == "delete-discard":
        svc.reject(sid, approver="a", feedback="no")  # only a finished plan is deletable

    # Some of these are refused; only the order is under test.
    met, _errors = _race(monkeypatch, *(lambda a=a: a(svc, sid) for a in _OTHER_PAIRS[pair]))

    assert not met, "the second action read the plan before the first saved it"


@pytest.mark.parametrize("kind", ["no_database", "database"])
def test_a_callback_does_not_bring_back_a_deleted_plan(monkeypatch, make, kind):
    svc = make(kind)
    sid = _processed(svc)
    monkeypatch.setattr(service_module, "notify_completion", lambda _s: None)
    svc.reject(sid, approver="a", feedback="no")
    session = svc.get(sid)
    session.correlation_key = "7"
    svc._save(session)
    event = {
        "correlation_key": "7",
        "service": "aifactory",
        "status": "failed",
        "updated_at": "2026-11-16T00:00:00Z",
    }

    met, errors = _race(
        monkeypatch,
        lambda: svc.record_downstream(event),
        lambda: svc.delete_session(sid, actor="a"),
    )

    assert not met and not errors
    with pytest.raises(service_module.PlanServiceError):
        svc.get(sid)


def test_two_applied_suggestions_both_survive(monkeypatch, make):
    svc = make("database")
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    session = svc.get(sid)
    session.annotation = service_module.AnnotationResult.model_validate(
        {
            "suggestions": [
                {"id": n, "mode": "append_tag", "suggestion": n, "replacement": f"{n}: yes"}
                for n in ("one", "two")
            ]
        }
    )
    svc._save(session)

    met, errors = _race(
        monkeypatch,
        *(lambda n=n: svc.apply_suggestions(sid, [{"id": n}]) for n in ("one", "two")),
    )

    description = svc.get(sid).plan.description
    assert not met and not errors
    assert "one: yes" in description and "two: yes" in description


@pytest.mark.parametrize("pair", ["approve-reject", "discard-discard"])
def test_across_replicas_the_row_and_version_still_refuse(monkeypatch, make, pair):
    first, second = make("database"), make("database")
    sid = _processed(first)
    monkeypatch.setattr(service_module, "notify_completion", lambda _s: None)
    a, b = _PAIRS[pair]

    met, errors = _race(monkeypatch, lambda: a(first, sid), lambda: b(second, sid))

    assert met
    assert len(errors) == 1
    assert isinstance(next(iter(errors.values())), (EmitInProgressError, StaleSessionError))


def test_approve_audits_through_the_session_it_closed(tmp_path, monkeypatch):
    """A closed ``AsyncSession`` opens a new connection when it is used again."""
    models = pytest.importorskip("server.database.models")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'main.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def guard(*_args):
        return SimpleNamespace(source_artifacts={})

    monkeypatch.setattr(pp, "_guard_session", guard)
    monkeypatch.setattr(pp, "_session_dict", lambda session: session)
    monkeypatch.setattr(pp.SERVICE, "approve", lambda *_a, **k: {"by": k["approver_display"]})
    request = SimpleNamespace(state=SimpleNamespace(user={"id": "u1"}), client=None)

    async def _run():
        async with engine.begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)
        async with sessions() as db:
            db.add(models.User(id="u1", name="A User", email="u@x.test", password_hash="h"))  # noqa: S106
            await db.commit()
        async with sessions() as db:
            result = await pp.approve("s1", pp.ApproveBody(approver="a"), request, db)
        async with sessions() as db:
            logged = (await db.execute(select(models.AuditLog))).scalars().all()
        await engine.dispose()
        return result, [row.resource_id for row in logged]

    assert asyncio.run(_run()) == ({"by": "A User"}, ["s1"])
