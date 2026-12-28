"""#1318: one hand-over to the coding agent per issue in a project."""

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
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).parent))
# Also puts apps/web-server on sys.path.
from test_refused_assignment_1305 import SPEC, _start, env  # noqa: F401
from test_start_delegated_1308 import _poll_after_a_day

TWO = "002-wizard-two"


def _task(env: SimpleNamespace, spec_id: str, number: int | str = 7) -> Path:  # noqa: F811
    """Another task, linked to an issue by its metadata only."""
    spec_dir: Path = env.path / ".pfactory" / "specs" / spec_id
    spec_dir.mkdir()
    (spec_dir / "spec.md").write_text("# y\n")
    (spec_dir / "requirements.json").write_text(
        json.dumps({"metadata": {"enableDelegation": True, "githubIssueNumber": number}})
    )
    return spec_dir


async def _start_task(env: SimpleNamespace, spec_id: str) -> dict[str, Any]:  # noqa: F811
    from server.routes import execution

    env.agent.spec_dir = env.path / ".pfactory" / "specs" / spec_id
    raw = SimpleNamespace(state=SimpleNamespace(user=None))
    result: dict[str, Any] = await execution.start_task(
        f"p1:{spec_id}", execution.StartTaskRequest(), raw
    )
    return result


def _settings() -> dict[str, Any]:
    from server.routes import projects

    settings: dict[str, Any] = projects.load_projects()["p1"]["settings"]
    return settings


def _snapshot(env: SimpleNamespace) -> tuple[object, ...]:  # noqa: F811
    specs = env.path / ".pfactory" / "specs"
    return (
        {str(p): p.read_bytes() for p in specs.rglob("*") if p.is_file() and p.suffix != ".lock"},
        sorted(d.name for d in specs.iterdir()),
        {n: dict(i) for n, i in env.queue.items()},
        env.provider.assign_to_user.await_count,
        len(env.provider.comments),
        env.status.await_count,
    )


async def _assert_refused(env: SimpleNamespace, spec_id: str) -> None:  # noqa: F811
    """Start answers 409 with our text and changes nothing."""
    before = _snapshot(env)
    with pytest.raises(HTTPException) as refused:
        await _start_task(env, spec_id)
    assert refused.value.status_code == 409
    assert "Another task" in refused.value.detail
    assert _snapshot(env) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [True, False], ids=["queued", "marker-only"])
@pytest.mark.parametrize(
    "answer",
    [True, None, TimeoutError("secret")],
    ids=["assigned", "unknown-answer", "lost-answer"],
)
async def test_start_refuses_an_issue_another_task_handed_over(
    env: SimpleNamespace,  # noqa: F811
    answer: object,
    queued: bool,
) -> None:
    _task(env, TWO, "7")
    if isinstance(answer, Exception):
        env.provider.assign_to_user.side_effect = answer
        with pytest.raises(HTTPException):
            await _start()
    else:
        env.provider.assign_to_user.return_value = answer
        assert (await _start())["status"] == "delegated"
    if not queued:
        env.queue.clear()

    await _assert_refused(env, TWO)


@pytest.mark.asyncio
async def test_a_hand_over_known_only_to_the_queue_counts(env: SimpleNamespace) -> None:  # noqa: F811
    _task(env, TWO)
    env.queue[7].update(status="in_review")

    await _assert_refused(env, TWO)


@pytest.mark.asyncio
async def test_an_older_marker_counts(env: SimpleNamespace) -> None:  # noqa: F811
    """Written before it named the issue: the task's metadata says which."""
    _task(env, TWO)
    env.queue.clear()
    (env.spec_dir / "delegation.json").write_text(json.dumps({"confirmed": False}))

    await _assert_refused(env, TWO)


@pytest.mark.asyncio
async def test_an_older_marker_of_an_auto_fix_task_counts(env: SimpleNamespace) -> None:  # noqa: F811
    """Such a task has the issue number only in its folder's name."""
    _task(env, TWO)
    env.queue.clear()
    imported = env.spec_dir.parent / "003-gh7-x"
    imported.mkdir()
    (imported / "delegation.json").write_text(json.dumps({"confirmed": True}))

    await _assert_refused(env, TWO)


