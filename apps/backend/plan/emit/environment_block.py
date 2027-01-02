"""RFC-0005 (Phase 0): attach the ``environment`` manifest to the task contract.

The manifest is the single source of truth for the per-task toolchain, so the
build env (AIFactory) and verify env (TFactory) cannot drift. It is derived from
the already-attached ``tfactory`` block (lanes + frameworks), so this must run
AFTER :func:`plan.emit.tfactory_block.attach_tfactory`.

The planner only DECLARES the manifest (language, toolchain, system_packages,
verify commands, provisioning method = nix, proof). The actual ``flake.nix`` is
generated from this manifest at consumption time by the shared
``nix_provisioner`` (the consumer has the repo checkout); keeping it declarative
here means the manifest stays the one source of truth.

Language resolution reads the tfactory block's ``language`` field, which
:mod:`plan.emit.tfactory_block` now always sets. The old inference here was
``"python" if unit_fw == "pytest" else "typescript"`` — a binary that silently
labelled EVERY non-pytest plan (Swift, Kotlin, Java, ...) as TypeScript, so a
native-mobile contract shipped a Node environment. Descriptor-declared
languages (``plan/languages/*.yaml``, RFC-0005 paved road) carry their own lane
commands, proof command and network class.

No-op (block omitted) when the contract carries no ``tfactory`` lanes.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from plan.emit.language_profile import (
    JAVA_GRADLE,
    NODE_LANGUAGES,
    UNIT_ONLY_LANGUAGES,
    brief_version,
    deliverable_language,
)
from plan.models import NormalizedPlan

logger = logging.getLogger(__name__)
_EXACT_VERSION = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){0,2}")
_CLAUSE = re.compile(r"(~=|==|!=|<=|>=|<|>)\s*([0-9]{1,4}(?:\.[0-9]{1,4}){0,2})(\.\*)?")
# Keep in sync with Factory/scripts/nix_provisioner.py _PY_ATTR; #1020 excludes 3.11.
_NIX_CACHED_PYTHON = ("3.14", "3.13", "3.12")


def _resolve_python(spec: str) -> tuple[str | None, str | None]:
    clauses: list[tuple[str, tuple[int, ...], bool]] = []
    for text in spec.split(","):
        match = _CLAUSE.fullmatch(text.strip())
        if match is None:
            return None, "unparseable"
        op, version, wildcard = match.groups()
        parts = tuple(map(int, version.split(".")))
        if (wildcard and op not in ("==", "!=")) or (op == "~=" and len(parts) < 2):  # noqa: PLR2004
            return None, "unparseable"
        clauses.append((op, parts, bool(wildcard)))

    def satisfies(minor: str) -> bool:
        prefix = tuple(map(int, minor.split(".")))
        for op, parts, wildcard in clauses:
            if op == "!=" and len(parts) == 3 and prefix == parts[:2]:  # noqa: PLR2004
                return False
            for patch in (0, 9999):
                candidate = (*prefix, patch)
                operand = (*parts, *((0,) * (3 - len(parts))))
                if wildcard:
                    matched = candidate[: len(parts)] == parts
                    ok = matched if op == "==" else not matched
                elif op == "~=":
                    ok = candidate >= operand and candidate[: len(parts) - 1] == parts[:-1]
                else:
                    ok = {
                        "<": candidate < operand,
                        "<=": candidate <= operand,
                        ">": candidate > operand,
                        ">=": candidate >= operand,
                        "==": candidate == operand,
                        "!=": candidate != operand,
                    }[op]
                if not ok:
                    return False
        return True

    candidates = [f"3.{minor}" for minor in range(8, 15)]
    satisfying = [minor for minor in candidates if satisfies(minor)]
    if not satisfying:
        return None, "unsatisfiable"
    return next((minor for minor in _NIX_CACHED_PYTHON if minor in satisfying), satisfying[0]), None


def contract_toolchain(versions: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, raw in versions.items():
        reason: str | None = None
        resolved: str | None = None
        if not isinstance(raw, str):
            reason = "non_string"
        else:
            value = raw.strip()
            if key == "python" and not _EXACT_VERSION.fullmatch(value):
                resolved, reason = _resolve_python(value)
            elif key == "go" and not _EXACT_VERSION.fullmatch(value):
                reason = "unparseable"
            elif key == "go" and tuple(map(int, value.split(".")[:2])) < (1, 21):
                reason = "go_too_old"
            else:
                resolved = value
        if reason is None and resolved is not None:
            result[key] = resolved
        if reason is not None:
            logger.warning("Omitting toolchain %r: %s", key, reason)
    return result


# Verify command per lane, by language. Kept deliberately small + conventional;
# the consumer runs these inside the materialized Nix dev shell.
_PY_LANE_CMD = {
    "unit": "pytest -q",
    "api": "pytest -q tests/api",
    "integration": "pytest -q tests/integration",
}
_NODE_LANE_CMD = {
    "unit": "npm test",
    "api": "npm run test:api",
    "integration": "npm run test:integration",
}


def _descriptor_environment(
    tf: dict[str, Any], lanes: list[str], baseline: dict[str, Any]
) -> dict[str, Any] | None:
    """The environment manifest for a descriptor-declared language, or None.

    Lane commands come from the descriptor's ``available: true`` lanes only —
    an unavailable lane contributes NOTHING here (its reason already travels on
    the tfactory block's ``unavailable_lanes``), so nothing unrunnable can leak
    into ``verify_commands`` and read as a verdict downstream.
    """
    from plan.language_descriptors import load_languages  # noqa: PLC0415

    language = str(tf.get("language") or "").lower()
    descriptor = load_languages().get(language) if language else None
    if descriptor is None:
        return None

    verify_commands: list[str] = []
    for lane_key in lanes:
        lane = descriptor.lane(lane_key)
        if lane is not None and lane.available and lane.command not in verify_commands:
            # Deduped: kotlin's unit and api lanes share one `gradle test`
            # invocation; running it twice would double the wall clock for
            # zero extra evidence.
            verify_commands.append(lane.command)

    env: dict[str, Any] = {
        "language": (baseline.get("languages") or [descriptor.name])[0],
        "verify_commands": verify_commands,
        "system_packages": [],
        "provisioning": {"method": "nix", "ref": "flake.nix", "generated": True},
        # The descriptor states the toolchain's own minimum (gradle fetches
        # plugins + deps at run time; SPM resolves over git). A lane that
        # exercises a running app needs egress anyway, so take the wider need.
        "network": (
            "restricted"
            if descriptor.network == "restricted" or ("api" in lanes or "integration" in lanes)
            else "none"
        ),
    }
    if descriptor.proof_command:
        env["proof"] = {"verify": [descriptor.proof_command]}
    toolchain = contract_toolchain(baseline.get("versions") or {})
    if toolchain:
        env["toolchain"] = toolchain
    return env


def derive_environment(contract: dict) -> dict | None:
    """Derive an RFC-0005 environment manifest from the contract's tfactory block.

    Returns None when there are no lanes (nothing to provision beyond defaults).
    """
    tf = contract.get("tfactory") or {}
    lanes: list[str] = list(tf.get("lanes") or [])
    if not lanes:
        return None
    frameworks: dict[str, str] = dict(tf.get("frameworks") or {})
    baseline = contract.get("baseline") or {}

    descriptor_env = _descriptor_environment(tf, lanes, baseline)
    if descriptor_env is not None:
        return descriptor_env

    unit_fw = frameworks.get("unit", "pytest")
    # The test-framework language drives the lane commands + proof. Prefer the
    # tfactory block's explicit language (always set since the descriptor work);
    # the framework inference remains only for blocks emitted by older code.
    lane_language = str(
        tf.get("language") or ("python" if unit_fw == "pytest" else "typescript")
    ).lower()
    unit_only = UNIT_ONLY_LANGUAGES.get(lane_language)
    if unit_only:
        # Gradle-built Java: the granted tool is the contract's record of it (#1354).
        if lane_language == "java" and "gradle" in (contract.get("required_commands") or []):
            unit_only = {**unit_only, **JAVA_GRADLE}
        env: dict[str, Any] = {
            "language": lane_language,
            "verify_commands": [unit_only["command"]],
            "system_packages": list(unit_only["packages"]),
            "provisioning": {"method": "nix", "ref": "flake.nix", "generated": True},
            # Modules and crates are fetched when the tests are built.
            "network": "restricted",
            "proof": {"verify": [unit_only["proof"]]},
        }
        toolchain = contract_toolchain(baseline.get("versions") or {})
        if toolchain:
            env["toolchain"] = toolchain
        return env
    if lane_language not in ("python", "typescript", "javascript"):
        # FAIL CLOSED. Reaching here means the tfactory block names a language
        # (swift, kotlin, ...) that _descriptor_environment could not resolve —
        # i.e. the vendored plan/languages/ descriptors are missing or broken.
        # Falling back to the framework binary would silently emit a
        # python/typescript environment for a native plan, which is EXACTLY the
        # defect this module used to have (any non-pytest plan labelled
        # TypeScript). One loud refusal at emit time beats a plausible-but-
        # wrong toolchain failing hours downstream.
        raise ValueError(
            f"tfactory block names language {lane_language!r} but no "
            "plan/languages/ descriptor is vendored for it; refusing to emit a "
            "python/typescript environment for a plan in another language"
        )
    browser = "browser" in lanes

    lane_cmd = _PY_LANE_CMD if lane_language == "python" else _NODE_LANE_CMD
    verify_commands: list[str] = [lane_cmd[ln] for ln in lanes if ln in lane_cmd]
    if browser:
        # The Nix `playwright` binary (not npx) — see nix_provisioner.
        verify_commands.append("playwright test")

    system_packages: list[str] = ["chromium"] if browser else []

    # A lane that exercises a running app needs egress to reach it; pure unit is
    # hermetic.
    needs_net = browser or "api" in lanes or "integration" in lanes
    network = "restricted" if needs_net else "none"

    # A Java plan with a Jest or vitest frontend: the language brings Node only (#1354).
    granted = contract.get("required_commands") or []
    java_build = [pkg for tool, pkg in (("mvn", "maven"), ("gradle", "gradle")) if tool in granted]
    # The language the environment reports is what gets provisioned; add the rest.
    reported_language = (baseline.get("languages") or [lane_language])[0]
    if java_build:
        system_packages += ["jdk21", *java_build]
        if "npm" in granted and reported_language not in NODE_LANGUAGES:
            system_packages.append("node")
        network = "restricted"

    proof: list[str] = ["python --version" if lane_language == "python" else "node --version"]
    if browser:
        proof.append("playwright --version")

    # RFC-0010: report the repo's actual primary language + pinned versions when
    # reconnaissance grounded the plan (the manifest's source of truth), else the
    # framework-derived language.
    env = {
        "language": reported_language,
        "verify_commands": verify_commands,
        "system_packages": system_packages,
        "provisioning": {"method": "nix", "ref": "flake.nix", "generated": True},
        "network": network,
        "proof": {"verify": proof},
    }
    toolchain = contract_toolchain(baseline.get("versions") or {})
    if toolchain:
        env["toolchain"] = toolchain
    return env


def attach_environment(contract: dict, *, enabled: bool = True) -> dict:
    """Set ``contract['environment']`` from the tfactory block (RFC-0005).

    Additive + optional: no-op when disabled or when there is nothing to derive.
    Mutates and returns ``contract``.
    """
    if not enabled:
        return contract
    env = derive_environment(contract)
    if env is not None:
        contract["environment"] = env
    return contract


# The languages whose packages AIFactory can lock and TFactory can install from the
# lock, each with the package managers its own plans may name.
_LOCKED_LANGUAGES = {
    "python": {"uv"},
    "javascript": {"npm"},
    "typescript": {"npm"},
    "go": set[str](),
    "rust": set[str](),
}
_PACKAGE_MANAGERS = {"uv", "npm", "mvn", "gradle"}
# What a repository may hold and still be empty: the files a new one starts with.
_STARTER_FILE = re.compile(
    r"\.git(ignore|attributes|keep)|\.editorconfig|(readme|license|licence)(\.(md|txt|rst))?", re.I
)


def is_empty_repository(plan: NormalizedPlan) -> bool:
    """Whether the plan is for a new app in a repository that was read and is empty."""
    layout = plan.repo_map.layout if plan.repo_map and plan.repo_map.available else {}
    return (
        plan.change_mode == "greenfield"
        and layout.get("dirs") == []
        and all(_STARTER_FILE.fullmatch(name) for name in layout.get("files", ["?"]))
    )


def attach_committed_environment(contract: dict[str, Any], plan: NormalizedPlan) -> None:
    """Ask for the environment in the app's own repository (Factory#4091).

    Only for a new app. ``greenfield`` is not enough: it is also the answer when the
    repository could not be read, or holds files that no detector knows. The language
    comes from the plan: without one, the manifest falls back to Python.
    """
    env = contract.get("environment")
    if env is None or not is_empty_repository(plan):
        return
    language = deliverable_language(plan) or ""
    own_tools = _LOCKED_LANGUAGES.get(language)
    same = env["language"] == language or {env["language"], language} <= set(NODE_LANGUAGES)
    other_tools = _PACKAGE_MANAGERS & set(contract.get("required_commands") or [])
    if same and (version := brief_version(plan)) and version.use:
        env.setdefault("toolchain", {}).setdefault(version.tool, version.use)
    if own_tools is not None and same and other_tools <= own_tools:
        env["provisioning"]["committed"] = True
