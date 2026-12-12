"""Project-specific plan enrichment settings in the project registry."""

from typing import Any, Self, cast

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from plan.enrich.sources import known_sources
from server.services.audit_service import log_audit_event
from server.services.project_paths import (
    get_projects_file,
    load_projects,
    locked_projects_file,
    write_project_registry,
)


class DisabledPlanSources(BaseModel):
    model_config = ConfigDict(extra="forbid")
    adapters: list[str]
    connectors: list[str]

    @model_validator(mode="after")
    def validate_names(self) -> Self:
        adapters, connectors = known_sources()
        unknown = set(self.adapters).difference(adapters) | set(self.connectors).difference(
            connectors
        )
        if unknown:
            raise ValueError(f"Unknown plan sources: {', '.join(sorted(unknown))}")
        self.adapters = sorted(set(self.adapters))
        self.connectors = sorted(set(self.connectors))
        return self


def _disabled(project: dict[str, Any]) -> dict[str, list[str]]:
    return cast(
        dict[str, list[str]],
        project.get("settings", {}).get("disabledPlanSources", {"adapters": [], "connectors": []}),
    )


async def save_disabled_sources(
    project_id: str, sources: DisabledPlanSources, principal: dict[str, Any], db: AsyncSession
) -> None:
    path = get_projects_file()
    after = sources.model_dump()
    with locked_projects_file(path):
        projects = load_projects()
        if project_id not in projects:
            raise HTTPException(404, "Project not found")
        project = projects[project_id]
        before = _disabled(project)
        if before == after:
            return
        user_id = principal.get("id")
        key_id = principal.get("api_key_id")
        if not user_id and not key_id:
            raise ValueError("Plan source update requires an audit actor")
        actor = user_id or f"apikey:{key_id}"
        project.setdefault("settings", {})["disabledPlanSources"] = after
        write_project_registry(path, projects)

    await log_audit_event(
        db,
        user_id=user_id if user_id != "default" else None,
        org_id=project.get("org_id"),
        action="project.plan_sources.updated",
        resource_type="project",
        resource_id=project_id,
        details={"actor": actor, "before": before, "after": after},
    )
    await db.commit()


def resolve_disabled_sources(project_id: str) -> tuple[set[str], set[str]]:
    disabled = _disabled(load_projects().get(project_id, {}))
    return set(disabled["adapters"]), set(disabled["connectors"])
