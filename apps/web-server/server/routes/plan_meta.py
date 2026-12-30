"""Read-only meta API — registry, templates, providers, adapters (#20/#25).

Backs the portal's management screens. Everything here is read-only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from plan.enrich.sources import deployment_sources, known_sources
from server.database.engine import get_db
from server.routes import project_authz
from server.routes.organizations import ROLE_LEVELS
from server.routes.project_authz import guarded_by, require_project_role
from server.services.plan_sources import resolve_disabled_sources

_BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

router = APIRouter(prefix="/api/plan/meta", tags=["plan-meta"])


@router.get("/registry")
async def registry() -> dict:
    from plan.registry import load_registry

    reg = load_registry()
    return {"entries": [e.model_dump() for e in reg.entries]}


@router.get("/templates")
async def templates() -> dict:
    from plan.templates import load_templates

    out = []
    for name, tmpl in load_templates().items():
        out.append(
            {
                "name": name,
                "title": tmpl.metadata.title,
                "category": getattr(tmpl.metadata, "category", ""),
                "description": tmpl.metadata.description,
                "tags": tmpl.metadata.tags,
                "policy": tmpl.policy.model_dump(),
            }
        )
    return {"templates": out}


@router.get("/categories")
async def categories() -> dict:
    """Plan categories for the intake picker (#1): each category with its plan
    types (+ stage toggles) and any matching templates. Shares the single source
    with the MCP ``plan_categories`` tool so the portal and agents see the same."""
    from plan.agent_api import plan_categories

    return plan_categories()


@router.get("/providers")
async def providers() -> dict:
    from plan.providers.base import available_providers

    # Importing the provider modules registers them.
    for mod in ("aws", "azure", "gcp", "terraform"):
        try:
            __import__(f"plan.providers.{mod}")
        except Exception:
            pass
    return {"providers": available_providers()}


@router.get("/adapters")
@guarded_by(require_project_role)
async def adapters(
    request: Request, db: Annotated[AsyncSession, Depends(get_db)], project_id: str | None = None
) -> dict:
    infra, knowledge = known_sources()
    result: dict[str, Any] = {"infra_adapters": infra, "knowledge_connectors": knowledge}
    if project_id is not None:
        user = getattr(request.state, "user", None)
        if user is None and project_authz._auth_disabled():
            user = {"id": "default"}
        access = await require_project_role(user, project_id, "viewer", db=db)
        enabled_adapters, enabled_connectors = deployment_sources()
        disabled_adapters, disabled_connectors = resolve_disabled_sources(project_id)
        result.update(
            enabled={"adapters": enabled_adapters, "connectors": enabled_connectors},
            disabled={
                "adapters": sorted(disabled_adapters),
                "connectors": sorted(disabled_connectors),
            },
            can_edit=ROLE_LEVELS[access.role] >= ROLE_LEVELS["admin"],
        )
    return result
