"""The language a plan's deliverable is written in, and how that language is tested.

One answer for every contract block (test profile, subtask checks, environment,
tier), so a Go plan cannot ask for ``go test`` in one place and ``pytest`` in
another (#1352).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from plan.models import NormalizedPlan

NODE_LANGUAGES = ("typescript", "javascript")

# Languages for which TFactory has a unit lane and no other. The packages are the
# tools the build and verify lanes call beside the language's own toolchain.
UNIT_ONLY_LANGUAGES: dict[str, dict[str, Any]] = {
    "go": {
        "framework": "go-test",
        "command": "go test ./...",
        "packages": ["gotestsum", "gocover-cobertura"],
        "proof": "go version",
        "tool": "go",
    },
    "rust": {
        "framework": "cargo-test",
        "command": "cargo test",
        "packages": ["clippy"],
        "proof": "cargo --version",
        "tool": "cargo",
    },
}

# A brief that names another language keeps the callers' own search for stack words.
PROFILED_LANGUAGES = frozenset({"python", *NODE_LANGUAGES, *UNIT_ONLY_LANGUAGES})

# How a brief says its own tests are run. This is about the deliverable, while a
# language name may be about its input ("a Python tool that reads Rust manifests").
_TEST_TOOLS: dict[str, re.Pattern[str]] = {
    "python": re.compile(r"\bpytest\b", re.I),
    "go": re.compile(r"\bgo test\b"),
    "rust": re.compile(r"\bcargo test\b", re.I),
    "typescript": re.compile(r"\b(?:vitest|jest)\b", re.I),
}

_DELIVERABLE_NAMES = {
    "python": "python",
    "go": "go",
    "golang": "go",
    "rust": "rust",
    "typescript": "typescript",
    "javascript": "javascript",
}
_NAME = r"(Python|Go|Golang|Rust|TypeScript|JavaScript)"
# "A Rust CLI that audits Python wheels": the language in front of the thing to build.
# Case matters: "go" is a verb.
_DECLARED = re.compile(
    rf"\b(?:{_NAME}\s+(?:[\w-]+\s+){{0,2}}?"
    r"(?:CLI|command-line|tool|app|application|library|package|service|server|program|backend)\b"
    rf"|(?:written|built|implemented|developed)\s+in\s+{_NAME}\b)"
)


def _declared_language(text: str) -> str | None:
    match = _DECLARED.search(text)
    return _DELIVERABLE_NAMES[(match[1] or match[2]).lower()] if match else None


def _brief_language(plan: NormalizedPlan) -> str | None:
    """The language of the deliverable when only the brief can tell.

    A brief can name more languages than the one it is written in. "A Rust CLI" or
    "written in Go" decides, then the test tool of a named language; if neither
    does, Python wins when it is named.
    """
    from plan.recon.language_reconcile import (  # noqa: PLC0415
        detect_spec_language,
        named_languages,
    )

    text = " ".join(
        [plan.title, plan.description, *(c.text for c in plan.criteria), plan.raw_text or ""]
    )
    if declared := _declared_language(text):
        return declared
    named = named_languages(plan)
    tested = {language for language, tool in _TEST_TOOLS.items() if tool.search(text)}
    if "javascript" in named and "typescript" not in named:
        tested = {"javascript" if language == "typescript" else language for language in tested}
    decided = tested & named if named else tested
    if len(decided) == 1:
        return decided.pop()
    return "python" if "python" in named else detect_spec_language(plan)


def deliverable_language(plan: NormalizedPlan) -> str | None:
    """A migration's target, else the repository's language, else the brief's."""
    if getattr(plan, "change_mode", None) == "migration":
        target = plan.target_language or (plan.migration or {}).get("target_language")
        if target:
            return str(target).lower()
    repo_map = getattr(plan, "repo_map", None)
    if repo_map is not None and getattr(repo_map, "available", False) and repo_map.languages:
        return str(repo_map.languages[0])
    return _brief_language(plan)
