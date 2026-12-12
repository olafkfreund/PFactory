"""Project plan source settings persist independently of the checkout."""

import json
import sqlite3
import sys

import pytest
from test_project_authz_routes import matrix_env  # noqa: F401

from plan.enrich.knowledge import base as knowledge
from server.services.project_paths import load_projects, save_projects

URL = "/api/projects/proj-a/settings"
EMPTY: dict[str, list[str]] = {"adapters": [], "connectors": []}


@pytest.mark.parametrize(
    "principal,actor", [("admin-a", "admin-a"), ("org-a-admin-key", "apikey:k-admin")]
)
def test_sources_persist(matrix_env, tmp_path, principal, actor):  # noqa: F811
    client, _, _ = matrix_env
    registry = load_projects()
    checkout = tmp_path / "absent"
    registry["proj-a"]["path"] = str(checkout)
    save_projects(registry)
    body = {
        "disabledPlanSources": {
            "adapters": ["kubernetes", "aws", "aws"],
            "connectors": ["best-practices"],
        }
    }
    expected = {"adapters": ["aws", "kubernetes"], "connectors": ["best-practices"]}
    for _ in range(2):
        response = client.patch(URL, json=body, headers={"X-Principal": principal})
        assert response.status_code == 200, response.text
        assert set(response.json()) == {"success", "message"}
    assert load_projects()["proj-a"]["settings"]["disabledPlanSources"] == expected
    assert not checkout.exists()
    with sqlite3.connect(tmp_path / "matrix.db") as db:
        [(project, details)] = db.execute(
            "SELECT resource_id, details_json FROM audit_logs"
        ).fetchall()
    assert project == "proj-a"
    assert json.loads(details) == {"before": EMPTY, "after": expected, "actor": actor}


def test_patch_registers_best_practices(matrix_env, monkeypatch):  # noqa: F811
    client, _, _ = matrix_env
    monkeypatch.delitem(sys.modules, "plan.enrich.knowledge.best_practices", raising=False)
    monkeypatch.delitem(knowledge._REGISTRY, "best-practices", raising=False)
    body = {"disabledPlanSources": {"adapters": [], "connectors": ["best-practices"]}}
    assert client.patch(URL, json=body).status_code == 200
    assert "best-practices" in knowledge.available_connectors()


def test_invalid_sources_do_not_save(matrix_env):  # noqa: F811
    client, repo, _ = matrix_env
    before = load_projects()
    response = client.patch(
        URL,
        json={
            "mainBranch": "new",
            "disabledPlanSources": {"adapters": ["unknown"], "connectors": []},
        },
    )
    assert response.status_code == 422
    assert load_projects() == before
    assert not (repo / ".pfactory/.env").exists()


def test_read_sources(matrix_env, monkeypatch):  # noqa: F811
    client, _, _ = matrix_env
    url = "/api/plan/meta/adapters"
    plain = client.get(url).json()
    assert set(plain) == {"infra_adapters", "knowledge_connectors"}
    assert "best-practices" in plain["knowledge_connectors"]
    monkeypatch.setenv("PFACTORY_ENRICH_ADAPTERS", "kubernetes,aws")
    monkeypatch.setenv("PFACTORY_ENRICH_CONNECTORS", "best-practices")
    disabled = {"adapters": ["aws"], "connectors": []}
    assert client.patch(URL, json={"disabledPlanSources": disabled}).status_code == 200
    for principal in ("viewer-a", "admin-a"):
        response = client.get(
            url, params={"project_id": "proj-a"}, headers={"X-Principal": principal}
        )
        assert response.json() == {
            **plain,
            "can_edit": principal == "admin-a",
            "disabled": disabled,
            "enabled": {"adapters": ["kubernetes", "aws"], "connectors": ["best-practices"]},
        }
    for project in ("unknown", "proj-b"):
        assert client.get(url, params={"project_id": project}).status_code == 404


def test_mixed_settings_keep_env_and_audit_separate(matrix_env, tmp_path):  # noqa: F811
    client, repo, _ = matrix_env
    disabled = {"adapters": ["aws"], "connectors": []}
    response = client.patch(URL, json={"disabledPlanSources": disabled, "mainBranch": "release"})
    assert response.status_code == 200
    assert (repo / ".pfactory/.env").read_text() == "MAIN_BRANCH=release"
    settings = load_projects()["proj-a"]["settings"]
    assert settings["disabledPlanSources"] == disabled
    assert settings["mainBranch"] == "release"
    with sqlite3.connect(tmp_path / "matrix.db") as db:
        [(details,)] = db.execute("SELECT details_json FROM audit_logs").fetchall()
    assert json.loads(details) == {"actor": "owner-a", "before": EMPTY, "after": disabled}
