"""#1299 — one Auto-Fix poll starts a limited number of runs, oldest first, none twice."""

# ruff: noqa: PLC0415 - server imports must follow the sys.path insert below
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

_WEB_SERVER = Path(__file__).parent.parent / "apps" / "web-server"
if str(_WEB_SERVER) not in sys.path:
    sys.path.insert(0, str(_WEB_SERVER))


def _issue(n: int) -> SimpleNamespace:
    return SimpleNamespace(number=n, title="x", body="b", state="open", labels=[], url="u")


@pytest.fixture
def board(tmp_path, monkeypatch):
    """Five open issues listed newest first, and an agent service that records starts."""
    from server.services import auto_fix_service

    projects = {
        "p1": {
            "path": str(tmp_path),
            "settings": {"gitProvider": "github", "autoFix": {"enabled": True}},
        }
    }
    started: list[str] = []

    async def fetch_issue(n):
        await asyncio.sleep(0.01)  # a provider call: polls can overlap here
        return _issue(n)

    provider = MagicMock()
    provider.newest_first = [5, 4, 3, 2, 1]
    provider.fetch_issues = AsyncMock(
        side_effect=lambda f: [_issue(n) for n in provider.newest_first[: f.limit]]
    )
    provider.fetch_issue = fetch_issue

    async def start(**kwargs):
        started.append(kwargs["spec_id"].split("-")[1])

    svc = MagicMock()
    svc.is_queued_anywhere = AsyncMock(return_value=False)
    svc.start_task_execution = start
    monkeypatch.setattr("server.routes.projects.load_projects", lambda: projects)
    monkeypatch.setattr("server.routes.projects.save_projects", lambda _p: None)
    monkeypatch.setattr("server.services.agent_service.get_agent_service", lambda: svc)
    monkeypatch.setattr("server.websockets.events.broadcast_event", AsyncMock())
    monkeypatch.setattr(auto_fix_service, "_provider_for", lambda _p: provider)
    return auto_fix_service, started, provider


@pytest.mark.asyncio
async def test_rounds_take_the_oldest_three_until_none_wait(board, caplog):
    service, started, _ = board
    caplog.set_level("INFO", logger=service.logger.name)
    first = await service.check_new_and_start_all("p1")
    assert "2 new issue(s) wait" in caplog.text
    assert started == ["gh1", "gh2", "gh3"]
    assert first["waiting"] == 2
    second = await service.check_new_and_start_all("p1")
    assert started == ["gh1", "gh2", "gh3", "gh4", "gh5"]
    assert second["waiting"] == 0


@pytest.mark.timeout(10)  # a blocking flock would hang the event loop for good
@pytest.mark.asyncio
async def test_overlapping_polls_start_one_round_and_no_issue_twice(board):
    service, started, _ = board
    results = await asyncio.gather(
        service.check_new_and_start_all("p1"),
        service.check_new_and_start_all("p1"),
    )
    assert started == ["gh1", "gh2", "gh3"]
    assert [r.get("busy", False) for r in results] == [False, True]


@pytest.mark.timeout(10)
@pytest.mark.asyncio
async def test_the_lock_is_per_project(board, tmp_path):
    from server.routes import projects as project_registry

    service, started, _ = board
    registry = project_registry.load_projects()
    (tmp_path / "two").mkdir()
    registry["p2"] = {**registry["p1"], "path": str(tmp_path / "two")}
    results = await asyncio.gather(
        service.check_new_and_start_all("p1"),
        service.check_new_and_start_all("p2"),
    )
    assert [r.get("busy", False) for r in results] == [False, False]
    assert len(started) == 6


@pytest.mark.asyncio
async def test_a_failed_start_counts_against_the_limit(board, monkeypatch):
    service, _, _ = board
    start = AsyncMock(side_effect=RuntimeError("boom"))
    agent = MagicMock(is_queued_anywhere=AsyncMock(return_value=False), start_task_execution=start)
    monkeypatch.setattr("server.services.agent_service.get_agent_service", lambda: agent)
    result = await service.check_new_and_start_all("p1")
    assert start.await_count == 3
    assert (len(result["errors"]), result["waiting"]) == (3, 2)


def test_a_negative_limit_is_refused():
    from server.config import Settings

    with pytest.raises(ValueError, match="AUTO_FIX_MAX_STARTS_PER_ROUND"):
        Settings(AUTO_FIX_MAX_STARTS_PER_ROUND=-1)


@pytest.mark.asyncio
async def test_the_limit_can_be_changed(board, monkeypatch):
    from server.config import get_settings

    service, started, _ = board
    monkeypatch.setattr(get_settings(), "AUTO_FIX_MAX_STARTS_PER_ROUND", 1, raising=False)
    result = await service.check_new_and_start_all("p1")
    assert started == ["gh1"]
    assert result["waiting"] == 4


