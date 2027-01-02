"""The language a plan's deliverable is written in, and how that language is tested.

One answer for every contract block (test profile, subtask checks, environment,
tier), so a Go plan cannot ask for ``go test`` in one place and ``pytest`` in
another (#1352).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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
        "language": "go",
    },
    "rust": {
        "framework": "cargo-test",
        "command": "cargo test",
        "packages": ["clippy"],
        "proof": "cargo --version",
        "tool": "cargo",
        "language": "rust",
    },
    # TFactory's planner pins (java, maven, unit), also for a Gradle build (#1354).
    "java": {
        "framework": "maven",
        "command": "mvn test",
        "packages": [],
        "proof": "mvn --version",
        "tool": "mvn",
        "language": "java",
    },
}
JAVA_GRADLE = {
    "command": "gradle test",
    "packages": ["gradle"],
    "proof": "gradle --version",
    "tool": "gradle",
}

# A brief that names another language keeps the callers' own search for stack words.
PROFILED_LANGUAGES = frozenset({"python", *NODE_LANGUAGES, *UNIT_ONLY_LANGUAGES})

# How a brief says its own tests are run. This is about the deliverable, while a
# language name may be about its input ("a Python tool that reads Rust manifests").
_TEST_TOOLS: dict[str, re.Pattern[str]] = {
    "python": re.compile(r"\bpytest\b", re.I),
    "go": re.compile(r"\bgo test\b"),
    "java": re.compile(r"\bmvn test\b", re.I),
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
    "java": "java",
}
_NAME = r"(Python|Go|Golang|Rust|TypeScript|JavaScript|Java)"
# "A Rust CLI that audits Python wheels": the language in front of the thing to build.
# Case matters: "go" is a verb.
_DECLARED = re.compile(
    rf"\b(?:{_NAME}\s+(?:[\w.-]+\s+){{0,2}}?"
    r"(?:CLI|command-line|tool|app|application|library|package|service|server|program|backend)\b"
    rf"|(?:written|built|implemented|developed)\s+in\s+{_NAME}\b)"
)

# Said before a name, in the same sentence: it is not the one to build with, or not exactly.
_NOT_THIS = re.compile(
    r"\b(?:not|never|no|without|replac\w+|port(?:s|ing|ed)?|migrat\w+|from|drop\w*|instead|legacy"
    r"|old|minimum|least)\b(?:[^.\n]|\.(?=\S)|\n(?![\s*#-]))*$",
    re.I,
)
# The versions of the pinned nixpkgs, the default first. Keep in sync with
# _COMMITTED_TOOLS in Factory's scripts/nix_provisioner.py.
_TOOL_VERSIONS = {
    "python": ("3.13", "3.11", "3.12", "3.14"),
    "node": ("22", "24"),
    "go": ("1.26", "1.25"),
}
# "Python 3.12", "Node.js >= 22", "Go 1.25 or later"; "go" is a verb, so its case matters.
# The last group is the rest of a list or range: "3.12 and 3.13", ">=3.11,<3.13".
_VERSION = re.compile(
    r"\b((?i:python|node(?:\.?js)?|golang)|Go)\s*(>=|\u2265)?\s*(?:version\s+|v)?"
    r"(\d+(?:\.\d+){0,2})(?!\w|\.\d|-\w)"
    r"(\+|,?\s+(?:or|and)\s+(?:later|newer|above|higher|up)\b)?"
    r"(\s*(?:,|/|-|\u2013|and|or|to)\s*(?:[<>=!~]+\s*\d|\d+\.\d|\d+\s*(?:LTS|[,.;)]|$)))?"
)


@dataclass(frozen=True)
class BriefVersion:
    """The version a brief names for the app's language; ``use`` is None to keep the default."""

    tool: str
    asked: str
    use: str | None
    available: bool = True

    @property
    def have(self) -> tuple[str, ...]:
        return _TOOL_VERSIONS[self.tool]


