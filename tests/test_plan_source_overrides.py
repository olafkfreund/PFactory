"""A project can switch plan sources off; the enrich stage must obey (#1124).

Both source kinds run with the deployment flag ON and a call recorder, so these
fail if the invocation filter (not just the finding filter) is missing.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import plan.enrich.base as infra_base
import plan.enrich.knowledge.base as knowledge_base
import plan.service as plan_service
from plan.models import Enrichment, NormalizedPlan
from plan.registry.loader import load_registry
from plan.service import PlanService, _disabled_plan_sources


@pytest.fixture
def calls(monkeypatch) -> list[str]:
    """Register one fake adapter and one fake connector, both deployment-enabled."""
    seen: list[str] = []

    class FakeAdapter:
        def __init__(self, **_kw: object) -> None:
            pass

        def to_enrichment(self) -> dict:
            seen.append("infra")
            return {"adapter": "fakeinfra", "available": True}

    class FakeConnector:
        def __init__(self, **_kw: object) -> None:
            pass

        def to_enrichment(self, _text: str, **_kw: object) -> list[dict]:
            seen.append("knowledge")
            return [{"connector": "fakewiki", "title": "t"}]

    monkeypatch.setitem(infra_base._REGISTRY, "fakeinfra", FakeAdapter)
    monkeypatch.setitem(knowledge_base._REGISTRY, "fakewiki", FakeConnector)
    monkeypatch.setenv("PFACTORY_ENRICH_ADAPTERS", "fakeinfra")
    monkeypatch.setenv("PFACTORY_ENRICH_CONNECTORS", "fakewiki")
    return seen


def _plan() -> NormalizedPlan:
    """A plan that already carries earlier findings of both sources."""
    return NormalizedPlan(
        plan_id="001-slug",
        title="Add a slug helper",
        description="Turn a title into a URL slug.",
        source_format="markdown",
        target_kind="software",
        enrichment=Enrichment(
            infra=[{"adapter": "fakeinfra", "stale": True}],
            knowledge=[{"connector": "fakewiki", "stale": True}],
        ),
    ).with_hash()


def _items(plan: NormalizedPlan) -> tuple[list, list]:
    return list(plan.enrichment.infra), list(plan.enrichment.knowledge)


def test_disabled_sources_do_not_run_and_lose_their_earlier_findings(calls) -> None:
    out = PlanService._enrich(None, _plan(), frozenset({"infra:fakeinfra", "knowledge:fakewiki"}))
    assert calls == []
    assert _items(out) == ([], [])


@pytest.mark.parametrize("args", [(frozenset(),), ()])
def test_a_project_without_overrides_runs_both_sources(calls, args) -> None:
    out = PlanService._enrich(None, _plan(), *args)
    assert sorted(calls) == ["infra", "knowledge"]
    assert _items(out) == (
        [{"adapter": "fakeinfra", "available": True}],
        [{"connector": "fakewiki", "title": "t"}],
    )


def test_disabling_one_source_leaves_the_other_running(calls) -> None:
    out = PlanService._enrich(None, _plan(), frozenset({"infra:fakeinfra"}))
    assert calls == ["knowledge"]
    assert _items(out) == ([], [{"connector": "fakewiki", "title": "t"}])


def test_a_failed_lookup_skips_enrichment_entirely(calls) -> None:
    plan = _plan()
    assert PlanService._enrich(None, plan, None) is plan
    assert calls == []


def _session(project_id: str | None = None, repo: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(project_id=project_id, repo=repo, provider="github", org_id="org-a")


def test_disabled_plan_sources_reads_the_resolver(monkeypatch) -> None:
    seen: list[tuple] = []

    def fn(project_id, repo, provider, org_id) -> dict:
        seen.append((project_id, repo, provider, org_id))
        if project_id == "p1":
            return {"infra:aws": {"enabled": False}, "infra:gcp": {"enabled": True}}
        return {}

    monkeypatch.setattr(plan_service, "plan_source_resolver", fn)
    assert _disabled_plan_sources(_session("p1")) == frozenset({"infra:aws"})
    assert _disabled_plan_sources(_session("p2")) == frozenset()
    seen.clear()
    assert _disabled_plan_sources(_session(repo="o/r")) == frozenset()
    assert seen == [(None, "o/r", "github", "org-a")]
    seen.clear()
    assert _disabled_plan_sources(_session()) == frozenset()
    assert seen == []


def test_disabled_plan_sources_fails_closed_and_defaults_open(monkeypatch) -> None:
    def boom(*_a: object) -> dict:
        raise OSError("registry unreadable")

    monkeypatch.setattr(plan_service, "plan_source_resolver", boom)
    assert _disabled_plan_sources(_session("p1")) is None
    monkeypatch.setattr(plan_service, "plan_source_resolver", None)
    assert _disabled_plan_sources(_session("p1")) == frozenset()


@pytest.mark.parametrize(
    ("overrides", "expected_calls"), [({"knowledge:fakewiki": {"enabled": False}}, 0), ({}, 1)]
)
def test_the_pipeline_passes_the_session_overrides_to_enrich(
    calls, monkeypatch, overrides, expected_calls
) -> None:
    """Through the pipeline entry point, for a session that carries only a repo."""
    monkeypatch.setenv("PFACTORY_ENRICH_ADAPTERS", "")
    monkeypatch.setattr(PlanService, "_reconnoiter", lambda _self, _session, plan: plan)
    monkeypatch.setattr(
        plan_service,
        "plan_source_resolver",
        lambda _pid, repo, _provider, _org: overrides if repo == "o/r" else {},
    )
    service = PlanService(persist=False)
    session = service.ingest_text(
        "# Add a slug helper\n\n## Acceptance Criteria\n\n- A title becomes a URL slug.\n",
        repo="o/r",
    )
    plan, _descriptor = service._detect_and_plan_type(session)
    assert calls.count("knowledge") == expected_calls
    found = [k for k in plan.enrichment.knowledge if k.get("connector") == "fakewiki"]
    assert len(found) == expected_calls


def test_best_practices_is_a_registry_entry() -> None:
    assert load_registry().get("knowledge:best-practices") is not None
