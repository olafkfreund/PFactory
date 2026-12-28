"""#1308 — a handed-over task is not started a second time."""

# ruff: noqa: PLC0415 - imports must follow the sys.path inserts
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).parent))
# Also puts apps/web-server on sys.path.
from test_refused_assignment_1305 import PLAN, SPEC, _run, _start, env  # noqa: F401

TASK = f"p1:{SPEC}"


async def _assert_start_refused(env: SimpleNamespace) -> None:  # noqa: F811
    """Start answers 409 with our text and runs nothing."""
    from fastapi import HTTPException

    runs, assigns = env.agent.start_task_execution, env.provider.assign_to_user.await_count
    env.agent.start_task_execution = AsyncMock(side_effect=AssertionError("a paid run"))
    with pytest.raises(HTTPException) as refused:
        await _start()
    assert refused.value.status_code == 409
    assert "already handed to Copilot or GitLab Duo" in refused.value.detail
    env.agent.start_task_execution.assert_not_awaited()
    assert env.provider.assign_to_user.await_count == assigns
    env.agent.start_task_execution = runs


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [True, False], ids=["auto-fix", "wizard"])
@pytest.mark.parametrize("answer", [True, None], ids=["assigned", "unknown-answer"])
async def test_start_refuses_a_handed_over_task(
    env: SimpleNamespace,  # noqa: F811
    answer: bool | None,
    queued: bool,
) -> None:
    if not queued:
        env.queue.clear()
    env.provider.assign_to_user.return_value = answer
    assert (await _start())["status"] == "delegated"

    await _assert_start_refused(env)


@pytest.mark.asyncio
async def test_an_assignment_that_raises_is_not_repeated(env: SimpleNamespace) -> None:  # noqa: F811
    """A lost answer does not say whether the agent started."""
    env.queue.clear()
    env.provider.assign_to_user.side_effect = TimeoutError("secret detail")
    with pytest.raises(TimeoutError):
        await _run(env)

    await _assert_start_refused(env)


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [False, NotImplementedError()])
async def test_a_refused_hand_over_can_be_started_again(
    env: SimpleNamespace,  # noqa: F811
    refusal: bool | Exception,
) -> None:
    from server.services.delegation_runner import NotDelegatedError

    env.queue.clear()
    if isinstance(refusal, Exception):
        env.provider.assign_to_user.side_effect = refusal
    else:
        env.provider.assign_to_user.return_value = refusal
    with pytest.raises(NotDelegatedError):
        await _run(env)

    env.provider.assign_to_user.side_effect = None
    env.provider.assign_to_user.return_value = True
    assert (await _start())["status"] == "delegated"


@pytest.mark.asyncio
async def test_an_earlier_queue_entry_counts(env: SimpleNamespace) -> None:  # noqa: F811
    """Handed over before this change: only the queue item says so."""
    env.queue[7].update(status="in_review", delegatedAt="2026-12-01T00:00:00+00:00")

    await _assert_start_refused(env)


@pytest.mark.asyncio
async def test_auto_fix_start_refuses_and_keeps_the_queue_item(
    env: SimpleNamespace,  # noqa: F811
) -> None:
    from fastapi import HTTPException
    from server.routes import auto_fix

    await _run(env)
    before = dict(env.queue[7])

    with pytest.raises(HTTPException) as refused:
        await auto_fix.start_auto_fix_one("p1", 7)

    assert refused.value.status_code == 409
    assert "already handed to Copilot or GitLab Duo" in refused.value.detail
    assert env.queue[7] == before
    env.provider.assign_to_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_second_start_during_the_hand_over_is_refused(
    env: SimpleNamespace,  # noqa: F811
) -> None:
    from server.services.delegation_runner import AlreadyDelegatedError

    env.queue.clear()
    entered, go = asyncio.Event(), asyncio.Event()

    async def slow(_number: str) -> list[SimpleNamespace]:
        entered.set()
        await asyncio.wait_for(go.wait(), timeout=1)
        return []

    env.provider.fetch_comments = slow  # after the planner, before the assignment
    first = asyncio.create_task(_run(env))
    await asyncio.wait_for(entered.wait(), timeout=1)

    await _assert_start_refused(env)
    with pytest.raises(AlreadyDelegatedError):
        await _run(env)

    go.set()
    assert (await first)["status"] == "delegated"
    env.provider.assign_to_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_other_path_builds_a_handed_over_task(env: SimpleNamespace) -> None:  # noqa: F811
    """Recover, plan approval and Auto-Fix all start through this method."""
    from server.services.agent_service import AgentService
    from server.services.delegation_runner import AlreadyDelegatedError

    await _run(env)

    with pytest.raises(AlreadyDelegatedError):
        await AgentService().start_task_execution(task_id=TASK, project_path=env.path, spec_id=SPEC)


