"""Inbound RFC-0001 completion events from AIFactory/TFactory (epic #65, child 9).

The receiving end of the bidirectional bridge: AIFactory and TFactory POST their
completion events here; we reconcile them on the shared ``correlation_key`` and
surface which units need a handback. A process-lifetime
:class:`~plan.emit.contract_sync.ContractSyncRegistry` holds the state (mirrors
the in-memory plan ``SERVICE`` singleton).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request

_BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from client_errors import client_error  # noqa: E402
from plan.emit.contract_sync import ContractSyncRegistry, SyncError  # noqa: E402
from plan.service import SERVICE, PlanService, StaleSessionError  # noqa: E402
from server.routes.project_authz import require_deployment_admin  # noqa: E402
from server.tenancy import TENANT_HEADER, multi_tenant_enabled, resolve_tenant  # noqa: E402

# Automation posts here with the shared token; the reads cross every project.
router = APIRouter(
    prefix="/api/contract-events",
    tags=["contract-sync"],
    dependencies=[Depends(require_deployment_admin)],
)

# Process-lifetime registry of reconciled downstream state, keyed by correlation.
REGISTRY = ContractSyncRegistry()


def _tenant(payload: dict[str, Any], request: Request) -> str | None:
    """Tenant scope; off = no filter.

    The ingress-stamped X-Tenant-Id is authoritative: a body naming another tenant is
    refused. Only a header-less (internal emitter) call may name the tenant in the body.
    """
    if not multi_tenant_enabled():
        return None
    body = str(payload.get("tenant_id") or "").strip()
    header = (request.headers.get(TENANT_HEADER) or "").strip()
    if header and body and body != header:
        raise HTTPException(status_code=403, detail="tenant_id does not match the caller's tenant")
    return header or body or str(resolve_tenant(request))


@router.post("")
async def ingest_event(payload: dict[str, Any], request: Request) -> dict:
    """Reconcile one inbound completion event; returns the updated state."""
    tenant = _tenant(payload, request)  # refuse before any state changes
    try:
        state = REGISTRY.apply(payload)
    except SyncError as exc:
        raise HTTPException(status_code=422, detail=client_error(exc)) from exc
    # #998: keep the feedback on the plan session so it survives a restart and
    # reaches the planner. The session may have moved on: reload and refold.
    for _ in range(3):
        try:
            recorded = await asyncio.to_thread(  # it can wait for an action (#1258)
                cast(PlanService, SERVICE).record_downstream, payload, tenant_id=tenant
            )
            break
        except StaleSessionError:
            continue
    else:
        raise HTTPException(status_code=503, detail="plan session busy, retry")
    # #1234: an unmatched or unverifiable event is not on any session.
    return {**state.model_dump(), "recorded": recorded}


@router.get("/handbacks")
async def handbacks() -> dict:
    """All tracked units whose downstream outcome calls for a handback."""
    return {"handbacks": [s.model_dump() for s in REGISTRY.needing_handback()]}


@router.get("/{correlation_key}")
async def get_state(correlation_key: str) -> dict:
    """The reconciled state for one correlation key."""
    state = REGISTRY.get(correlation_key)
    if state is None:
        raise HTTPException(status_code=404, detail=f"no state for '{correlation_key}'")
    return state.model_dump()
