"""MCP scope and project role both apply to plan source requests."""

import json
import sqlite3
from importlib import import_module
from unittest.mock import AsyncMock

from server.mcp_remote import auth

matrix_env = import_module("apps.web-server.tests.test_project_authz_routes").matrix_env


def test_proxy_sources(matrix_env, monkeypatch, tmp_path):
    client, _, _ = matrix_env
    key = auth.AuthenticatedKey(
        "key", frozenset({"admin", "mcp:read", "plan:write"}), None, "org-a"
    )
    authenticate = AsyncMock(return_value=key)
    monkeypatch.setattr(auth, "authenticate", authenticate)
    headers = {"Authorization": "Bearer acw_test"}
    url = "/api/mcp-stdio/projects/proj-a/plan-sources"
    disabled = {"adapters": ["aws"], "connectors": []}
    body = {"disabledPlanSources": disabled}
    assert (
        client.patch(url, json={**body, "gitToken": "ignored"}, headers=headers).status_code == 422
    )
    assert client.patch(url, json=body, headers=headers).status_code == 200
    result = client.get("/api/mcp-stdio/plan/meta/adapters?project_id=proj-a", headers=headers)
    assert result.json()["disabled"] == disabled
    assert result.json()["can_edit"]
    authenticate.return_value = auth.AuthenticatedKey("viewer", key.scopes, "viewer-a", "org-a")
    assert client.patch(url, json=body, headers=headers).status_code == 403
    authenticate.return_value = auth.AuthenticatedKey(
        "readonly", frozenset({"mcp:read"}), "admin-a", "org-a"
    )
    assert client.patch(url, json=body, headers=headers).status_code == 403
    with sqlite3.connect(tmp_path / "matrix.db") as db:
        [(project, details)] = db.execute(
            "SELECT resource_id, details_json FROM audit_logs"
        ).fetchall()
    assert project == "proj-a"
    assert json.loads(details)["actor"] == "apikey:key"
