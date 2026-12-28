"""#1312 — the wizard's "delegate" box is kept, and never turns into a local run."""

# Imports of server modules must follow the sys.path inserts.
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent))
# Also puts apps/web-server on sys.path.
from test_agent_monitor_characterization import FakeProc  # noqa: I001 - path first
from test_delegation_follow import _pr, _provider
from test_refused_assignment_1305 import Agent, Provider

from server.background import delegation_follow
from server.routes import execution, projects, tasks
from server.services import auto_fix_service, project_paths
from server.services.agent_service import AgentService
from server.services.task_log_writer import TaskPhase

# What the wizard sends with the box ticked.
WIZARD = {"sourceType": "manual", "enableDelegation": True}
LINKED = WIZARD | {"githubIssueNumber": 7}


class Env:
    """A real registry and spec folders; the agents and the provider are stand-ins."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.file = root / "projects.json"
        self.provider = Provider()
        self.agent = Agent(root)
        self.agent.is_running_anywhere = AsyncMock(return_value=False)  # type: ignore[attr-defined]
        self.local_run = AsyncMock()
        self.set_provider("github")

    def set_provider(self, name: str) -> None:
        project = {"path": str(self.root), "settings": {"gitProvider": name}}
        self.file.write_text(json.dumps({"p1": project}))

    async def create(self, metadata: dict[str, Any]) -> Path:
        """The route the wizard posts to."""
        body = projects.TaskCreateRequest(title="Add a thing", description="d", metadata=metadata)
        await projects.create_project_task("p1", body)
        [spec_dir] = [p for p in (self.root / ".pfactory" / "specs").iterdir() if p.is_dir()]
        self.agent.spec_dir = spec_dir
        return spec_dir

    async def start(self, spec_dir: Path) -> dict[str, Any]:
        return await execution.start_task(
            f"p1:{spec_dir.name}",
            execution.StartTaskRequest(),
            MagicMock(state=SimpleNamespace(user=None)),
        )

    async def refused(self, spec_dir: Path) -> str:
        with pytest.raises(execution.HTTPException) as refused:
            await self.start(spec_dir)
        assert refused.value.status_code == 409
        return str(refused.value.detail)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    env = Env(tmp_path)
    planner = env.agent.start_task_execution

    async def run(**kwargs: Any) -> Any:
        if kwargs.get("stop_after_planning"):
            return await planner(**kwargs)
        return await env.local_run(**kwargs)

    monkeypatch.setattr(env.agent, "start_task_execution", run)
    monkeypatch.setattr(project_paths, "get_projects_file", lambda: env.file)
    monkeypatch.setattr(auto_fix_service, "_provider_for", lambda _p: env.provider)
    monkeypatch.setattr(tasks, "require_project_role", AsyncMock())
    monkeypatch.setattr(tasks, "_refresh_board", MagicMock())
    monkeypatch.setattr(execution, "_refresh_board", MagicMock())
    monkeypatch.setattr(execution, "get_agent_service", lambda: env.agent)
    monkeypatch.setattr(execution, "emit_task_status", AsyncMock())
    monkeypatch.setattr(execution.run_leases, "is_active", AsyncMock(return_value=False))
    monkeypatch.setattr("server.services.agent_service.get_agent_service", lambda: env.agent)
    monkeypatch.setattr("server.websockets.events.emit_task_status", AsyncMock())
    monkeypatch.setattr("server.websockets.events.broadcast_event", AsyncMock())
    return env


def _metadata(spec_dir: Path) -> dict[str, Any]:
    return dict(auto_fix_service._read_task_metadata(spec_dir))


@pytest.mark.asyncio
async def test_the_wizard_route_keeps_the_choice_and_the_board_shows_it(env: Env) -> None:
    spec_dir = await env.create(WIZARD)

    saved = json.loads((spec_dir / "requirements.json").read_text())["metadata"]
    assert saved["enableDelegation"] is True
    assert tasks.TaskMetadata(**saved).model_dump()["enableDelegation"] is True


@pytest.mark.asyncio
async def test_the_other_create_route_keeps_the_choice(env: Env) -> None:
    body = tasks.TaskCreate(project_id="p1", title="t", description="d", metadata=WIZARD)

    await tasks.create_task(MagicMock(state=SimpleNamespace(user=None)), body, db=MagicMock())

    [saved] = (env.root / ".pfactory" / "specs").glob("*/requirements.json")
    assert json.loads(saved.read_text())["metadata"]["enableDelegation"] is True


@pytest.mark.asyncio
async def test_update_keeps_the_choice_only_when_sent(env: Env) -> None:
    spec_dir = await env.create(WIZARD)
    task_id = f"p1:{spec_dir.name}"
    (spec_dir / "task_metadata.json").write_text(json.dumps({"enableDelegation": True}))

    await tasks.update_task(task_id, tasks.TaskUpdate(metadata={"priority": "high"}))
    assert _metadata(spec_dir)["enableDelegation"] is True

    await tasks.update_task(task_id, tasks.TaskUpdate(metadata={"enableDelegation": False}))
    assert _metadata(spec_dir)["enableDelegation"] is False


@pytest.mark.asyncio
async def test_start_hands_over_and_the_server_follows(env: Env) -> None:
    spec_dir = await env.create(LINKED)

    assert (await env.start(spec_dir))["status"] == "delegated"
    assert "already handed" in await env.refused(spec_dir)

    [item] = auto_fix_service.get_queue("p1")
    assert (item["status"], item["specId"]) == ("delegated", spec_dir.name)
    env.provider.assign_to_user.assert_awaited_once()
    env.local_run.assert_not_awaited()

    # The Auto-Fix round does not import the issue as a new task.
    issues = [SimpleNamespace(number=7, title="t", body="", state="open", labels=[], url="u")]
    env.provider.fetch_issues = AsyncMock(return_value=issues)  # type: ignore[attr-defined]
    assert await auto_fix_service.check_new_issues("p1") == []

    env.provider.provider_type = "github"  # type: ignore[attr-defined]
    env.provider.fetch_prs = _provider(_pr(title="Fix #7")).fetch_prs  # type: ignore[attr-defined]
    await delegation_follow.follow_delegated_once()
    assert auto_fix_service.get_queue("p1")[0]["status"] == "in_review"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "metadata", "why"),
    [
        ("github", WIZARD, "no linked issue"),
        ("azure_devops", LINKED, "no coding agent"),
        ("github", WIZARD | {"githubIssueNumber": True}, "no linked issue"),
        ("github", WIZARD | {"githubIssueNumber": 0}, "no linked issue"),
        ("github", WIZARD | {"githubIssueNumber": -1}, "no linked issue"),
        ("github", WIZARD | {"githubIssueNumber": "0"}, "no linked issue"),
    ],
)
async def test_start_says_why_it_cannot_hand_over(
    env: Env, provider: str, metadata: dict[str, Any], why: str
) -> None:
    env.set_provider(provider)
    spec_dir = await env.create(metadata)

    detail = await env.refused(spec_dir)

    assert why in detail
    assert "without that box" in detail
    env.local_run.assert_not_awaited()
    env.provider.assign_to_user.assert_not_awaited()
    assert not (spec_dir / "test_plan.json").exists()


@pytest.mark.asyncio
async def test_an_unticked_task_still_runs_here(env: Env) -> None:
    spec_dir = await env.create({"complexity": "simple"})

    await env.start(spec_dir)

    env.local_run.assert_awaited_once()
    # The page does not save the status any more: the shared list hears it from Start.
    execution._refresh_board.assert_called_once_with("p1", spec_dir)


@pytest.mark.asyncio
async def test_recover_does_not_restart_a_ticked_task_here(env: Env) -> None:
    spec_dir = await env.create(LINKED)

    answer = await execution.recover_task(
        f"p1:{spec_dir.name}", execution.RecoverTaskRequest(autoRestart=True)
    )

    assert answer["data"]["autoRestarted"] is False
    assert "Press Start" in answer["data"]["autoRestartError"]
    env.local_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_approving_the_plan_does_not_start_a_ticked_task_here(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    spec_dir = await env.create(LINKED | {"requireReviewBeforeCoding": True})
    assert (await env.start(spec_dir))["status"] == "human_review"
    (spec_dir / "test_plan.json").write_text(json.dumps({"phases": [], "status": "human_review"}))

    answer = await tasks.approve_plan(f"p1:{spec_dir.name}")

    assert answer["autoRestarted"] is False
    assert "Press Start" in answer["message"]
    assert json.loads((spec_dir / "test_plan.json").read_text())["status"] == "backlog"
    assert "status: backlog" in caplog.text
    assert "status: in_progress" not in caplog.text
    env.local_run.assert_not_awaited()
    assert (await env.start(spec_dir))["status"] == "delegated"


@pytest.mark.asyncio
async def test_start_refuses_a_ticked_task_without_a_spec(env: Env) -> None:
    spec_dir = await env.create(LINKED)
    (spec_dir / "spec.md").unlink()
    env.agent.start_spec_creation = AsyncMock()  # type: ignore[attr-defined]

    assert "no spec.md" in await env.refused(spec_dir)

    env.agent.start_spec_creation.assert_not_awaited()
    env.local_run.assert_not_awaited()
    assert not (spec_dir / "test_plan.json").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("ticked", [True, False])
async def test_a_finished_spec_creation_builds_only_an_unticked_task(
    env: Env, ticked: bool
) -> None:
    spec_dir = await env.create(LINKED if ticked else {})
    phases = [{"phase": 1, "subtasks": [{"id": "1.1", "status": "pending"}]}]
    (spec_dir / "test_plan.json").write_text(json.dumps({"phases": phases}))
    service = AgentService()
    service.start_task_execution = env.local_run  # type: ignore[method-assign]
    service._sync_worktree_files = AsyncMock()  # type: ignore[method-assign]
    task_id = f"p1:{spec_dir.name}"
    proc = FakeProc()
    service.running_tasks[task_id] = proc  # type: ignore[assignment]

    await service._monitor_process(task_id, proc, project_path=env.root)  # type: ignore[arg-type]

    plan = json.loads((spec_dir / "test_plan.json").read_text())
    assert env.local_run.await_count == (0 if ticked else 1)
    assert (plan.get("status") == "backlog") is ticked
    log = spec_dir / "task_logs.json"
    assert (log.exists() and "Press Start to hand it over" in log.read_text()) is ticked


def _plan(spec_dir: Path, status: str) -> None:
    phases = [{"phase": 1, "subtasks": [{"id": "1.1", "status": status}]}]
    plan = {"phases": phases, "status": "in_progress"}
    (spec_dir / "test_plan.json").write_text(json.dumps(plan))


def _saved(spec_dir: Path) -> str:
    return str(json.loads((spec_dir / "test_plan.json").read_text())["status"])


def _log(spec_dir: Path) -> str:
    """The log of a task that has ended: a phase left active shows it as in progress."""
    log = spec_dir / "task_logs.json"
    text = log.read_text() if log.exists() else "{}"
    phases = json.loads(text).get("phases", {}).values()
    assert "active" not in [phase["status"] for phase in phases]
    return text


async def _finish(at: Env, task: str, code: int = 0, **kwargs: Any) -> AgentService:
    """Run the monitor over a process that has ended with ``code``."""
    service = AgentService()
    service.start_task_execution = at.local_run  # type: ignore[method-assign]
    service._sync_worktree_files = AsyncMock()  # type: ignore[method-assign]
    proc = FakeProc(code)
    service.running_tasks[f"p1:{task}"] = proc  # type: ignore[assignment]
    await service._monitor_process(f"p1:{task}", proc, project_path=at.root, **kwargs)  # type: ignore[arg-type]
    return service


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [0, 1])
async def test_a_ticked_task_that_was_built_is_not_parked(env: Env, code: int) -> None:
    spec_dir = await env.create(LINKED)
    _plan(spec_dir, "completed")

    await _finish(env, spec_dir.name, code)

    env.local_run.assert_not_awaited()
    assert _saved(spec_dir) == "human_review"  # where every ended run waits
    assert "nothing more is started" in _log(spec_dir)
    assert "Press Start" not in _log(spec_dir)


@pytest.mark.asyncio
async def test_another_tasks_newer_folder_is_never_read_or_written(env: Env) -> None:
    own = await env.create({})
    _plan(own, "pending")
    other = own.parent / "999-other"
    other.mkdir()
    (other / "task_metadata.json").write_text(json.dumps({"enableDelegation": True}))
    _plan(other, "pending")
    before = sorted((p.name, p.read_text()) for p in other.iterdir())

    await _finish(env, own.name)

    assert env.local_run.await_args.kwargs["spec_id"] == own.name
    assert sorted((p.name, p.read_text()) for p in other.iterdir()) == before


@pytest.mark.asyncio
async def test_a_task_without_its_own_folder_is_not_started(env: Env) -> None:
    other = await env.create(LINKED)
    _plan(other, "pending")
    before = sorted((p.name, p.read_text()) for p in other.iterdir())

    await _finish(env, "998-gone")

    env.local_run.assert_not_awaited()
    assert sorted((p.name, p.read_text()) for p in other.iterdir()) == before


@pytest.mark.asyncio
async def test_no_continuation_round_for_a_task_ticked_meanwhile(env: Env) -> None:
    spec_dir = await env.create(LINKED)
    _plan(spec_dir, "pending")

    await _finish(env, spec_dir.name, spec_id=spec_dir.name, cmd=["run.py"], env={"A": "1"})

    env.local_run.assert_not_awaited()
    assert _saved(spec_dir) == "human_review"
    assert "nothing more is started" in _log(spec_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "retry"),
    [("gpt-5", "_retry_task_with_fallback_model"), ("sonnet", "_retry_task_with_profile")],
)
async def test_no_retry_for_a_task_ticked_meanwhile(
    env: Env, monkeypatch: pytest.MonkeyPatch, model: str, retry: str
) -> None:
    spec_dir = await env.create(LINKED)
    _plan(spec_dir, "pending")
    again = AsyncMock(return_value=None)
    monkeypatch.setattr(AgentService, retry, again)
    monkeypatch.setattr(AgentService, "_should_retry_with_failover", lambda _s: True)
    monkeypatch.setattr(AgentService, "_is_early_failure", lambda _s, _d, _c: True)
    profile = {"attempt": 1, "model": model, "profileId": "a"}
    monkeypatch.setattr(
        AgentService,
        "_get_current_phase",
        lambda self, task: self._task_profiles.setdefault(task, profile) and TaskPhase.CODING,
    )
    service = AgentService()
    service.start_task_execution = env.local_run  # type: ignore[method-assign]
    service._sync_worktree_files = AsyncMock()  # type: ignore[method-assign]
    task_id = f"p1:{spec_dir.name}"
    service._task_profiles[task_id] = profile
    proc = FakeProc(1)
    service.running_tasks[task_id] = proc  # type: ignore[assignment]

    await service._monitor_process(task_id, proc, env.root, spec_dir.name, ["run.py"], {"A": "1"})  # type: ignore[arg-type]

    again.assert_not_awaited()
    assert _saved(spec_dir) == "human_review"  # where a failed run waits
    assert "nothing more is started" in _log(spec_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "then"),
    [
        (("github", LINKED), ("azure_devops", LINKED)),
        (("github", LINKED), ("github", {})),
        (("github", {}), ("github", LINKED)),
    ],
)
async def test_start_refuses_when_the_hand_over_changes_underneath(
    env: Env, monkeypatch: pytest.MonkeyPatch, first: Any, then: Any
) -> None:
    spec_dir = await env.create(first[1])
    (spec_dir / "test_plan.json").write_text(json.dumps({"phases": []}))
    real = execution._start_task

    async def changed(*args: Any) -> Any:
        env.set_provider(then[0])
        requirements = json.loads((spec_dir / "requirements.json").read_text())
        requirements["metadata"] = then[1]
        (spec_dir / "requirements.json").write_text(json.dumps(requirements))
        (spec_dir / "task_metadata.json").write_text(json.dumps(then[1]))
        return await real(*args)

    monkeypatch.setattr(execution, "_start_task", changed)

    assert "changed" in await env.refused(spec_dir)

    env.local_run.assert_not_awaited()
    env.provider.assign_to_user.assert_not_awaited()
