"""#1305 — a refused assignment, or a run without a plan, is not reported as delegated."""

# ruff: noqa: PLC0415 - server imports must follow the sys.path insert below
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

_WEB_SERVER = Path(__file__).parent.parent / "apps" / "web-server"
if str(_WEB_SERVER) not in sys.path:
    sys.path.insert(0, str(_WEB_SERVER))

SPEC = "001-gh7-x"
PLAN = {"phases": [{"name": "p", "subtasks": [{"id": "1", "description": "do it"}]}]}


class Proc:
    """A planner subprocess; leaving ``wait`` is where the monitor lets go of it."""

    def __init__(self, agent: Agent, task_id: str, returncode: int = 0) -> None:
        self.agent, self.task_id, self.returncode = agent, task_id, returncode
        self.hang = False
        self.killed = False
        self.retry: Proc | None = None

    async def wait(self) -> int:
        if self.hang and not self.killed:
            await asyncio.sleep(60)
        if self.retry is None:
            self.agent.running_tasks.pop(self.task_id, None)
        else:
            self.agent.running_tasks[self.task_id] = self.retry
        return self.returncode

    def kill(self) -> None:
        self.killed = True


class Agent:
    def __init__(self, spec_dir: Path) -> None:
        self.spec_dir = spec_dir
        self.plan: dict[str, Any] | None = PLAN
        self.returncode = 0
        self.hang = False
        self.retry = False
        self.running_tasks: dict[str, Proc] = {}
        self._task_profiles: dict[str, dict[str, Any]] = {}
        self._update_plan_status = AsyncMock()
        self._save_board_now = AsyncMock()

    async def start_task_execution(self, **kwargs: Any) -> Proc:
        assert kwargs["stop_after_planning"] is True
        task_id = kwargs["task_id"]
        if self.plan is not None:
            (self.spec_dir / "test_plan.json").write_text(json.dumps(self.plan))
        proc = Proc(self, task_id, self.returncode)
        proc.hang = self.hang
        if self.retry:
            proc.returncode, proc.retry = 1, Proc(self, task_id)
        self.running_tasks[task_id] = proc
        return proc

    def is_running(self, task_id: str) -> bool:
        return task_id in self.running_tasks

    async def is_running_anywhere(self, task_id: str) -> bool:
        return self.is_running(task_id)


class Provider:
    def __init__(self) -> None:
        self.comments: list[SimpleNamespace] = []
        self.assign_to_user = AsyncMock(return_value=True)

    async def fetch_comments(self, _number: str) -> list[SimpleNamespace]:
        return self.comments

    async def add_comment(self, _number: str, body: str) -> None:
        self.comments.append(SimpleNamespace(id="1", body=body))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    from server.routes import execution
    from server.services import auto_fix_service

    spec_dir = tmp_path / ".pfactory" / "specs" / SPEC
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text("# x\n")
    (spec_dir / "requirements.json").write_text(
        json.dumps({"metadata": {"enableDelegation": True, "githubIssueNumber": 7}})
    )
    projects = {
        "p1": {"path": str(tmp_path), "settings": {"gitProvider": "github"}},
    }
    queue: dict[int, dict[str, Any]] = {}
    agent = Agent(spec_dir)
    provider = Provider()
    status = AsyncMock()

    def upsert(_project: str, item: dict[str, Any]) -> bool:
        queue[item["issueNumber"]] = item
        return True

    monkeypatch.setattr("server.routes.projects.load_projects", lambda: projects)
    monkeypatch.setattr(execution, "load_projects", lambda: projects)
    monkeypatch.setattr(execution, "resolve_project_path", lambda _p: tmp_path)
    monkeypatch.setattr(execution, "get_agent_service", lambda: agent)
    monkeypatch.setattr("server.services.agent_service.get_agent_service", lambda: agent)
    monkeypatch.setattr("server.websockets.events.emit_task_status", status)
    monkeypatch.setattr("server.websockets.events.broadcast_event", AsyncMock())
    monkeypatch.setattr("server.routes.tasks._refresh_board", lambda *_a: None)
    monkeypatch.setattr(auto_fix_service, "_provider_for", lambda _p: provider)
    monkeypatch.setattr(auto_fix_service, "get_queue", lambda _p: list(queue.values()))
    monkeypatch.setattr(auto_fix_service, "_upsert_queue_item", upsert)
    upsert("p1", {"issueNumber": 7, "specId": SPEC, "status": "planning"})
    return SimpleNamespace(
        path=tmp_path,
        spec_dir=spec_dir,
        agent=agent,
        provider=provider,
        status=status,
        queue=queue,
    )