@pytest.mark.asyncio
async def test_a_declined_hand_over_frees_the_issue(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task(env, TWO)
    assert (await _start())["status"] == "delegated"
    await _poll_after_a_day(env, monkeypatch)

    assert (await _start_task(env, TWO))["status"] == "delegated"


@pytest.mark.asyncio
async def test_recover_frees_the_issue(env: SimpleNamespace) -> None:  # noqa: F811
    from server.routes import execution

    _task(env, TWO)
    env.provider.assign_to_user.side_effect = TimeoutError("secret")
    with pytest.raises(HTTPException):
        await _start()
    env.provider.assign_to_user.side_effect = None
    env.provider.assign_to_user.return_value = True
    await _assert_refused(env, TWO)

    await execution.recover_task(f"p1:{SPEC}", execution.RecoverTaskRequest())

    assert (await _start_task(env, TWO))["status"] == "delegated"


@pytest.mark.asyncio
async def test_a_refused_hand_over_frees_the_issue(env: SimpleNamespace) -> None:  # noqa: F811
    _task(env, TWO)
    env.provider.assign_to_user.return_value = False
    with pytest.raises(HTTPException):
        await _start()

    env.provider.assign_to_user.return_value = True
    assert (await _start_task(env, TWO))["status"] == "delegated"


@pytest.mark.asyncio
async def test_the_same_number_in_another_repository_does_not_count(
    env: SimpleNamespace,  # noqa: F811
) -> None:
    _task(env, TWO)
    _settings()["gitRepo"] = "o/old"
    assert (await _start())["status"] == "delegated"
    env.queue[7]["repo"] = "o/old"
    _settings()["gitRepo"] = "o/new"

    assert (await _start_task(env, TWO))["status"] == "delegated"
    assert env.provider.assign_to_user.await_count == 2


@pytest.mark.asyncio
async def test_two_starts_at_once_hand_over_once(env: SimpleNamespace) -> None:  # noqa: F811
    _task(env, TWO)
    asked, answer = asyncio.Event(), asyncio.Event()

    async def assign(*_args: object) -> bool:
        asked.set()
        await answer.wait()
        return True

    env.provider.assign_to_user = AsyncMock(side_effect=assign)
    first = asyncio.create_task(_start())
    await asyncio.wait_for(asked.wait(), 0.5)
    before = _snapshot(env)
    with pytest.raises(HTTPException) as refused:
        await asyncio.wait_for(_start_task(env, TWO), 0.5)
    assert refused.value.status_code == 409
    assert _snapshot(env) == before

    answer.set()
    assert (await first)["status"] == "delegated"
    assert env.provider.assign_to_user.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("holder", ["start", "auto-fix"])
async def test_start_and_auto_fix_share_the_issue_lock(
    env: SimpleNamespace,  # noqa: F811
    holder: str,
) -> None:
    from server.services import auto_fix_service
    from server.services.delegation_runner import AlreadyDelegatedError, file_claim

    _task(env, TWO)
    env.queue.clear()
    if holder == "auto-fix":
        lock = env.path / ".pfactory" / "issue-7.lock"
        with file_claim(lock), pytest.raises(HTTPException) as refused:
            await _start_task(env, TWO)
        assert refused.value.status_code == 409
        return

    seen: list[str] = []

    async def assign(*_args: object) -> bool:
        with pytest.raises(AlreadyDelegatedError):
            await auto_fix_service.start_auto_fix("p1", 7)
        seen.append("refused")
        return True

    env.provider.assign_to_user = AsyncMock(side_effect=assign)
    assert (await _start_task(env, TWO))["status"] == "delegated"
    assert seen == ["refused"]


@pytest.mark.asyncio
@pytest.mark.parametrize("delegates", [True, False], ids=["delegate", "build"])
@pytest.mark.parametrize("has_own_task", [True, False], ids=["its-task", "new-task"])
async def test_auto_fix_refuses_it_and_makes_no_task(
    env: SimpleNamespace,  # noqa: F811
    has_own_task: bool,
    delegates: bool,
) -> None:
    """A build here would be paid for too, and would take the other task's queue item."""
    from server.routes.auto_fix import start_auto_fix_one

    _task(env, TWO)
    _settings()["delegateByDefault"] = delegates
    if not delegates:
        (env.spec_dir / "requirements.json").write_text("{}")
    assert (await _start_task(env, TWO))["status"] == "delegated"
    if not has_own_task:
        for path in env.spec_dir.iterdir():
            path.unlink()
        env.spec_dir.rmdir()
    env.provider.fetch_issue = AsyncMock(side_effect=AssertionError("not needed"))
    before = _snapshot(env)

    with pytest.raises(HTTPException) as refused:
        await start_auto_fix_one("p1", 7)

    assert refused.value.status_code == 409
    assert "Another task" in refused.value.detail
    assert _snapshot(env) == before


@pytest.mark.asyncio
async def test_start_refuses_a_link_changed_under_it(
    env: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from server.routes import execution

    monkeypatch.setattr(execution, "_hands_over", lambda *_a: 8)  # locked 8, the task says 7
    with pytest.raises(HTTPException) as refused:
        await _start()
    assert refused.value.status_code == 409
    env.provider.assign_to_user.assert_not_awaited()
