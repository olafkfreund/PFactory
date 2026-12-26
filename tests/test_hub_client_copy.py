"""The copy of the hub's GitHub layer has two fixes (Factory#4068, Factory#4070).

The hub tests every case; these show that this copy has them. A stand-in ``gh``
and a mock transport only: no request leaves the process.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx
import pytest

_BACKEND = str(Path(__file__).resolve().parents[1] / "apps" / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from runners.github import gh_client  # noqa: E402
from runners.github.providers.gitlab_provider import GitLabProvider  # noqa: E402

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
