"""Exercise project source filtering through the server startup and singleton."""

import asyncio
from importlib import import_module
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI

from plan.enrich import base
from plan.enrich.knowledge import base as knowledge
from plan.enrich.sources import register_builtin_sources
from plan.models import Enrichment, NormalizedPlan
from plan.service import SERVICE
from server import main

matrix_env = import_module("apps.web-server.tests.test_project_authz_routes").matrix_env


@pytest.fixture
def runs(monkeypatch):
    register_builtin_sources()
    calls = []

    class Fake:
        def __init__(self, name):
            self.name = name

        def to_enrichment(self, *args, **_kwargs):
            calls.append(self.name)
            return [] if args else {"adapter": self.name}

    for name in ("kubernetes", "aws"):
        monkeypatch.setitem(base._REGISTRY, name, lambda name=name: Fake(name))
    monkeypatch.setitem(knowledge._REGISTRY, "best-practices", lambda **_kw: Fake("best-practices"))
    monkeypatch.setenv("PFACTORY_ENRICH_ADAPTERS", "kubernetes,aws")
    monkeypatch.setenv("PFACTORY_ENRICH_CONNECTORS", "best-practices")
    monkeypatch.setattr(SERVICE, "_sessions", {})

    def process(project_id):
        calls.clear()
        session = SERVICE.ingest_text(
            "# Cloud inventory\n## Acceptance Criteria\n- Report the current inventory",
            project_id=project_id,
        )
        SERVICE.process(session.session_id, external_runner=lambda *_: [])
        return list(calls)

    return process


def test_project_filter(matrix_env, monkeypatch, tmp_path, runs):
    client, _, _ = matrix_env
    response = client.patch(
        "/api/projects/proj-a/settings",
        json={
            "disabledPlanSources": {"adapters": ["kubernetes"], "connectors": ["best-practices"]}
        },
    )
    assert response.status_code == 200

    # Exercise the real startup wiring up to the next unrelated service.
    class StartupCheckedError(Exception):
        pass

    monkeypatch.setattr("core.process_hardening.require_non_dumpable", lambda: None)
    monkeypatch.setattr(main.get_settings(), "BACKEND_PATH", str(tmp_path / "missing"))
    monkeypatch.setattr(main, "init_db", AsyncMock())
    monkeypatch.setattr(main, "backfill_project_orgs", AsyncMock())
    monkeypatch.setattr("plan.service.attach_stores_after_migrations", lambda: None)
    monkeypatch.setattr(main, "_start_ws_relay", AsyncMock(side_effect=StartupCheckedError))
    monkeypatch.setattr(SERVICE, "_disabled_sources_resolver", None, raising=False)
    with pytest.raises(StartupCheckedError):
        asyncio.run(main.lifespan(FastAPI()).__aenter__())
    assert runs("proj-a") == ["aws"]
    assert runs("proj-b") == ["kubernetes", "aws", "best-practices"]


def test_resolver_fallback(monkeypatch, caplog, runs):
    def unavailable(_):
        raise OSError("registry unavailable")

    monkeypatch.setattr(SERVICE, "_disabled_sources_resolver", unavailable)
    assert runs(None) == ["kubernetes", "aws", "best-practices"]
    assert "registry unavailable" not in caplog.text
    assert runs("proj-a") == ["kubernetes", "aws", "best-practices"]
    assert "registry unavailable" in caplog.text


def test_reprocess_drops_findings_of_disabled_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PFACTORY_ENRICH_ADAPTERS", "kubernetes")
    monkeypatch.setenv("PFACTORY_ENRICH_CONNECTORS", "git-markdown")
    kept_infra = {"adapter": "terraform", "available": True}
    kept_knowledge = {"connector": "confluence", "title": "runbook"}
    plan = NormalizedPlan.model_validate(
        {
            "plan_id": "p1",
            "source_format": "markdown",
            "title": "deploy to kubernetes cluster",
            "description": "eks",
            "criteria": [],
        }
    ).model_copy(
        update={
            "enrichment": Enrichment(
                infra=[{"adapter": "kubernetes", "available": True}, kept_infra],
                knowledge=[{"connector": "git-markdown", "title": "old wiki page"}, kept_knowledge],
            )
        }
    )

    out = SERVICE._enrich(plan, ({"kubernetes"}, {"git-markdown"}))

    assert out.enrichment.infra == [kept_infra]
    assert out.enrichment.knowledge == [kept_knowledge]