def _real_service(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    retried: bool,
    code: int = 0,
    model_fallback: bool = False,
) -> tuple[Any, list[asyncio.Task[None]]]:
    """The real monitor and status writer around a stand-in subprocess."""
    from server.services.agent_service import AgentService

    service = AgentService()
    monitors: list[asyncio.Task[None]] = []

    def process(code: int) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=code, wait=AsyncMock(return_value=code), stdout=None, stderr=None
        )

    async def start(task_id: str, *_args: Any, **kwargs: Any) -> Any:
        (env.spec_dir / "test_plan.json").write_text(json.dumps(PLAN))
        proc = process(1 if retried or model_fallback else code)
        service.running_tasks[task_id] = proc  # type: ignore[assignment]
        service._task_profiles[task_id] = {"attempt": 1, "profileId": "a"}
        if model_fallback:
            service._task_profiles[task_id]["model"] = "codex-mini"
        cmd = ["run.py"]
        if kwargs.get("stop_after_planning"):
            cmd.append("--stop-after-planning")
        monitors.append(
            asyncio.create_task(
                service._monitor_process(task_id, proc, env.path, SPEC, cmd, {"A": "b"})  # type: ignore[arg-type]
            )
        )
        return proc

    async def later() -> int:
        await asyncio.sleep(0.3)  # longer than the runner's poll, as a real retry is
        return 0

    retry = process(0)
    retry.wait = later
    monkeypatch.setattr(service, "start_task_execution", start)
    monkeypatch.setattr(service, "_sync_worktree_files", AsyncMock())
    monkeypatch.setattr(service, "_process_output", AsyncMock())
    monkeypatch.setattr(service, "_emit_progress", AsyncMock())
    monkeypatch.setattr(service, "_is_early_failure", lambda *_a: True)
    monkeypatch.setattr(service, "_should_retry_with_failover", lambda: True)
    monkeypatch.setattr(service, "_retry_task_with_profile", AsyncMock(return_value=retry))
    monkeypatch.setattr(service, "_retry_task_with_fallback_model", AsyncMock(return_value=retry))
    monkeypatch.setattr("server.services.agent_service.get_agent_service", lambda: service)
    return service, monitors


@pytest.mark.asyncio
@pytest.mark.parametrize("run", ["first", "failover", "fallback"])
async def test_a_planner_run_does_not_end_as_completed(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    run: str,
) -> None:
    from server.routes.tasks import spec_to_task
    from server.services.task_models import TaskPhase

    service, monitors = _real_service(
        env, monkeypatch, run == "failover", model_fallback=run == "fallback"
    )

    assert (await _run(env))["status"] == "delegated"
    await asyncio.wait_for(asyncio.gather(*monitors), timeout=1)

    assert json.loads((env.spec_dir / "test_plan.json").read_text())["status"] == "backlog"
    task = spec_to_task("p1", env.spec_dir)
    assert (task.status, task.review_reason) == ("backlog", None)
    phases = [c.args[0].phase for c in service._emit_progress.await_args_list]
    assert TaskPhase.COMPLETED not in phases