async def _run(env: SimpleNamespace) -> dict[str, Any]:
    from server.services.delegation_runner import run_delegation

    result: dict[str, Any] = await run_delegation(
        project_id="p1",
        project_path=env.path,
        spec_id=SPEC,
        issue_number=7,
        provider=env.provider,
    )
    return result


def _assert_not_delegated(env: SimpleNamespace, why: str) -> None:
    assert env.queue[7]["status"] == "failed"
    assert why in env.queue[7]["error"]
    assert why in (env.spec_dir / "task_logs.json").read_text()
    assert [c.args[1] for c in env.status.await_args_list][-1] == "human_review"
    assert "delegated" not in [c.args[1] for c in env.status.await_args_list]
    assert env.agent._update_plan_status.await_args.args[2] == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [False, NotImplementedError("secret detail")])
async def test_a_refusal_is_not_a_delegation(
    env: SimpleNamespace, refusal: bool | Exception
) -> None:
    from server.services.delegation_runner import NotDelegatedError

    if isinstance(refusal, Exception):
        env.provider.assign_to_user.side_effect = refusal
    else:
        env.provider.assign_to_user.return_value = refusal
    with pytest.raises(NotDelegatedError):
        await _run(env)
    _assert_not_delegated(env, "did not accept the assignment")
    assert "secret detail" not in env.queue[7]["error"]
    assert len(env.provider.comments) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [True, None, 0, ""])
async def test_any_other_answer_counts(env: SimpleNamespace, answer: object) -> None:
    env.provider.assign_to_user.return_value = answer
    assert (await _run(env))["copilotAssigned"] is True
    assert env.queue[7]["status"] == "delegated"
    assert env.queue[7]["delegatedAt"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("returncode", "plan", "why"),
    [
        (1, PLAN, "exited with code 1"),
        (0, None, "did not produce a plan"),
        (0, {"phases": []}, "did not produce a plan"),
    ],
)
async def test_no_plan_is_not_a_delegation(
    env: SimpleNamespace, returncode: int, plan: dict[str, Any] | None, why: str
) -> None:
    from server.services.delegation_runner import NotDelegatedError

    env.agent.returncode, env.agent.plan = returncode, plan
    with pytest.raises(NotDelegatedError):
        await _run(env)
    _assert_not_delegated(env, why)
    env.provider.assign_to_user.assert_not_awaited()
    assert env.provider.comments == []