@pytest.mark.asyncio
async def test_a_limit_of_zero_starts_none(board, monkeypatch):
    from server.config import get_settings

    service, started, _ = board
    monkeypatch.setattr(get_settings(), "AUTO_FIX_MAX_STARTS_PER_ROUND", 0, raising=False)
    result = await service.check_new_and_start_all("p1")
    assert started == []
    assert result["waiting"] == 5


@pytest.mark.asyncio
async def test_a_poll_with_auto_fix_off_starts_none(board, monkeypatch):
    from server.routes import projects as project_registry

    service, started, provider = board
    project_registry.load_projects()["p1"]["settings"]["autoFix"]["enabled"] = False
    scan = AsyncMock(return_value={})
    monkeypatch.setattr("server.services.delegation_tracker.scan_delegated_tasks", scan)
    result = await service.check_new_and_start_all("p1")
    assert started == []
    assert result["checked"] == 0
    provider.fetch_issues.assert_not_called()
    scan.assert_awaited_once_with("p1")  # runs already delegated still advance


@pytest.mark.asyncio
async def test_switching_auto_fix_off_stops_the_rest_of_a_round(board):
    from server.routes import projects as project_registry
    from server.services.agent_service import get_agent_service

    service, started, _ = board
    svc = get_agent_service()
    start = svc.start_task_execution

    async def start_then_switch_off(**kwargs):
        await start(**kwargs)
        project_registry.load_projects()["p1"]["settings"]["autoFix"]["enabled"] = False

    svc.start_task_execution = start_then_switch_off
    result = await service.check_new_and_start_all("p1")
    assert started == ["gh1"]
    assert result["waiting"] == 4


@pytest.mark.asyncio
async def test_the_oldest_issue_beyond_the_newest_100_is_started(board):
    service, started, provider = board
    provider.newest_first = list(range(150, 0, -1))
    await service.check_new_and_start_all("p1")
    assert started == ["gh1", "gh2", "gh3"]


@pytest.mark.asyncio
async def test_an_issue_built_as_a_task_is_not_started_again(board, tmp_path):
    service, started, _ = board
    spec = tmp_path / ".pfactory" / "specs" / "001-fix-the-login"  # POST /tasks
    spec.mkdir(parents=True)
    (spec / "requirements.json").write_text('{"metadata": {"githubIssueNumber": 1}}')
    await service.check_new_and_start_all("p1")
    assert started == ["gh2", "gh3", "gh4"]


@pytest.mark.asyncio
async def test_a_marker_inside_a_slug_is_not_the_issue(board, tmp_path):
    from server.routes import projects as project_registry

    service, started, _ = board
    project_registry.load_projects()["p1"]["settings"]["gitProvider"] = "gitlab"
    for name in ("001-mr5-gh2-actions", "002-mr4-like-mr1-crash"):
        (tmp_path / ".pfactory" / "specs" / name).mkdir(parents=True)
    await service.check_new_and_start_all("p1")
    assert started == ["mr1", "mr2", "mr3"]


@pytest.mark.asyncio
async def test_an_issue_listed_twice_is_started_once(board):
    service, started, provider = board
    # One issue opened between two pages pushes the last one onto the next page.
    provider.newest_first = [5, 4, 3, 2, 1, 1]
    result = await service.check_new_and_start_all("p1")
    assert started == ["gh1", "gh2", "gh3"]
    assert (result["checked"], result["waiting"]) == (5, 2)


@pytest.mark.asyncio
async def test_a_bad_requirements_file_hides_no_issue(board, tmp_path):
    service, started, _ = board
    for name, text in (
        ("001-a", '{"metadata": {"githubIssueNumber": true}}'),  # True == 1
        ("002-b", '{"metadata": []}'),
        ("003-c", "[]"),
        ("004-d", "not json"),
        ("005-gh2fa-setup", "{}"),  # a task title, not an imported issue
    ):
        spec = tmp_path / ".pfactory" / "specs" / name
        spec.mkdir(parents=True)
        (spec / "requirements.json").write_text(text)
    await service.check_new_and_start_all("p1")
    assert started == ["gh1", "gh2", "gh3"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "limit"), [("github", 1000), ("gitlab", 100), ("azure_devops", 100)]
)
async def test_only_github_reads_past_100_issues(board, kind, limit):
    from server.routes import projects as project_registry

    service, _, provider = board
    project_registry.load_projects()["p1"]["settings"]["gitProvider"] = kind
    await service.check_new_issues("p1")
    assert provider.fetch_issues.call_args.args[0].limit == limit


@pytest.mark.asyncio
async def test_a_missing_project_folder_is_refused_and_not_created(board, tmp_path):
    from server.routes import projects as project_registry

    service, started, _ = board
    gone = tmp_path / "gone"
    project_registry.load_projects()["p1"].update(path=str(gone), clonedFrom="u")
    with pytest.raises(service.InputRejectedError):
        await service.check_new_and_start_all("p1")
    assert not gone.exists()
    assert started == []