@pytest.mark.asyncio
async def test_a_build_still_ends_as_completed(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A planner run earlier on the same task does not silence the next build."""
    service, monitors = _real_service(env, monkeypatch, False)
    done = {"phases": [{"name": "p", "subtasks": [{"id": "1", "status": "completed"}]}]}
    await service.start_task_execution(TASK, env.path, SPEC, stop_after_planning=True)
    await asyncio.wait_for(monitors[0], timeout=1)

    await service.start_task_execution(TASK, env.path, SPEC)
    (env.spec_dir / "test_plan.json").write_text(json.dumps(done))
    await asyncio.wait_for(monitors[1], timeout=1)

    assert service._emit_progress.await_count == 1
    assert json.loads((env.spec_dir / "test_plan.json").read_text())["status"] != "backlog"


@pytest.mark.asyncio
async def test_a_failed_planner_still_ends_failed(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from server.services.delegation_runner import NotDelegatedError

    service, monitors = _real_service(env, monkeypatch, False, code=1)
    monkeypatch.setattr(service, "_should_retry_with_failover", lambda: False)

    with pytest.raises(NotDelegatedError):
        await _run(env)
    await asyncio.wait_for(asyncio.gather(*monitors), timeout=1)

    from server.routes.tasks import spec_to_task

    task = spec_to_task("p1", env.spec_dir)
    assert (task.status, task.review_reason) == ("human_review", "errors")


def _yielding(env: SimpleNamespace) -> None:  # noqa: F811
    """Make the hand-over give the loop away, so a second call really overlaps."""

    async def comments(_number: str) -> list[SimpleNamespace]:
        await asyncio.sleep(0.05)
        return []

    env.provider.fetch_comments = comments


def _count_runs(env: SimpleNamespace) -> list[str]:  # noqa: F811
    runs: list[str] = []
    start = env.agent.start_task_execution

    async def counted(**kwargs: Any) -> Any:
        runs.append(kwargs["task_id"])
        return await start(**kwargs)

    env.agent.start_task_execution = counted
    return runs


@pytest.mark.asyncio
async def test_two_start_clicks_at_once(env: SimpleNamespace) -> None:  # noqa: F811
    from fastapi import HTTPException

    _yielding(env)
    runs = _count_runs(env)

    results = await asyncio.gather(_start(), _start(), return_exceptions=True)

    refused = [r for r in results if isinstance(r, HTTPException)]
    assert [r.status_code for r in refused] == [409]
    assert [r["status"] for r in results if isinstance(r, dict)] == ["delegated"]
    assert runs == [TASK]
    env.provider.assign_to_user.assert_awaited_once()


@pytest.mark.asyncio
async def test_two_auto_fix_clicks_at_once_make_one_spec(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from server.services import auto_fix_service
    from server.services.delegation_runner import AlreadyDelegatedError

    async def fetch_issue(number: str) -> SimpleNamespace:
        await asyncio.sleep(0.05)
        return SimpleNamespace(
            number=int(number), title="t", body="b", state="open", labels=[], url="u"
        )

    env.provider.fetch_issue = fetch_issue
    monkeypatch.setattr(env.agent, "start_task_execution", AsyncMock())

    results = await asyncio.gather(
        auto_fix_service.start_auto_fix("p1", 9),
        auto_fix_service.start_auto_fix("p1", 9),
        return_exceptions=True,
    )

    assert sum(isinstance(r, AlreadyDelegatedError) for r in results) == 1
    assert len(list((env.path / ".pfactory" / "specs").glob("*-gh9-*"))) == 1


@pytest.mark.asyncio
async def test_start_marks_the_queue_item_while_it_plans(
    env: SimpleNamespace,  # noqa: F811
) -> None:
    env.queue[7].update(status="failed", error="old")
    seen: list[dict[str, Any]] = []

    async def comments(_number: str) -> list[SimpleNamespace]:
        seen.append(dict(env.queue[7]))
        return []

    env.provider.fetch_comments = comments

    await _start()

    assert (seen[0]["status"], seen[0]["error"]) == ("planning", None)


@pytest.mark.asyncio
async def test_a_claim_of_a_dead_process_is_free(env: SimpleNamespace) -> None:  # noqa: F811
    code = (
        "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
        "fcntl.flock(f, fcntl.LOCK_EX); print(flush=True); time.sleep(30)"
    )
    owner = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        code,
        str(env.spec_dir / "delegation.lock"),
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        assert owner.stdout is not None
        await asyncio.wait_for(owner.stdout.readline(), timeout=5)
        queue = dict(env.queue[7])
        await _assert_start_refused(env)
        assert env.queue[7] == queue
    finally:
        owner.kill()
        await owner.wait()

    assert (await _start())["status"] == "delegated"


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["running", "started-meanwhile"])
async def test_a_hand_over_never_joins_another_run(
    env: SimpleNamespace,  # noqa: F811
    how: str,
) -> None:
    from fastapi import HTTPException

    proc = SimpleNamespace(returncode=None, terminate=lambda: None, wait=AsyncMock())
    if how == "running":
        env.agent.running_tasks[TASK] = proc
    else:

        async def start(**_kwargs: Any) -> Any:
            env.agent.running_tasks[TASK] = proc
            raise ValueError(f"Task {TASK} is already running")

        env.agent.start_task_execution = start
    env.agent.stop_task = AsyncMock()

    with pytest.raises(HTTPException) as refused:
        await _start()

    assert refused.value.status_code == 409
    assert "already going" in refused.value.detail
    env.agent.stop_task.assert_not_awaited()
    env.provider.assign_to_user.assert_not_awaited()


async def _poll_after_a_day(env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The tracker's round, 24 h after the hand-over, with no PR."""
    from server.services import auto_fix_service, delegation_tracker

    def upsert(_project: str, item: dict[str, Any], *, expected: Any = None) -> bool:
        if expected is not None and env.queue.get(item["issueNumber"]) != expected:
            return False
        env.queue[item["issueNumber"]] = item
        return True

    monkeypatch.setattr(auto_fix_service, "_upsert_queue_item", upsert)
    monkeypatch.setattr(delegation_tracker, "_emit_status", AsyncMock())
    env.provider.provider_type = "github"
    env.provider.fetch_prs = AsyncMock(return_value=[])
    env.queue[7]["delegatedAt"] = "2000-01-01T00:00:00+00:00"
    await delegation_tracker.scan_delegated_tasks("p1")


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [True, False], ids=["auto-fix", "wizard"])
async def test_a_declined_hand_over_can_be_started_again(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    queued: bool,
) -> None:
    """A Start without a queue item gets one, or the tracker could not decline it."""
    if not queued:
        env.queue.clear()
    assert (await _start())["status"] == "delegated"
    assert (env.queue[7]["status"], env.queue[7]["specId"]) == ("delegated", SPEC)

    await _poll_after_a_day(env, monkeypatch)

    assert env.queue[7]["status"] == "declined"
    assert not (env.spec_dir / "delegation.json").exists()
    assert (await _start())["status"] == "delegated"
    assert env.provider.assign_to_user.await_count == 2
    await _assert_start_refused(env)


