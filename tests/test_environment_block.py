"""RFC-0005 (Phase 0): attach_environment derives the env manifest from tfactory."""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from jsonschema import Draft202012Validator

_BACKEND = Path(__file__).parent.parent / "apps" / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from plan.decompose.models import ChildIssue, EpicPlan  # noqa: E402
from plan.emit.contract_emit import assemble_contract  # noqa: E402
from plan.emit.environment_block import (  # noqa: E402
    _EXACT_VERSION,
    _NIX_CACHED_PYTHON,
    attach_environment,
    contract_toolchain,
    derive_environment,
)
from plan.models import Criterion, NormalizedPlan  # noqa: E402
from plan.recon.models import RepoMap  # noqa: E402
from plan.review.lenses.feasibility import FeasibilityLens  # noqa: E402

_SCHEMA = _BACKEND / "plan" / "emit" / "contracts" / "task-contract.schema.json"


def _validate(contract: dict) -> list[str]:
    schema = json.loads(_SCHEMA.read_text())
    return [e.message for e in Draft202012Validator(schema).iter_errors(contract)]


def test_no_tfactory_is_noop():
    c = {"feature": "x"}
    assert attach_environment(c) is c
    assert "environment" not in c


def test_disabled_is_noop():
    c = {"tfactory": {"lanes": ["unit"], "frameworks": {"unit": "pytest"}}}
    attach_environment(c, enabled=False)
    assert "environment" not in c


def test_python_unit_only():
    env = derive_environment({"tfactory": {"lanes": ["unit"], "frameworks": {"unit": "pytest"}}})
    assert env["language"] == "python"
    assert env["verify_commands"] == ["pytest -q"]
    assert env["system_packages"] == []
    assert env["network"] == "none"  # hermetic
    assert env["provisioning"] == {"method": "nix", "ref": "flake.nix", "generated": True}
    assert env["proof"]["verify"] == ["python --version"]


def test_browser_lane_adds_chromium_and_playwright():
    env = derive_environment(
        {
            "tfactory": {
                "lanes": ["unit", "api", "browser"],
                "frameworks": {"unit": "pytest", "api": "pytest", "browser": "playwright"},
            }
        }
    )
    assert env["system_packages"] == ["chromium"]
    assert "playwright test" in env["verify_commands"]
    assert env["network"] == "restricted"  # must reach the running app
    assert "playwright --version" in env["proof"]["verify"]


def test_node_unit():
    env = derive_environment({"tfactory": {"lanes": ["unit"], "frameworks": {"unit": "jest"}}})
    assert env["language"] == "typescript"
    assert env["verify_commands"] == ["npm test"]
    assert env["proof"]["verify"] == ["node --version"]


_STARTER = {"dirs": [], "files": [".gitignore", "LICENSE", "README.md"]}


_EPIC = EpicPlan(
    plan_id="001-app",
    epic_title="App",
    children=[
        ChildIssue(key="C1", title="Sum", kind="feature", acceptance_criteria=["prints the sum"]),
        ChildIssue(key="C2", title="Testing", kind="testing"),
    ],
)


def _plan(brief: str, *, change_mode: str = "greenfield", **repo) -> NormalizedPlan:
    found = RepoMap(**{"available": True, "layout": _STARTER, **repo})
    return NormalizedPlan(
        plan_id="001-app",
        title="App",
        source_format="markdown",
        description=brief,
        criteria=[Criterion(id="AC#1", text="prints the sum")],
        repo_map=found,
        change_mode=change_mode,
    ).with_hash()


def _environment(brief: str, **repo) -> dict:
    """The environment of the whole contract for a brief and the repository it is for."""
    return assemble_contract(_plan(brief, **repo), _EPIC)["environment"]


@pytest.mark.parametrize(
    "brief",
    [
        "A Python service with FastAPI, tested with pytest.",
        "A command-line tool written in TypeScript, tested with vitest.",
        "A JavaScript library, tested with jest.",
        "A command-line tool written in Go.",
        "A Rust CLI.",
    ],
)
def test_a_new_app_gets_a_committed_environment(brief):
    environment = _environment(brief)
    assert environment["provisioning"] == {
        "method": "nix",
        "ref": "flake.nix",
        "generated": True,
        "committed": True,
    }
    schema = json.loads(_SCHEMA.read_text())
    check = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/environment"})
    assert list(check.iter_errors(environment)) == []
    environment["provisioning"]["method"] = "image"
    assert list(check.iter_errors(environment))  # only Nix environments can be committed


