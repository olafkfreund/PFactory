"""#1310: the server follows delegated tasks itself, with no page and Auto-Fix off."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from runners.github.gh_client import GHCommandError
from runners.github.providers.github_provider import GitHubProvider
from runners.github.providers.gitlab_provider import GitLabProvider
from runners.github.providers.http_github_provider import HttpGitHubProvider
from server.background import delegation_follow
from server.services import auto_fix_service, delegation_tracker, project_paths
from server.services.delegation_runner import MARKER_FILE, claim, file_claim

SPEC = "001-gh1-x"
_DAY_OLD = timedelta(hours=25)


def _ago(delta: timedelta) -> datetime:
    return datetime.now(UTC) - delta


def _pr(**fields: Any) -> MagicMock:
    values: dict[str, Any] = {
        "number": 7,
        "author": "copilot-swe-agent",
        "title": "Fix #1",
        "body": "",
        "url": "u",
        "state": "open",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    return MagicMock(**(values | fields))


def _provider(*prs: MagicMock) -> MagicMock:
    async def fetch_prs(_filters: object) -> list[MagicMock]:
        await asyncio.sleep(0.01)  # a provider call: two rounds can overlap here
        return list(prs or [_pr()])

    return MagicMock(provider_type="github", fetch_prs=AsyncMock(side_effect=fetch_prs))


class Board:
    """A real registry and spec folders; only the network and the socket are stand-ins."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.file = tmp / "projects.json"
        self.file.write_text("{}")
        self.providers: dict[str, Any] = {}
        self.events = AsyncMock()

    def add(self, pid: str, status: str = "delegated", age: timedelta = timedelta(0)) -> Path:
        root = self.tmp / pid
        spec_dir = root / ".pfactory" / "specs" / SPEC
        spec_dir.mkdir(parents=True)
        (spec_dir / MARKER_FILE).write_text("{}")
        item = {
            "issueNumber": 1,
            "specId": SPEC,
            "status": status,
            "delegatedAt": _ago(age).isoformat(),
        }
        projects = json.loads(self.file.read_text())
        projects[pid] = {
            "path": str(root),
            "settings": {"autoFix": {"enabled": False, "queue": [item]}},
        }
        self.file.write_text(json.dumps(projects))
        self.providers[pid] = _provider()
        return spec_dir

    def item(self, pid: str = "p1") -> dict[str, Any]:
        item: dict[str, Any] = auto_fix_service.get_queue(pid)[0]
        return item

    def status(self, pid: str = "p1") -> str:
        return str(self.item(pid)["status"])

    def answer(self, *prs: MagicMock) -> None:
        self.providers["p1"].fetch_prs.side_effect = None
        self.providers["p1"].fetch_prs.return_value = list(prs)


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Board:
    board = Board(tmp_path)
    monkeypatch.setattr(project_paths, "get_projects_file", lambda: board.file)
    monkeypatch.setattr(auto_fix_service, "_provider_for", lambda pid: board.providers[pid])
    monkeypatch.setattr("server.websockets.events.emit_task_status", board.events)
    board.add("p1")
    return board