@pytest.mark.asyncio
async def test_the_tracker_leaves_a_claimed_task_for_the_next_round(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from server.services.delegation_runner import claim

    await _run(env)
    with claim(env.spec_dir):
        await _poll_after_a_day(env, monkeypatch)

    assert env.queue[7]["status"] == "delegated"
    assert (env.spec_dir / "delegation.json").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("delegate", [True, False], ids=["hand-over", "build"])
async def test_auto_fix_starts_a_declined_task_again(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    delegate: bool,
) -> None:
    from server.services import auto_fix_service
    from server.services.delegation_runner import handed_over

    await _run(env)
    await _poll_after_a_day(env, monkeypatch)
    if not delegate:
        (env.spec_dir / "requirements.json").write_text("{}")
        env.agent.start_task_execution = AsyncMock()

    result = await auto_fix_service.start_auto_fix("p1", 7)

    assert result["status"] == ("delegated" if delegate else "started")
    assert handed_over("p1", SPEC, env.spec_dir) is delegate


@pytest.mark.asyncio
@pytest.mark.parametrize("delegate", [True, False], ids=["hand-over", "build"])
async def test_auto_fix_writes_the_queue_item_only_under_the_claim(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    delegate: bool,
) -> None:
    from server.services import auto_fix_service
    from server.services.delegation_runner import AlreadyDelegatedError, claim, handing_over

    if not delegate:
        (env.spec_dir / "requirements.json").write_text("{}")
        env.agent.start_task_execution = AsyncMock()
    env.queue[7].update(status="planning", delegatedAt="winner")
    before = dict(env.queue[7])

    with claim(env.spec_dir), pytest.raises(AlreadyDelegatedError):
        await auto_fix_service.start_auto_fix("p1", 7)
    assert env.queue[7] == before

    upsert = auto_fix_service._upsert_queue_item
    held: list[bool] = []

    def checked(project: str, item: dict[str, Any]) -> bool:
        held.append(handing_over(env.spec_dir))
        return upsert(project, item)

    monkeypatch.setattr(auto_fix_service, "_upsert_queue_item", checked)
    await auto_fix_service.start_auto_fix("p1", 7)
    assert held and all(held)


def _routes(env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from server.routes import execution, tasks

    monkeypatch.setattr(execution, "emit_task_status", AsyncMock())
    monkeypatch.setattr(execution, "_refresh_board", lambda *_a: None)
    monkeypatch.setattr(tasks, "load_projects", lambda: {"p1": {"path": str(env.path)}})
    env.agent.start_task_execution = AsyncMock(side_effect=AssertionError("a paid run"))
    env.agent.stop_task = AsyncMock(side_effect=AssertionError("stopped a run"))


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["recover", "approve", "spec-creation"])
async def test_no_path_writes_on_a_handed_over_task(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    from fastapi import HTTPException
    from server.routes import execution, tasks
    from server.services.agent_service import AgentService
    from server.services.delegation_runner import AlreadyDelegatedError

    await _run(env)
    _routes(env, monkeypatch)

    def files() -> dict[str, bytes]:
        return {f.name: f.read_bytes() for f in env.spec_dir.iterdir()}

    before = files()
    if path == "spec-creation":
        with pytest.raises(AlreadyDelegatedError):
            await AgentService().start_spec_creation(TASK, env.path, "t", "d")
    else:
        call = execution.recover_task if path == "recover" else tasks.approve_plan
        with pytest.raises(HTTPException) as refused:
            await call(TASK)
        assert refused.value.status_code == 409
    assert files() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", ["raised", "server-stopped"])
async def test_recover_releases_an_unconfirmed_hand_over(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    lost: str,
) -> None:
    from fastapi import HTTPException
    from server.routes import execution
    from server.routes.tasks import spec_to_task

    _, monitors = _real_service(env, monkeypatch, False)
    # A stopped server runs no handler either: CancelledError is not caught.
    error = TimeoutError() if lost == "raised" else asyncio.CancelledError()
    env.provider.assign_to_user.side_effect = error
    with pytest.raises(type(error)):
        await _run(env)
    await asyncio.wait_for(asyncio.gather(*monitors), timeout=1)

    # in_progress with no process is what makes the card offer Recover.
    assert spec_to_task("p1", env.spec_dir).status == "in_progress"
    assert "then use Recover" in (env.spec_dir / "task_logs.json").read_text()
    with pytest.raises(HTTPException) as refused:
        await _start()
    assert "Check the issue first, then use Recover" in refused.value.detail

    _routes(env, monkeypatch)
    request = execution.RecoverTaskRequest(autoRestart=True)  # what the card sends
    result = (await execution.recover_task(TASK, request))["data"]

    assert (result["autoRestarted"], result["newStatus"]) == (False, "backlog")
    env.agent.start_task_execution.assert_not_awaited()
    assert not (env.spec_dir / "delegation.json").exists()


@pytest.mark.asyncio
async def test_recover_holds_the_claim_while_it_checks_and_releases(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from server.routes import execution
    from server.services.delegation_runner import claim, handing_over

    env.provider.assign_to_user.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await _run(env)
    _routes(env, monkeypatch)
    marker = env.spec_dir / "delegation.json"

    # A start holds the claim: nothing is released.
    with claim(env.spec_dir), pytest.raises(HTTPException) as refused:
        await execution.recover_task(TASK)
    assert refused.value.status_code == 409
    assert marker.exists()

    held: list[bool] = []
    check, unlink = execution.unconfirmed, Path.unlink  # type: ignore[attr-defined]

    def checked(*args: Any) -> bool:
        held.append(handing_over(env.spec_dir))
        return check(*args)

    def removed(path: Path, missing_ok: bool = False) -> None:
        held.append(handing_over(env.spec_dir))
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(execution, "unconfirmed", checked)
    monkeypatch.setattr(Path, "unlink", removed)
    await execution.recover_task(TASK)
    assert held == [True, True]


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["", '{"delegatedAt": "x', "[]", "{}"])
async def test_an_unreadable_marker_blocks_and_is_not_released(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    content: str,
) -> None:
    from fastapi import HTTPException
    from server.routes import execution

    marker = env.spec_dir / "delegation.json"
    marker.write_text(content)
    await _assert_start_refused(env)
    _routes(env, monkeypatch)

    with pytest.raises(HTTPException) as refused:
        await execution.recover_task(TASK)

    assert refused.value.status_code == 409
    assert marker.read_text() == content


@pytest.mark.asyncio
async def test_the_marker_is_replaced_whole(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write that dies half way leaves the record from before it."""
    import os

    replace = os.replace

    def dies_on_confirm(source: str, target: Path) -> None:
        if (
            str(target).endswith("delegation.json")
            and '"confirmed": true' in Path(source).read_text()
        ):
            raise OSError("disk")
        replace(source, target)

    monkeypatch.setattr(os, "replace", dies_on_confirm)
    with pytest.raises(OSError, match="disk"):
        await _run(env)

    assert json.loads((env.spec_dir / "delegation.json").read_text())["confirmed"] is False