@pytest.mark.parametrize(
    ("brief", "toolchain"),
    [
        ("Python 3.12, FastAPI and uvicorn. Tests use pytest.", {"python": "3.12"}),
        ("Python 3.12 with pytest; `requires-python` is Python >=3.12.", {"python": "3.12"}),
        ("A Python 3.14.1 tool, tested with pytest.", {"python": "3.14"}),
        ("TypeScript on Node.js 24, tested with vitest.", {"node": "24"}),
        ("A tool written in Go 1.25.", {"go": "1.25"}),
        # the default meets these
        ("Python 3.12 or later, tested with pytest.", None),
        ("TypeScript on Node 20+, tested with vitest.", None),
        ("A tool written in Go 1.23, standard library only.", None),
        # the default does not
        ("Python >= 3.14, tested with pytest.", {"python": "3.14"}),
        ("Python 3, tested with pytest.", None),
        ("Build a Go 1.25 CLI.", {"go": "1.25"}),
        ("Use python 3.12 with pytest.", {"python": "3.12"}),
        ("Python 3.12, 2 workers, tested with pytest.", {"python": "3.12"}),
        # more than one version: left to the default
        ("Python 3.12 and 3.13, tested with pytest.", None),
        ("TypeScript on Node 22 and 24, tested with vitest.", None),
        ("Python >=3.11,<3.13, tested with pytest.", None),
        ("Replace Python 3.11 with Python >=3.14, tested with pytest.", None),
        ("A Python 3.14rc1 tool, tested with pytest.", None),
        ("TypeScript on Node.js 24.0.0-rc.1, tested with vitest.", None),
        ("TypeScript on Node 24 or 22 LTS, tested with vitest.", None),
        ("A Python tool, tested with pytest. Do not use Python 3.11.", None),
        ("A Python tool, tested with pytest. The minimum is Python 3.11.", None),
        ("It does not need a page. Python 3.12, tested with pytest.", {"python": "3.12"}),
        ("- There is no page\n- Python 3.12, tested with pytest", {"python": "3.12"}),
        ("A Python tool that ports Python 3.11 to Python 3.12, tested with pytest.", None),
        ("A Python tool that starts Node 24, tested with pytest.", None),
        ("A command-line tool written in Go. Ready to go 1.25 times faster.", None),
    ],
)
def test_the_version_in_a_brief_reaches_a_new_app(brief, toolchain):
    assert _environment(brief).get("toolchain") == toolchain


def test_a_replaced_tool_does_not_give_the_language():
    environment = _environment("Replace the Python 3.12 CLI with a Rust CLI.")
    assert environment["language"] == "rust"
    assert "toolchain" not in environment


@pytest.mark.parametrize(
    ("brief", "said"),
    [
        ("Python 3.9, tested with pytest.", "python 3.9"),
        ("Python 3.15 or later, tested with pytest.", "python 3.15"),
        ("TypeScript on Node 20, tested with vitest.", "node 20"),
        ("A Python 2 tool, tested with pytest.", "python 2"),
        ("Python 3.12, tested with pytest.", None),
        ("A Python tool, tested with pytest.", None),
    ],
)
def test_a_version_that_is_not_available_is_in_the_review(brief, said):
    assert said is None or "toolchain" not in _environment(brief)
    findings = FeasibilityLens().evaluate(_plan(brief), _EPIC).findings
    texts = [f.detail for f in findings if "version" in f.title]
    assert len(texts) == (said is not None)
    assert said is None or (said in texts[0] and not findings[0].blocking)


def test_an_existing_repository_says_its_own_version():
    repo = {"layout": {"dirs": ["src"], "files": ["README.md"]}}
    assert "toolchain" not in _environment("Python 3.12, tested with pytest.", **repo)


@pytest.mark.parametrize(
    "repo",
    [
        {"change_mode": "modify", "languages": ["python"]},
        {"available": False, "error": "could not clone", "layout": {}},
        {"layout": {}},
        {"layout": {"dirs": ["bin"], "files": ["README.md"]}},
        {"layout": {"dirs": [], "files": ["README.md", "flake.lock"]}},
        {"layout": {"dirs": [], "files": [".python-version"]}, "versions": {"python": "3.9"}},
    ],
    ids=["modify", "unreadable", "no-listing", "folder", "own-lock", "own-version"],
)
def test_a_repository_with_content_keeps_its_environment(repo):
    environment = _environment("A Python service, tested with pytest.", **repo)
    assert environment["provisioning"] == {"method": "nix", "ref": "flake.nix", "generated": True}


@pytest.mark.parametrize(
    "brief",
    [
        "A Ruby app.",
        "A small service.",
        "A Java service built with Maven.",
        "A Python service with pytest and a React frontend built with npm.",
    ],
    ids=["ruby", "no-language", "java", "two-package-managers"],
)
def test_an_app_that_one_lock_cannot_cover_is_not_committed(brief):
    assert "committed" not in _environment(brief)["provisioning"]


