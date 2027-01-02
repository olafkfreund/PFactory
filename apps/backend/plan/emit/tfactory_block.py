"""Compute the contract's ``tfactory`` verify profile (epic #65, child 7).

The VERIFY profile PFactory hands down so TFactory doesn't have to infer the test
shape: which lanes to run, the framework per lane, where the API lives, a coverage
target, and the acceptance-criteria → code map. Detection is from the plan's stack
signals + the epic's kinds. Application SAST/DAST is out of scope by default
(``security_scope`` empty), per the product's stance that app-security scanning is
delegated to dedicated pipelines.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from plan.emit.language_profile import (
    NODE_LANGUAGES,
    PROFILED_LANGUAGES,
    deliverable_language,
    has_word,
    plan_words,
    unit_only_profile,
)
from plan.recon.delta import build_ac_to_code_map

if TYPE_CHECKING:
    from plan.decompose.models import EpicPlan
    from plan.models import NormalizedPlan

_DEFAULT_COVERAGE = 0.8
_DEFAULT_API_BASE = "http://localhost:8000"


def _plan_text(plan: NormalizedPlan) -> str:
    return " ".join(
        [
            plan.title,
            plan.description,
            *(c.text for c in plan.criteria),
            plan.raw_text or "",
        ]
    ).lower()


def _any(text: str, needles: tuple[str, ...]) -> bool:
    return any(n in text for n in needles)


def _native_descriptor(plan: NormalizedPlan) -> Any:  # LanguageDescriptor | None
    """The language descriptor for a descriptor-declared plan language.

    None for python/typescript (the hand-tuned path below stays authoritative)
    and for any language without a vendored ``plan/languages/*.yaml``
    descriptor. Swift and Kotlin are the first two; a new language reaches this
    path by descriptor drop alone (RFC-0005 paved road).
    """
    from plan.language_descriptors import load_languages  # noqa: PLC0415

    lang = deliverable_language(plan)
    if not lang:
        return None
    return load_languages().get(lang.lower())


def _native_block(
    plan: NormalizedPlan, epic: EpicPlan, descriptor: Any, wanted: dict[str, bool]
) -> dict[str, Any]:
    """The tfactory block for a descriptor-declared language (swift, kotlin, ...).

    Lanes come from the intersection of what the plan implies and what the
    descriptor has PROVEN runnable; everything the descriptor refuses lands in
    ``unavailable_lanes`` WITH its mandatory reason, so the omission is
    machine-readable (RFC-0006 VAL-0) instead of silent. Before this path
    existed, a Swift plan fell through to the pytest/jest binary and the whole
    environment was silently labelled TypeScript.
    """
    lanes: list[str] = []
    frameworks: dict[str, str] = {}
    unavailable: dict[str, str] = {}
    for lane_key, implied in wanted.items():
        if not implied:
            continue
        lane = descriptor.lane(lane_key)
        if lane is not None and lane.available:
            lanes.append(lane_key)
            frameworks[lane_key] = lane.tool
        else:
            reason = descriptor.unavailable_reason(lane_key)
            if reason:
                unavailable[lane_key] = reason
    block: dict[str, Any] = {
        "language": descriptor.name,
        "language_source": "detected",
        "lanes": lanes,
        "frameworks": frameworks,
        "coverage_target": _DEFAULT_COVERAGE,
        "mutation_scope": [],
        "security_scope": [],
        "ac_to_code_map": build_ac_to_code_map(plan, epic),
    }
    if unavailable:
        block["unavailable_lanes"] = unavailable
    if "api" in lanes:
        block["endpoints"] = {"api_base_url": _DEFAULT_API_BASE}
    return block


def build_tfactory(plan: NormalizedPlan, epic: EpicPlan) -> dict[str, Any]:
    """Build the ``tfactory`` block from the plan's stack + the epic's kinds."""
    text = _plan_text(plan)
    kinds = {c.kind for c in epic.children}
    labels = {label for c in epic.children for label in c.labels}

    primary = deliverable_language(plan)
    # A testing or CI child says nothing about a Java plan's language (#1354).
    python_ish = _any(text, ("pytest", "python", "fastapi", "django", "flask")) or bool(
        primary != "java" and {"testing", "cicd"} & kinds
    )
    node_ish = has_word(
        text, ("jest", "npm", "node", "nodejs", "react", "reactjs", "vitest", "next.js", "nextjs")
    )
    # RFC-0010: the repo's actual language, else the one the brief names, wins over
    # the word search above: nearly every epic has a testing or cicd child, which
    # made every plan for an empty repository a Python plan (#1352).
    repo_map = getattr(plan, "repo_map", None)
    repo_known = repo_map is not None and getattr(repo_map, "available", False)
    unit_only = unit_only_profile(primary, plan)
    # Java with no profile here names Jest or vitest: the words decide, as above.
    mixed_java = primary == "java" and unit_only is None
    if mixed_java:  # the frontend's framework, whatever else the text names
        python_ish, node_ish = False, True
    elif primary and (repo_known or primary in PROFILED_LANGUAGES):
        python_ish = primary == "python"
        node_ish = primary in NODE_LANGUAGES
    # Framework names count as whole words; "REST" only in capitals (#1346).
    api = (
        _any(text, ("endpoint", "fastapi", "graphql"))
        or has_word(text, ("api", "apis", "openapi", "express", "expressjs", "restful"))
        or has_word(plan_words(plan), ("REST",))
        or "area:api" in labels
        or "service:api" in labels
    )
    browser = _any(text, ("frontend", "playwright", "browser")) or has_word(
        text, ("react", "reactjs", "vue", "vuejs", "svelte", "sveltekit", "next.js", "nextjs")
    )
    integration = _any(text, ("integration", "docker", "compose", "database", "postgres", "redis"))

    descriptor = _native_descriptor(plan)
    if descriptor is not None:
        wanted = {"unit": True, "api": api, "browser": browser, "integration": integration}
        return _native_block(plan, epic, descriptor, wanted)

    if unit_only:
        return {
            "language": primary,
            "language_source": "detected",
            "lanes": ["unit"],
            "frameworks": {"unit": unit_only["framework"]},
            "coverage_target": _DEFAULT_COVERAGE,
            "mutation_scope": [],
            "security_scope": [],
            "ac_to_code_map": build_ac_to_code_map(plan, epic),
        }

    if primary in NODE_LANGUAGES:
        # TFactory runs vitest and jest in the unit lane only: no started app, no
        # base address. A planned "api" lane made it expect both (#1352).
        api = integration = False

    lanes = ["unit"]
    if api:
        lanes.append("api")
    if browser:
        lanes.append("browser")
    if integration:
        lanes.append("integration")

    node_fw = "vitest" if "vitest" in text and "jest" not in text else "jest"
    unit_fw = "pytest" if (python_ish or not node_ish) else node_fw
    frameworks = {"unit": unit_fw}
    if api:
        frameworks["api"] = "pytest" if python_ish else node_fw
    if browser:
        frameworks["browser"] = "playwright"

    block = {
        "language": "python" if unit_fw == "pytest" else "typescript",
        # #824: say whether that language was seen or is the no-signal python fallback.
        "language_source": "detected" if (python_ish or node_ish) else "default",
        "lanes": lanes,
        "frameworks": frameworks,
        "coverage_target": _DEFAULT_COVERAGE,
        "mutation_scope": [],
        "security_scope": [],  # app SAST/DAST delegated — out of scope here
        # AC → code map: keyed by every acceptance criterion so TFactory knows the
        # full set that must be covered. RFC-0010 pre-seeds the file lists from
        # reconnaissance when available; empty (filled once code exists) otherwise.
        "ac_to_code_map": build_ac_to_code_map(plan, epic),
    }
    if api:
        block["endpoints"] = {"api_base_url": _DEFAULT_API_BASE}
    return block


def attach_tfactory(
    contract: dict[str, Any], plan: NormalizedPlan, epic: EpicPlan
) -> dict[str, Any]:
    """Attach (in place) the ``tfactory`` block to a built contract; return it."""
    contract["tfactory"] = build_tfactory(plan, epic)
    return contract