@pytest.mark.asyncio
async def test_a_timed_out_planner_is_killed_and_not_retried(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from server.services import delegation_runner

    monkeypatch.setattr(delegation_runner, "PLANNER_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(delegation_runner, "MONITOR_TIMEOUT_SECONDS", 0.2)
    env.agent.hang = True
    with pytest.raises(delegation_runner.NotDelegatedError):
        await _run(env)
    _assert_not_delegated(env, "did not finish")
    env.provider.assign_to_user.assert_not_awaited()
    # The monitor retries a failed run only on attempt 1.
    assert env.agent._task_profiles[f"p1:{SPEC}"]["attempt"] == 2


@pytest.mark.asyncio
async def test_the_monitors_retry_is_the_run_that_counts(env: SimpleNamespace) -> None:
    env.agent.retry = True
    assert (await _run(env))["status"] == "delegated"


@pytest.mark.asyncio
async def test_auto_fix_can_start_again_after_a_refusal(env: SimpleNamespace) -> None:
    from server.services import auto_fix_service
    from server.services.delegation_runner import NotDelegatedError

    env.provider.assign_to_user.return_value = False
    with pytest.raises(NotDelegatedError):
        await auto_fix_service.start_auto_fix("p1", 7)
    assert env.queue[7]["status"] == "failed"

    env.provider.assign_to_user.return_value = None
    assert (await auto_fix_service.start_auto_fix("p1", 7))["status"] == "delegated"
    assert env.queue[7]["status"] == "delegated"
    assert len(env.provider.comments) == 1


@pytest.mark.asyncio
async def test_a_success_clears_the_old_error(env: SimpleNamespace) -> None:
    env.queue[7]["error"] = "Not delegated: earlier"
    await _run(env)
    assert env.queue[7]["error"] is None


async def _start() -> dict[str, Any]:
    from server.routes import execution

    result: dict[str, Any] = await execution.start_task(
        f"p1:{SPEC}",
        execution.StartTaskRequest(),
        SimpleNamespace(state=SimpleNamespace()),
    )
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [PLAN, None], ids=["refused", "planner-failed"])
async def test_start_hands_over_again(env: SimpleNamespace, plan: dict[str, Any] | None) -> None:
    """The flags of an Auto-Fix task are only in requirements.json."""
    from fastapi import HTTPException

    env.agent.plan = plan
    env.provider.assign_to_user.return_value = False
    if plan is None:  # what the monitor leaves of a failed planner
        (env.spec_dir / "test_plan.json").write_text('{"status": "failed"}')
    with pytest.raises(HTTPException) as refused:
        await _start()
    assert refused.value.status_code == 502
    assert refused.value.detail == "Not delegated. The task says why."

    env.agent.plan = PLAN
    env.provider.assign_to_user.return_value = True
    assert (await _start())["status"] == "delegated"
    assert env.queue[7]["status"] == "delegated"
    assert len(env.provider.comments) == 1


@pytest.mark.asyncio
async def test_the_auto_fix_start_route_answers_502_with_our_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from server.routes import auto_fix
    from server.services.delegation_runner import NotDelegatedError

    monkeypatch.setattr(
        auto_fix.auto_fix_service,
        "start_auto_fix",
        AsyncMock(side_effect=NotDelegatedError("inner")),
    )
    with pytest.raises(HTTPException) as refused:
        await auto_fix.start_auto_fix_one("p1", 7)
    assert refused.value.status_code == 502
    assert refused.value.detail == "Not delegated. The task says why."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plan_text",
    [None, "{}", '{"status": "in_progress", "phases": []}'],
    ids=["no-file", "empty", "no-phases"],
)
async def test_a_failure_survives_a_reload(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, plan_text: str | None
) -> None:
    """Real writers: the task log, the plan status and the board row."""
    from server.routes.tasks import spec_to_task
    from server.services import task_log_store
    from server.services.agent_service import AgentService
    from server.services.delegation_runner import NotDelegatedError

    logged, boards = AsyncMock(), AsyncMock()
    monkeypatch.setattr(task_log_store, "enabled", lambda: True)
    monkeypatch.setattr(task_log_store, "write", logged)
    monkeypatch.setattr(task_log_store, "save_board", boards)
    real = AgentService()
    env.agent._update_plan_status = real._update_plan_status
    env.agent._save_board_now = real._save_board_now
    env.agent.plan = None
    if plan_text is not None:
        (env.spec_dir / "test_plan.json").write_text(plan_text)

    with pytest.raises(NotDelegatedError):
        await _run(env)

    task = spec_to_task("p1", env.spec_dir)
    assert (task.status, task.review_reason) == ("human_review", "errors")
    assert logged.await_args_list[0].args[0] == f"p1:{SPEC}"
    assert "did not produce a plan" in str(logged.await_args_list)
    assert boards.await_args is not None
    record = boards.await_args.args[2]["task"]
    assert boards.await_args.args[:2] == (f"p1:{SPEC}", "p1")
    assert (record["status"], record["review_reason"]) == ("human_review", "errors")


@pytest.mark.asyncio
async def test_the_real_monitor_does_not_continue_a_planner_run(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from server.services.agent_service import AgentService

    service = AgentService()
    starts: list[dict[str, Any]] = []
    monitors: list[asyncio.Task[None]] = []

    async def start(**kwargs: Any) -> Any:
        starts.append(kwargs)
        (env.spec_dir / "test_plan.json").write_text(json.dumps(PLAN))
        proc = SimpleNamespace(returncode=0, wait=AsyncMock(return_value=0))
        service.running_tasks[kwargs["task_id"]] = proc
        cmd = ["run.py"]
        if kwargs.get("stop_after_planning"):
            cmd.append("--stop-after-planning")
        monitors.append(
            asyncio.create_task(
                service._monitor_process(kwargs["task_id"], proc, env.path, SPEC, cmd, {"A": "b"})
            )
        )
        return proc

    monkeypatch.setattr(service, "start_task_execution", start)
    monkeypatch.setattr(service, "_sync_worktree_files", AsyncMock())
    monkeypatch.setattr("server.services.agent_service.get_agent_service", lambda: service)

    assert (await _run(env))["status"] == "delegated"
    await asyncio.gather(*monitors)
    assert [s.get("stop_after_planning") for s in starts] == [True]


@pytest.mark.asyncio
@pytest.mark.parametrize("delegation", [False, True], ids=["ordinary", "no-spec"])
async def test_start_creates_a_missing_spec_only_when_not_delegated(
    env: SimpleNamespace, delegation: bool
) -> None:
    """A delegated task without a spec.md is refused (#1312), never built here."""
    if delegation:
        (env.spec_dir / "spec.md").unlink()
    else:
        (env.spec_dir / "requirements.json").write_text('{"metadata": {}}')
    env.agent.start_spec_creation = AsyncMock()

    if delegation:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as refused:
            await _start()
        assert refused.value.status_code == 409
    else:
        await _start()

    assert env.agent.start_spec_creation.await_count == (0 if delegation else 1)
    env.provider.assign_to_user.assert_not_awaited()