def test_attached_block_is_schema_valid():
    contract = {
        "contract_version": "2",
        "feature": "demo",
        "workflow_type": "feature",
        "phases": [{"phase": 1, "name": "p", "subtasks": [{"id": "t1", "description": "d"}]}],
        "tfactory": {
            "lanes": ["unit", "browser"],
            "frameworks": {"unit": "pytest", "browser": "playwright"},
        },
    }
    attach_environment(contract)
    assert "environment" in contract
    assert _validate(contract) == [], _validate(contract)


_PYTHON_CASES = [
    (">=3.11", "3.14", None),
    (">= 3.11, < 3.13", "3.12", None),
    (">=3.11,!=3.14.*", "3.13", None),
    ("~=3.12", "3.14", None),
    ("==3.12.*", "3.12", None),
    ("==3.12.0", None, "unsatisfiable"),
    (">=3.12,!=3.14.1", "3.13", None),
    (">=3.10,<3.12", "3.10", None),
    (">=3.10,!=3.10.*,<3.12", "3.11", None),
    ("<3.12", "3.8", None),
    (">3.13,<3.14", None, "unsatisfiable"),
    *(
        (value, None, "unparseable")
        for value in ("stable", "system", ">=3.11rc1", ">=", ">=3.11,", "٣.١٢", "9" * 5000)
    ),
    ("3.12", "3.12", None),
    (" 3.12\n", "3.12", None),
    (3, None, "non_string"),
]


def test_python_toolchain_cases():
    for raw, expected, reason in _PYTHON_CASES:
        with patch("plan.emit.environment_block.logger.warning") as warning:
            assert contract_toolchain({"python": raw}) == (
                {"python": expected} if expected else {}
            ), repr(raw)[:80]
            if reason:
                warning.assert_called_once_with("Omitting toolchain %r: %s", "python", reason)
            else:
                warning.assert_not_called()


def test_other_toolchains_and_logging():
    versions = {
        "go": "1.25",
        "node": " 22 ",
        "rust": "stable",
        "java": "21",
    }
    assert contract_toolchain(versions) == {
        "go": "1.25",
        "node": "22",
        "rust": "stable",
        "java": "21",
    }
    with patch("plan.emit.environment_block.logger.warning") as warning:
        assert (
            contract_toolchain(
                {
                    "go": "1.20",
                    "python": "secret-value",
                    "node": 3,
                }
            )
            == {}
        )
        assert [call.args[2] for call in warning.call_args_list] == [
            "go_too_old",
            "unparseable",
            "non_string",
        ]
        assert [call.args[1] for call in warning.call_args_list] == [
            "go",
            "python",
            "node",
        ]
        assert "secret-value" not in str(warning.call_args_list)
    with patch("plan.emit.environment_block.logger.warning") as warning:
        assert contract_toolchain({"go": "1.25rc1"}) == {}
        warning.assert_called_once_with("Omitting toolchain %r: %s", "go", "unparseable")


def test_cached_python_versions():
    assert _NIX_CACHED_PYTHON == ("3.14", "3.13", "3.12")
    assert all(_EXACT_VERSION.fullmatch(version) for version in _NIX_CACHED_PYTHON)


def test_toolchain_in_both_emission_paths(_pytest_only=None):
    for tfactory in (
        {"lanes": ["unit"], "language": "python"},
        {"lanes": ["unit"], "frameworks": {"unit": "pytest"}},
    ):
        versions = {"python": ">=3.11", "go": "1.25"}
        contract = {"tfactory": tfactory, "baseline": {"versions": versions}}
        assert derive_environment(contract)["toolchain"] == {
            "python": "3.14",
            "go": "1.25",
        }
        assert contract["baseline"]["versions"] == versions

        dropped = {"python": "stable", "go": "1.20"}
        contract = {"tfactory": tfactory, "baseline": {"versions": dropped}}
        assert "toolchain" not in derive_environment(contract)
        assert contract["baseline"]["versions"] == dropped


def test_resolved_toolchain_is_schema_valid(_pytest_only=None):
    contract = {
        "contract_version": "2",
        "feature": "demo",
        "workflow_type": "feature",
        "phases": [{"phase": 1, "name": "p", "subtasks": [{"id": "t1", "description": "d"}]}],
        "tfactory": {"lanes": ["unit"], "language": "python"},
        "baseline": {"versions": {"python": ">=3.11"}},
    }
    attach_environment(contract)
    assert contract["environment"]["toolchain"] == {"python": "3.14"}
    assert _validate(contract) == [], _validate(contract)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn) and not inspect.signature(fn).parameters:
            fn()
            print(f"ok: {name}")  # noqa: T201
    print("environment_block tests: passed")  # noqa: T201
