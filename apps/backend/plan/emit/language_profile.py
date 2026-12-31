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

# How a brief says its own tests are run. This is about the deliverable, while a
# language name may be about its input ("a Python tool that reads Rust manifests").
_TEST_TOOLS: dict[str, re.Pattern[str]] = {
    "python": re.compile(r"\bpytest\b", re.I),
    "go": re.compile(r"\bgo test\b"),
    "rust": re.compile(r"\bcargo test\b", re.I),
    "typescript": re.compile(r"\b(?:vitest|jest)\b", re.I),
}


def _repo_language(plan: NormalizedPlan) -> str | None:
    repo_map = getattr(plan, "repo_map", None)
    if repo_map is not None and getattr(repo_map, "available", False) and repo_map.languages:
        return str(repo_map.languages[0])
    return None


def deliverable_language(plan: NormalizedPlan) -> str | None:
    """A migration's target, else the repository's language, else the brief's.

    From the brief only a language with a test profile here counts; for any other
    the callers keep their own search for stack words.
    """
    if getattr(plan, "change_mode", None) == "migration" and plan.target_language:
        return plan.target_language.lower()
    repo = _repo_language(plan)
    if repo:
        return repo
    from plan.recon.language_reconcile import detect_spec_language  # noqa: PLC0415

    text = " ".join(
        [plan.title, plan.description, *(c.text for c in plan.criteria), plan.raw_text or ""]
    )
    named = detect_spec_language(plan)
    tested = [language for language, tool in _TEST_TOOLS.items() if tool.search(text)]
    if len(tested) == 1 and not (tested[0] == "typescript" and named in NODE_LANGUAGES):
        return tested[0]
    return named if named in ("python", *NODE_LANGUAGES, *UNIT_ONLY_LANGUAGES) else None