@pytest.mark.asyncio
async def test_follows_with_auto_fix_off_and_starts_nothing(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    board.add("quiet", status="in_review")
    agent = MagicMock()
    monkeypatch.setattr("server.services.agent_service.get_agent_service", agent)

    await delegation_follow.follow_delegated_once()

    assert board.status() == "in_review"
    board.events.assert_awaited_once_with(f"p1:{SPEC}", "in_review")
    board.providers["quiet"].fetch_prs.assert_not_called()
    assert [c[0] for c in board.providers["p1"].method_calls] == ["fetch_prs"]
    agent.assert_not_called()


@pytest.mark.asyncio
async def test_two_rounds_ask_and_announce_once(board: Board) -> None:
    once = delegation_follow.follow_delegated_once

    await asyncio.gather(once(), once())
    await once()

    board.providers["p1"].fetch_prs.assert_awaited_once()
    board.events.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_project_in_a_round_elsewhere_is_left_alone(board: Board) -> None:
    with file_claim(board.tmp / "p1" / ".pfactory" / "auto_fix.lock"):
        await delegation_follow.follow_delegated_once()

    board.providers["p1"].fetch_prs.assert_not_called()
    assert board.status() == "delegated"


@pytest.mark.asyncio
async def test_the_page_round_waits_while_the_server_looks(board: Board) -> None:
    seen: list[dict[str, Any]] = []

    async def page_polls(_filters: object) -> list[MagicMock]:
        seen.append(await auto_fix_service.check_new_and_start_all("p1"))
        return []

    board.providers["p1"].fetch_prs.side_effect = page_polls

    await delegation_follow.follow_delegated_once()

    assert seen[0]["busy"] is True


@pytest.mark.asyncio
async def test_a_task_being_handed_over_is_not_declined(board: Board) -> None:
    spec_dir = board.add("p2", age=_DAY_OLD)
    board.answer()
    board.providers["p2"].fetch_prs.side_effect = None
    board.providers["p2"].fetch_prs.return_value = []

    with claim(spec_dir):
        await delegation_follow.follow_delegated_once()

    assert board.status("p2") == "delegated"
    assert (spec_dir / MARKER_FILE).exists()


@pytest.mark.parametrize("broken", ["provider", "folder"])
@pytest.mark.asyncio
async def test_a_failing_project_does_not_stop_the_others(board: Board, broken: str) -> None:
    board.add("p2")
    if broken == "provider":
        board.providers["p1"].fetch_prs.side_effect = OSError("down")
    else:
        (board.tmp / "p1").rename(board.tmp / "gone")

    await delegation_follow.follow_delegated_once()

    assert (board.status("p1"), board.status("p2")) == ("delegated", "in_review")


@pytest.mark.asyncio
async def test_events_are_sent_after_every_write(board: Board) -> None:
    queue = json.loads(board.file.read_text())
    items = queue["p1"]["settings"]["autoFix"]["queue"]
    items.append({**items[0], "issueNumber": 2, "specId": "002-gh2-y"})
    board.file.write_text(json.dumps(queue))
    board.answer(_pr(), _pr(number=8, title="Fix #2"))
    seen: list[list[str]] = []

    async def look(*_a: object) -> None:
        seen.append([i["status"] for i in auto_fix_service.get_queue("p1")])

    board.events.side_effect = look

    await delegation_follow.follow_delegated_once()

    assert seen == [["in_review", "in_review"]] * 2


@pytest.mark.asyncio
async def test_the_provider_is_built_off_the_event_loop(
    board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []

    def build(project_id: str) -> Any:
        threads.append(threading.current_thread())  # it may run git
        return board.providers[project_id]

    monkeypatch.setattr(auto_fix_service, "_provider_for", build)

    await delegation_follow.follow_delegated_once()

    assert threads and threading.current_thread() not in threads


@pytest.mark.asyncio
async def test_the_loop_survives_a_failed_round(monkeypatch: pytest.MonkeyPatch) -> None:
    again = asyncio.Event()
    rounds: list[int] = []

    async def fail() -> None:
        rounds.append(1)
        if len(rounds) > 1:
            again.set()
        raise OSError("store down")

    monkeypatch.setattr(delegation_follow, "follow_delegated_once", fail)
    task = asyncio.create_task(delegation_follow.delegation_follow_loop(0.001))

    await asyncio.wait_for(again.wait(), 0.5)
    task.cancel()


@pytest.mark.parametrize("minutes", [5, 0])
@pytest.mark.asyncio
async def test_the_server_runs_the_follower_and_stops_it(
    board: Board, monkeypatch: pytest.MonkeyPatch, minutes: int
) -> None:
    from server import main  # noqa: PLC0415 - startup test only

    settings = main.get_settings()
    for name, value in {
        "BACKEND_PATH": str(board.tmp / "missing"),
        "DELEGATION_FOLLOW_INTERVAL_MINUTES": minutes,
        "LIVENESS_SWEEP_ENABLED": False,
        "STALE_INGEST_TTL_HOURS": 0,
        "STAGE_POLLER_ENABLED": False,
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr("core.process_hardening.require_non_dumpable", lambda: None)
    monkeypatch.setattr(main, "init_db", AsyncMock())
    monkeypatch.setattr(main, "backfill_project_orgs", AsyncMock())
    monkeypatch.setattr("plan.service.attach_stores_after_migrations", lambda: None)
    monkeypatch.setattr(main, "_start_ws_relay", AsyncMock(return_value=AsyncMock()))
    ran = asyncio.Event()

    async def once() -> None:
        ran.set()

    monkeypatch.setattr(delegation_follow, "follow_delegated_once", once)
    app = FastAPI()

    async with main.lifespan(app):
        task = app.state.delegation_follow_task
        if minutes:
            await asyncio.wait_for(ran.wait(), 0.5)
        else:
            assert task is None

    if minutes:
        assert task.cancelled()


@pytest.mark.parametrize(
    "answer",
    [
        {"author": "app/copilot-swe-agent"},  # gh
        {"author": "Copilot"},  # REST
        {"author": "app/github-copilot"},
        {"state": "merged"},
        {"state": "closed"},
        {"title": "Fix", "body": "Fixes #1."},
        {"created_at": _ago(_DAY_OLD + timedelta(minutes=50))},
    ],
)
@pytest.mark.asyncio
async def test_a_delivered_pull_request_is_never_declined(
    board: Board, answer: dict[str, Any]
) -> None:
    board.add("old", age=_DAY_OLD)
    board.providers["old"] = _provider(_pr(**answer))

    await delegation_follow.follow_delegated_once()

    assert board.status("old") == "in_review"
    filters = board.providers["old"].fetch_prs.call_args.args[0]
    assert filters.state == "all"
    assert filters.since < _ago(_DAY_OLD)


@pytest.mark.parametrize("other", [{"title": "Fix #12"}, {"created_at": _ago(2 * _DAY_OLD)}])
@pytest.mark.asyncio
async def test_another_issues_or_an_earlier_pull_request_does_not_count(
    board: Board, other: dict[str, Any]
) -> None:
    spec_dir = board.add("old", age=_DAY_OLD)
    board.providers["old"] = _provider(_pr(**other))

    await delegation_follow.follow_delegated_once()

    assert board.status("old") == "declined"
    assert not (spec_dir / MARKER_FILE).exists()


@pytest.mark.asyncio
async def test_an_open_pull_request_wins_over_a_closed_one(board: Board) -> None:
    board.answer(_pr(number=9, state="closed"), _pr(number=8))

    await delegation_follow.follow_delegated_once()

    assert board.item()["prNumber"] == 8


@pytest.mark.parametrize(
    ("oldest", "status"), [(timedelta(0), "delegated"), (3 * _DAY_OLD, "declined")]
)
@pytest.mark.asyncio
async def test_nothing_is_declined_on_a_list_that_was_cut_off(
    board: Board, oldest: timedelta, status: str
) -> None:
    """A full list counts as whole only when it reaches back past the hand-over."""
    board.add("old", age=_DAY_OLD)
    other = _pr(author="someone")
    last = _pr(author="someone", updated_at=_ago(oldest))
    board.providers["old"] = _provider(*[other] * 199, last)

    await delegation_follow.follow_delegated_once()

    assert board.status("old") == status


def _rest(status: int, payload: object) -> HttpGitHubProvider:
    transport = httpx.MockTransport(lambda _r: httpx.Response(status, json=payload))
    return HttpGitHubProvider(_repo="o/r", _token="t", _transport=transport)  # noqa: S106


def _gh() -> GitHubProvider:
    provider = GitHubProvider(_repo="o/r")
    provider._gh_client = MagicMock(pr_list=AsyncMock(side_effect=GHCommandError("failed")))
    return provider


def _gitlab() -> GitLabProvider:
    """The list answers, one merge request in it does not: GitLab's provider drops it."""

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/merge_requests"):
            return httpx.Response(200, json=[{"iid": 7}])
        return httpx.Response(502, json={})

    provider = GitLabProvider(_repo="o/r", _token="t", _base_url="https://gitlab.test")  # noqa: S106
    transport = httpx.MockTransport(serve)
    provider._client = lambda: httpx.AsyncClient(  # type: ignore[method-assign]
        transport=transport, base_url="https://gitlab.test"
    )
    return provider


@pytest.mark.parametrize(
    "failing",
    [lambda: _rest(403, {}), lambda: _rest(200, {"message": "odd"}), _gh, _gitlab],
    ids=["rest-status", "rest-not-a-list", "gh", "gitlab-one-mr"],
)
@pytest.mark.asyncio
async def test_a_provider_error_keeps_the_items_as_they_are(
    board: Board, failing: Callable[[], Any]
) -> None:
    board.add("old", age=_DAY_OLD)
    before = board.item("old")
    board.providers["old"] = failing()

    await delegation_tracker.scan_delegated_tasks("old")

    assert board.item("old") == before
    board.events.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_token_project_reads_every_state_over_rest(board: Board) -> None:
    row = {
        "number": 4,
        "title": "Fix",
        "body": "Closes #1",
        "user": {"login": "copilot-swe-agent[bot]"},
        "state": "closed",
        "merged_at": datetime.now(UTC).isoformat(),
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    board.add("old", age=_DAY_OLD)
    board.providers["old"] = _rest(200, [row])

    await delegation_tracker.scan_delegated_tasks("old")

    assert (board.status("old"), board.item("old")["prNumber"]) == ("in_review", 4)
