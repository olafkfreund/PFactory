"""The vendored providers list and judge issues as the hub's do (Factory#4062).

The hub tests every case; these show that this copy has the fix.
Mock transports only: no request leaves the process.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx

_BACKEND = str(Path(__file__).resolve().parents[1] / "apps" / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from runners.github.providers.azure_devops_provider import AzureDevOpsProvider  # noqa: E402
from runners.github.providers.gitlab_provider import GitLabProvider  # noqa: E402
from runners.github.providers.protocol import IssueFilters  # noqa: E402


def _gitlab(rows: list[dict[str, Any]]) -> tuple[GitLabProvider, list[httpx.Request]]:
    """A project list endpoint that filters and pages the way GitLab does."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        query = request.url.params
        match = rows
        if "labels" in query:
            wanted = set(query["labels"].split(","))
            match = [r for r in match if wanted <= set(r["labels"])]
        for name in ("source_branch", "target_branch"):
            if name in query:
                match = [r for r in match if r.get(name) == query[name]]
        size = min(int(query.get("per_page", 20)), 100)
        page = int(query.get("page", 1))
        more = page * size < len(match)
        return httpx.Response(
            200,
            json=match[(page - 1) * size : page * size],
            headers={"x-next-page": str(page + 1) if more else ""},
        )

    provider = GitLabProvider(_repo="group/repo", _token="glpat-fake")  # noqa: S106
    provider._client = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="https://gitlab.invalid"
    )
    return provider, seen


def _issues(count: int, labelled: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    return [
        {
            "iid": i,
            "title": f"t{i}",
            "state": "opened",
            "labels": ["fix", "p1"] if i in labelled else [],
        }
        for i in range(1, count + 1)
    ]


def test_gitlab_finds_a_label_beyond_the_first_page() -> None:
    provider, seen = _gitlab(_issues(200, labelled=(150,)))
    found = asyncio.run(provider.fetch_issues(IssueFilters(labels=["fix", "p1"])))
    assert [i.number for i in found] == ["150"]
    assert seen[0].url.params["labels"] == "fix,p1"


def _type(name: str, **states: str) -> dict[str, Any]:
    return {"name": name, "states": [{"name": n, "category": c} for n, c in states.items()]}


CUSTOM = [_type("Issue", Doing="InProgress", Shipped="Completed")]


def _azure(
    types: list[dict[str, Any]], state: str, wi_type: str = "Issue"
) -> tuple[AzureDevOpsProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    item = {"id": 7, "fields": {"System.State": state, "System.WorkItemType": wi_type}}

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/_apis/wit/workitemtypes"):
            return httpx.Response(200, json={"value": types})
        if path.endswith("/_apis/wit/wiql"):
            return httpx.Response(200, json={"workItems": [{"id": 7}]})
        return httpx.Response(200, json=item)

    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handle))

    provider = AzureDevOpsProvider(
        _repo="repo", _pat="azdo-fake", _organization="org", _project="proj"
    )
    provider._client = client
    provider._patch_client = client
    return provider, seen


def _wiql(seen: list[httpx.Request]) -> str:
    query: str = next(json.loads(r.content)["query"] for r in seen if r.url.path.endswith("wiql"))
    return query


def test_azure_custom_finished_state_is_closed() -> None:
    provider, _ = _azure(CUSTOM, "Shipped")
    assert asyncio.run(provider.fetch_issue(7)).state == "closed"

    provider, _ = _azure(CUSTOM, "Doing")
    assert asyncio.run(provider.fetch_issue(7)).state == "open"


def test_azure_open_list_leaves_out_a_custom_finished_state() -> None:
    provider, seen = _azure(CUSTOM, "Doing")
    asyncio.run(provider.fetch_issues(IssueFilters(state="open")))
    assert "NOT IN ('Shipped')" in _wiql(seen)
