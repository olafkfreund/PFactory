"""Follow-ups to holding the plan row during a person's action (#1237)."""

from __future__ import annotations

import asyncio
import builtins
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

_ROOT = Path(__file__).resolve().parents[1]
for _dir in ("backend", "web-server"):
    if str(_ROOT / "apps" / _dir) not in sys.path:
        sys.path.append(str(_ROOT / "apps" / _dir))

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from plan import service as service_module  # noqa: E402
from plan.service import EmitInProgressError, PlanService  # noqa: E402
from server.config import get_settings  # noqa: E402
from server.jobstore import (  # noqa: E402
    JobStateStore,
    SlotDenied,
    store as jobstore_module,
)
from server.jobstore.models import JobState  # noqa: E402
from server.routes import plan_pipeline as pp  # noqa: E402


@pytest.fixture
def store(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'jobs.db'}"

    async def _create() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(JobState.__table__.create)
        await engine.dispose()

    asyncio.run(_create())
    job_store = JobStateStore(database_url=url, max_concurrent=1)
    yield job_store
    job_store.close()


def _queued(store: JobStateStore, *job_ids: str) -> None:
    for job_id in job_ids:
        assert store.mirror_unless_running(job_id, service_status="ingested")


def test_a_held_row_takes_no_slot(store):
    _queued(store, "held", "run", "other")
    assert store.try_start("held", capped=False)["granted"]
    assert store.try_start("run")["granted"]  # the only slot is still free
    with pytest.raises(SlotDenied):
        store.try_start("other")


def test_a_run_on_a_once_held_row_takes_a_slot(store):
    _queued(store, "held", "other")
    stamp = store.try_start("held", capped=False)["admission"]["started_at"]
    assert store.mirror_unless_running("held", service_status="ingested", holder=stamp)
    assert store.try_start("held")["granted"]
    with pytest.raises(SlotDenied):
        store.try_start("other")


@pytest.mark.parametrize(
    "admission",
    [
        None,
        {"started_at": "2"},  # a grant with no hold
        {"hold": "1"},  # no start stamp to compare with
        {"started_at": "2", "hold": "1"},  # an old replica's grant after a hold
    ],
)
def test_a_running_row_that_is_not_a_hold_takes_a_slot(store, tmp_path, admission):
    _queued(store, "legacy", "other")
    assert store.try_start("legacy", capped=False)["granted"]
    with sqlite3.connect(tmp_path / "jobs.db") as db:
        changed = db.execute(
            "UPDATE job_states SET admission = ? WHERE job_id = 'legacy'",
            (None if admission is None else json.dumps(admission),),
        ).rowcount
    assert changed == 1
    with pytest.raises(SlotDenied):
        store.try_start("other")


def test_a_grant_in_the_same_clock_tick_drops_the_hold(store, monkeypatch):
    frozen = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(jobstore_module, "_now", lambda: frozen)
    _queued(store, "held", "other")
    stamp = store.try_start("held", capped=False)["admission"]["started_at"]
    assert store.mirror_unless_running("held", service_status="ingested", holder=stamp)
    run = store.try_start("held")["admission"]
    assert run["started_at"] == stamp and "hold" not in run
    with pytest.raises(SlotDenied):
        store.try_start("other")


def _refusal(monkeypatch, changes: dict, flags: dict) -> str:
    monkeypatch.delenv("DATABASE_URL", raising=False)  # CI sets it; no plan store
    for name in ("ISSUE_STAGES_ENABLED", "STAGE_POLLER_ENABLED"):
        monkeypatch.setattr(get_settings(), name, flags.get(name, True))
    service = PlanService(persist=False)
    session = service.ingest_text(
        "# Refund API\nAdd a refund endpoint.\n## Acceptance Criteria\n- A user can ask for one\n"
    )
    session.issue_stage_requested = True
    session.bootstrap_owed = True
    session.repo, session.origin_issue_number = "acme/shop", 7
    for name, value in changes.items():
        setattr(session, name, value)

    with pytest.raises(EmitInProgressError) as refused:
        service.waive(session.session_id, check_ids=["x"], reason="r", waived_by="w")

    return str(refused.value)


def test_refusal_says_retry_when_the_poller_runs_the_setup(monkeypatch):
    message = _refusal(monkeypatch, {}, {})
    assert message.endswith("awaits its first stage setup of acme/shop#7; retry after it")


@pytest.mark.parametrize(
    ("changes", "flags"),
    [
        ({"bootstrap_owed": False}, {}),
        ({"status": "failed"}, {}),
        ({"rejected_text": "x"}, {}),
        ({}, {"ISSUE_STAGES_ENABLED": False}),
        ({}, {"STAGE_POLLER_ENABLED": False}),
    ],
)
def test_refusal_is_neutral_when_the_poller_will_not(monkeypatch, changes, flags):
    message = _refusal(monkeypatch, changes, flags)
    assert "first stage setup of acme/shop#7 has not finished" in message
    assert message.endswith("has not finished")
    assert "retry" not in message


def test_refusal_is_neutral_without_a_web_server(monkeypatch):
    real = builtins.__import__

    def no_web_server(name, *args, **kwargs):
        if name == "server.config":
            raise ImportError(name)
        return real(name, *args, **kwargs)

    session = SimpleNamespace(status="processed")
    monkeypatch.setattr(builtins, "__import__", no_web_server)
    assert service_module._poller_sets_up(session) is False


@pytest.mark.parametrize("missing", ["repo", "origin_issue_number"])
def test_refusal_leaves_out_a_missing_issue_reference(monkeypatch, missing):
    message = _refusal(monkeypatch, {missing: None}, {})
    assert "first stage setup has not finished" in message
    assert "None" not in message and "#" not in message


@pytest.mark.parametrize("route", ["waive", "approve_access"])
def test_route_calls_the_service_off_the_event_loop(monkeypatch, route):
    closed = []

    class _Db:
        async def close(self):
            closed.append(True)

    async def allow(*_args):
        return None

    def call(*_args, **_kwargs):
        assert closed, "the main-pool connection is still checked out"
        with pytest.raises(RuntimeError):  # no running loop in a worker thread
            asyncio.get_running_loop()
        return {"ok": True}

    monkeypatch.setattr(pp, "_guard_session", allow)
    monkeypatch.setattr(pp, "_session_dict", lambda session: session)
    monkeypatch.setattr(pp.SERVICE, route, call)
    body = (
        pp.WaiveBody(check_ids=["x"], reason="r", waived_by="w")
        if route == "waive"
        else pp.ApproveAccessBody(resource="web", approved_by="o", scope="staging")
    )

    assert asyncio.run(getattr(pp, route)("s1", body, None, _Db())) == {"ok": True}
