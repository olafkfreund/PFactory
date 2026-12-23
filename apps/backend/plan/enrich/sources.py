"""Registration shared by planning, source discovery and project settings."""

import os
from contextlib import suppress
from importlib import import_module

from plan.enrich.base import available_adapters
from plan.enrich.knowledge.base import available_connectors


def register_builtin_sources() -> None:
    for package, modules in (
        ("adapters", ("kubernetes", "openshift", "azure", "aws", "gcp")),
        (
            "knowledge",
            ("git_markdown", "backstage", "confluence", "gitbook", "notion", "best_practices"),
        ),
    ):
        for module in modules:
            with suppress(Exception):  # optional adapters must not break discovery
                import_module(f"plan.enrich.{package}.{module}")


def known_sources() -> tuple[list[str], list[str]]:
    register_builtin_sources()
    return available_adapters(), available_connectors()


def deployment_sources() -> tuple[list[str], list[str]]:
    def names(variable: str) -> list[str]:
        return [name.strip() for name in os.environ.get(variable, "").split(",") if name.strip()]

    return names("PFACTORY_ENRICH_ADAPTERS"), names("PFACTORY_ENRICH_CONNECTORS")
