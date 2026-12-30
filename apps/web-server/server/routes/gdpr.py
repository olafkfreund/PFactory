"""GDPR right-to-erasure routes (Epic #26 P5.5).

  POST /api/users/{user_id}/gdpr-erasure
    Triggers irreversible erasure of the user's PII. Audit log rows
    are preserved but their user_id is replaced with SHA-256(user_id)
    and details_json is redacted. The audit chain is re-hashed so
    `verify-chain` continues to pass.

Permission gate: the caller is that user, or a deployment administrator
(``project_authz.is_deployment_admin``). Org admin is not enough: anyone can
create an org and invite a user into it.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

# gdpr service's own import already put apps/backend on sys.path.
from client_errors import client_error
from factory_common.logsafe import sanitize_log

from ..database.engine import get_db
from ..database.models import User
from ..services.gdpr import erase_user
from .organizations import require_wide_key
from .project_authz import guarded_by, is_deployment_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/users", tags=["GDPR"])


@router.post(
    "/{user_id}/gdpr-erasure",
    dependencies=[Depends(require_wide_key)],
    summary="Irreversibly erase a user's PII (GDPR Art. 17)",
)
@guarded_by(is_deployment_admin)
async def trigger_gdpr_erasure(
    user_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Permanently delete the user's PII. Audit chain re-hashes to
    preserve verifiability.

    Idempotent — re-running on an already-erased user returns the
    existing erasure record with `idempotent: true`.
    """
    principal = getattr(request.state, "user", None) or {}
    own = await db.get(User, user_id) if principal.get("id") == user_id else None
    if not (own and own.is_active) and not await is_deployment_admin(principal, db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only that user or a deployment administrator may erase this account",
        )
    try:
        summary = await erase_user(db, user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=client_error(exc, default="not found")
        ) from exc

    logger.warning(
        "GDPR erasure executed: user_id=%s by actor=%s audit_rows=%s",
        sanitize_log(user_id),
        sanitize_log(str(principal.get("id", "unknown"))),
        sanitize_log(summary["audit_rows_anonymized"]),
    )
    return summary
