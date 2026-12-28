"""The copy of the hub's GitHub layer has its fixes (Factory#4068, #4070, #4072, #4074, #4077).

The hub tests every case; these show that this copy has them. A stand-in ``gh``
and a mock transport only: no request leaves the process.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import types
from pathlib import Path

import httpx
import pytest

_BACKEND = str(Path(__file__).resolve().parents[1] / "apps" / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from runners.github import gh_client  # noqa: E402
from runners.github.providers.github_provider import GitHubProvider  # noqa: E402
from runners.github.providers.gitlab_provider import GitLabProvider  # noqa: E402
from runners.github.providers.http_github_provider import (  # noqa: E402
    HttpGitHubProvider,
)

# Below the client's 5 s limit for a kill that did not work.
_TOO_LONG = 3.0


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_a_call_that_times_out_ends_with_a_child_on_its_pipes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\nsleep 20 &\nsleep 20\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    client = gh_client.GHClient(project_dir=tmp_path, max_retries=1, enable_rate_limiting=False)

    start = time.monotonic()
    with pytest.raises(gh_client.GHTimeoutError):
        asyncio.run(client.run(["api", "user"], timeout=0.3))

    assert time.monotonic() - start < _TOO_LONG


def test_a_merge_request_comment_can_be_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.raw_path.decode(), json.loads(request.content)))
        return httpx.Response(200, json={})

    provider = GitLabProvider(_repo="group/repo", _token="glpat-fake")  # noqa: S106
    monkeypatch.setattr(
        provider,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(handle), base_url="https://gitlab.invalid"
        ),
    )

    asyncio.run(provider.update_pr_comment(42, "7", "new"))

    path = "/api/v4/projects/group%2Frepo/merge_requests/42/notes/7"
    assert seen == [("PUT", path, {"body": "new"})]


@pytest.mark.skipif(os.name != "posix", reason="the stand-in is a shell script")
@pytest.mark.parametrize(("command", "runs"), [("comment", 1), ("view", 2)])
def test_a_write_that_times_out_is_not_done_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, runs: int
) -> None:
    log = tmp_path / "runs"
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\necho x >> '{log}'\nexec sleep 20\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    client = gh_client.GHClient(project_dir=tmp_path, max_retries=2, enable_rate_limiting=False)

    with pytest.raises(gh_client.GHTimeoutError):
        asyncio.run(client.run(["pr", command, "7"], timeout=0.5))

    assert log.read_text().count("x") == runs


@pytest.mark.parametrize(("status", "expected"), [(201, True), (403, False), (502, None)])
def test_a_refused_duo_call_is_reported(
    monkeypatch: pytest.MonkeyPatch, status: int, expected: bool | None
) -> None:
    async def post(*_args: object, **_kwargs: object) -> httpx.Response:
        return httpx.Response(status, text="answer")

    async def info() -> dict[str, int]:
        return {"id": 5}

    provider = GitLabProvider(_repo="group/repo", _token="glpat-fake")  # noqa: S106
    monkeypatch.setattr(provider, "get_repository_info", info)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    assert asyncio.run(provider.assign_to_user(7, ["Copilot"])) is expected


@pytest.mark.parametrize(("bots", "expected"), [(["copilot-swe-agent"], True), ([], False)])
def test_an_ignored_copilot_assignment_is_reported(
    monkeypatch: pytest.MonkeyPatch, bots: list[str], expected: bool
) -> None:
    bot = {"login": "copilot-swe-agent", "__typename": "Bot", "id": "B"}
    assigned = {"assignedActors": {"nodes": [{"login": name} for name in bots]}}
    answers: list[dict[str, object]] = [
        {"data": {"repository": {"id": "R", "suggestedActors": {"nodes": [bot]}}}},
        {"data": {"repository": {"issue": {"id": "I"}}}},
        {"data": {"replaceActorsForAssignable": {"assignable": assigned}}},
    ]

    async def graphql(*_args: object, **_kwargs: object) -> dict[str, object]:
        return answers.pop(0)

    provider = GitHubProvider(_repo="acme/widgets", _gh_client=object())
    monkeypatch.setattr(provider, "_graphql", graphql)

    assert asyncio.run(provider.assign_to_user(7, ["Copilot"])) is expected


@pytest.mark.parametrize("token_provider", [False, True])
def test_a_listed_pull_request_has_its_body(token_provider: bool) -> None:
    async def pr_list(json_fields: list[str], **_: object) -> list[dict[str, object]]:
        row: dict[str, object] = {"number": 5, "body": "Fixes #9"}
        return [{key: row[key] for key in row if key in json_fields}]

    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"number": 5, "body": "Fixes #9"}])

    provider = (
        HttpGitHubProvider(_repo="o/r", _transport=httpx.MockTransport(answer))
        if token_provider
        else GitHubProvider(_repo="o/r", _gh_client=types.SimpleNamespace(pr_list=pr_list))
    )

    assert [pr.body for pr in asyncio.run(provider.fetch_prs())] == ["Fixes #9"]
