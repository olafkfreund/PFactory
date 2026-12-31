"""Tests for the contract tfactory verify profile (epic #65, child 7)."""

from __future__ import annotations

import pytest

from plan.decompose.models import ChildIssue, EpicPlan
from plan.emit.contract_builder import build_task_contract
from plan.emit.contract_emit import assemble_contract
from plan.emit.environment_block import attach_environment
from plan.emit.task_contract import validate_contract
from plan.emit.tfactory_block import attach_tfactory, build_tfactory
from plan.emit.tier_profile import apply_tier
from plan.models import Criterion, NormalizedPlan, RepoMap


def _plan(**kw) -> NormalizedPlan:
    return NormalizedPlan(
        plan_id="001-widget", title="Widget", source_format="markdown",
        criteria=[Criterion(id="AC#1", text="works"), Criterion(id="AC#2", text="scales")], **kw,
    ).with_hash()


def _epic(children: list[ChildIssue] | None = None) -> EpicPlan:
    return EpicPlan(
        plan_id="001-widget", epic_title="Widget",
        children=children or [ChildIssue(key="C1", title="a", kind="feature")],
    )


def test_python_api_stack() -> None:
    tf = build_tfactory(_plan(description="A FastAPI service with REST endpoints, tested with pytest"), _epic())
    assert "unit" in tf["lanes"] and "api" in tf["lanes"]
    assert tf["frameworks"]["unit"] == "pytest"
    assert tf["frameworks"]["api"] == "pytest"
    assert tf["endpoints"]["api_base_url"].startswith("http")


def test_node_browser_stack() -> None:
    tf = build_tfactory(_plan(description="A React frontend built with npm, e2e via playwright"), _epic())
    assert "browser" in tf["lanes"]
    assert tf["frameworks"]["unit"] == "jest"
    assert tf["frameworks"]["browser"] == "playwright"


def test_defaults_unit_only() -> None:
    tf = build_tfactory(_plan(description="a small utility"), _epic())
    assert tf["lanes"] == ["unit"]
    assert tf["coverage_target"] == 0.8
    assert tf["security_scope"] == []  # app security out of scope by default


def test_language_source_default_without_signal() -> None:
    tf = build_tfactory(_plan(description="a small utility"), _epic())
    assert tf["language"] == "python"  # fallback routing unchanged
    assert tf["language_source"] == "default"


def test_language_source_detected_for_python_and_node() -> None:
    for desc in ("tested with pytest", "built with npm"):
        assert build_tfactory(_plan(description=desc), _epic())["language_source"] == "detected"


def test_ac_to_code_map_keyed_by_criteria() -> None:
    tf = build_tfactory(_plan(), _epic())
    assert set(tf["ac_to_code_map"].keys()) == {"AC#1", "AC#2"}
    assert tf["ac_to_code_map"]["AC#1"] == []


def test_attach_keeps_contract_valid() -> None:
    plan = _plan(description="fastapi service tested with pytest")
    epic = _epic()
    contract = attach_tfactory(build_task_contract(plan, epic), plan, epic)
    assert validate_contract(contract) == []
    assert "unit" in contract["tfactory"]["lanes"]


# The epic of nearly every plan has these children; they made each plan a Python plan (#1352).
_REAL_EPIC = [ChildIssue(key=k, title=k, kind=k) for k in ("feature", "testing", "cicd")]


@pytest.mark.parametrize(
    ("brief", "language", "framework", "command", "packages"),
    [
        (
            "A command-line tool written in Go. The rest of the input is read from the next line.",
            "go", "go-test", "go test ./...", ["gotestsum", "gocover-cobertura"],
        ),
        (
            "A Rust tool, tested with cargo test. The rest stay removed.",
            "rust", "cargo-test", "cargo test", ["clippy"],
        ),
        ("A TypeScript tool on Node with vitest.", "typescript", "vitest", "npm test", []),
        ("A TypeScript library tested with jest.", "typescript", "jest", "npm test", []),
        ("A Python tool tested with pytest.", "python", "pytest", "pytest -q", []),
    ],
)
def test_the_language_of_the_brief_decides(brief, language, framework, command, packages) -> None:
    plan, epic = _plan(description=brief), _epic(_REAL_EPIC)
    contract = attach_environment(attach_tfactory(build_task_contract(plan, epic), plan, epic))
    assert validate_contract(contract) == []
    tf, env = contract["tfactory"], contract["environment"]
    assert (tf["language"], tf["language_source"]) == (language, "detected")
    assert tf["lanes"] == ["unit"]
    assert tf["frameworks"] == {"unit": framework}
    assert env["language"] == language
    assert env["verify_commands"] == [command]
    assert env["system_packages"] == packages