def has_word(text: str, words: tuple[str, ...]) -> bool:
    """True when one of ``words`` stands alone in ``text``: "expressed" is not express."""
    return re.search(rf"\b(?:{'|'.join(map(re.escape, words))})\b", text) is not None


def plan_words(plan: NormalizedPlan) -> str:
    return " ".join(
        [plan.title, plan.description, *(c.text for c in plan.criteria), plan.raw_text or ""]
    )


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def _named_versions(text: str, tool: str) -> tuple[set[str], set[str]]:
    """The exact and the minimum versions ``text`` names; none when one is not plain."""
    parts = len(_numbers(_TOOL_VERSIONS[tool][0]))
    major = _numbers(_TOOL_VERSIONS[tool][0])[0]
    exact: set[str] = set()
    least: set[str] = set()
    for match in _VERSION.finditer(text):
        name, at_least, version, or_later, more = match.groups()
        named = "node" if name.lower().startswith("node") else name.lower().removesuffix("lang")
        if named != tool:
            continue
        if more or _NOT_THIS.search(text, 0, match.start()):
            return set(), set()
        # "Python 3" says nothing new, "Python 2" does.
        if len(_numbers(version)) >= parts or _numbers(version)[0] != major:
            minor = ".".join(version.split(".")[:parts])
            (least if at_least or or_later else exact).add(minor)
    return exact, least


def brief_version(plan: NormalizedPlan) -> BriefVersion | None:
    """The one version the brief names for the app's language, or None."""
    language = deliverable_language(plan) or ""
    tool = "node" if language in NODE_LANGUAGES else language
    if tool not in _TOOL_VERSIONS:
        return None
    default, *_ = have = _TOOL_VERSIONS[tool]
    exact, least = _named_versions(plan_words(plan), tool)
    floor = max(least, key=_numbers, default="0")
    asked = min(exact or {floor})
    if len(exact) > 1 or not exact | least or _numbers(asked) < _numbers(floor):
        return None
    if exact and asked in have:
        return BriefVersion(tool, asked, asked)
    # A Go version is a minimum by Go's own rule.
    enough = [v for v in have if _numbers(v) >= _numbers(asked)]
    if (exact and tool != "go") or not enough:
        return BriefVersion(tool, asked, None, available=False)
    use = None if default in enough else min(enough, key=_numbers)
    return BriefVersion(tool, asked, use)


def unit_only_profile(language: str | None, plan: NormalizedPlan) -> dict[str, Any] | None:
    """The unit-lane-only profile that applies to this plan, or None.

    A Java plan that names a JavaScript test tool (for its frontend) is not one.
    """
    profile = UNIT_ONLY_LANGUAGES.get(language or "")
    if language != "java" or profile is None:
        return profile
    text = plan_words(plan).lower()
    if has_word(text, ("jest", "vitest")):
        return None
    return {**profile, **JAVA_GRADLE} if has_word(text, ("gradle",)) else profile


def test_commands(plan: NormalizedPlan) -> tuple[str | None, tuple[str, ...]]:
    """The test command and the tools it needs; (None, ()) keeps the Python default."""
    from plan.language_descriptors import load_languages  # noqa: PLC0415

    language = deliverable_language(plan)
    profile = unit_only_profile(language, plan)
    if profile:
        return profile["command"], (profile["tool"],)
    if language == "java":  # with Jest or vitest: both suites
        build = "gradle" if has_word(plan_words(plan).lower(), ("gradle",)) else "mvn"
        return f"{build} test && npm test", (build, "npm")
    if language in NODE_LANGUAGES:
        return "npm test", ("node", "npm")
    descriptor = load_languages().get(language or "")
    lane = descriptor.lane("unit") if descriptor else None
    if lane is not None and lane.available:
        return lane.command, (lane.command.split()[0],)
    return None, ()


def _declared_language(text: str) -> str | None:
    found = list(_DECLARED.finditer(text))
    meant = [m for m in found if not _NOT_THIS.search(text, 0, m.start())] or found[-1:]
    return _DELIVERABLE_NAMES[(meant[0][1] or meant[0][2]).lower()] if meant else None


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

    text = plan_words(plan)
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