@pytest.mark.parametrize("tier", ["low", "medium", "hard"])
def test_node_plans_ask_only_for_the_lane_tfactory_runs(tier) -> None:
    brief = "A TypeScript REST service with an API and a docker database, tested with vitest"
    contract = apply_tier(_contract(brief), tier)
    assert contract["tfactory"]["lanes"] == ["unit"]
    assert contract["tfactory"]["frameworks"] == {"unit": "vitest"}
    assert "endpoints" not in contract["tfactory"]
    assert contract["environment"]["verify_commands"] == ["npm test"]


def _contract(description: str, **kw) -> dict:
    return assemble_contract(_plan(description=description, **kw), _epic(_REAL_EPIC))


@pytest.mark.parametrize(
    ("brief", "command", "granted"),
    [
        ("A library written in Go", "go test ./...", "go"),
        ("A library written in Rust", "cargo test", "cargo"),
        ("A TypeScript library with vitest", "npm test", "npm"),
    ],
)
def test_subtasks_run_the_same_tests_as_the_environment(brief, command, granted) -> None:
    contract = _contract(brief)
    checks = {s["id"]: s["verification"] for p in contract["phases"] for s in p["subtasks"]}
    assert checks["testing"]["run"] == checks["cicd"]["run"] == command
    assert contract["environment"]["verify_commands"] == [command]
    assert granted in contract["required_commands"]
    assert not {"pytest", "ruff", "uv"} & set(contract["required_commands"])


def test_python_subtasks_keep_their_commands() -> None:
    contract = _contract("A Python tool tested with pytest")
    checks = {s["id"]: s["verification"] for p in contract["phases"] for s in p["subtasks"]}
    assert checks["testing"]["run"] == "pytest"
    assert checks["cicd"]["run"] == "ruff check . && pytest"
    assert contract["required_commands"] == ["pytest", "ruff", "uv"]


@pytest.mark.parametrize("tier", ["medium", "hard"])
def test_a_tier_adds_no_lane_the_language_does_not_have(tier) -> None:
    assert _contract("A library written in Go", autonomy_tier=tier)["tfactory"]["lanes"] == ["unit"]
    assert "api" in _contract("A Python library", autonomy_tier=tier)["tfactory"]["lanes"]


@pytest.mark.parametrize("top_level", [True, False])
@pytest.mark.parametrize(
    ("source", "target", "command"),
    [
        ("go", "python", "pytest -q"),
        ("swift", "go", "go test ./..."),
        ("go", "swift", "swift test"),
    ],
)
def test_a_migration_is_tested_in_its_target_language(source, target, command, top_level) -> None:
    contract = _contract(
        "Rewrite the tool",
        change_mode="migration",
        target_language=target if top_level else None,
        migration={"target_language": target},
        repo_map=RepoMap(available=True, languages=[source]),
    )
    assert contract["environment"]["language"] == target
    assert contract["environment"]["verify_commands"][0] == command


@pytest.mark.parametrize(
    ("brief", "command"),
    [
        ("A Python CLI that parses Rust manifests; tested with pytest", "pytest -q"),
        ("A Python CLI that parses Rust manifests.", "pytest -q"),
        ("A Python CLI that parses Jest reports.", "pytest -q"),
        ("A Python CLI for Rust manifests. Test with pytest; read Jest reports.", "pytest -q"),
        ("A tool written in Go that reads Python wheels; `go test ./...` passes", "go test ./..."),
        ("A TypeScript CLI for reading pytest reports", "npm test"),
        ("A Rust CLI that audits Python wheel metadata", "cargo test"),
        ("A Go command-line tool that reads the next log line", "go test ./..."),
        ("Build a TypeScript library with vitest. Read the next line.", "npm test"),
    ],
)
def test_the_language_of_the_input_is_not_the_language_of_the_tool(brief, command) -> None:
    assert _contract(brief)["environment"]["verify_commands"] == [command]


def test_a_language_without_a_profile_keeps_the_named_test_tool() -> None:
    java = build_tfactory(_plan(description="Exercise a Java service using Jest"), _epic())
    assert java["frameworks"]["unit"] == "jest"
    api = build_tfactory(_plan(description="Check the REST endpoint with smoke.test.js"), _epic())
    assert api["frameworks"]["api"] == "jest"
