"""Who may use a terminal session (#3740).

A session is bound to its creating user and project. The service principal
(legacy token, auth-disabled dev user) keeps full access; everyone else needs
to own the session and still hold its project. Every check fails closed.
"""

from typing import Any

from server.config import get_settings
from server.database import engine
from server.routes.project_authz import (
    authorize_project_for_user,
    is_deployment_admin,
    is_service_principal,
    project_guard,
)
from server.services import project_paths


async def project_ok(
    user: dict[str, Any] | None, project_id: str | None, role: str = "viewer"
) -> bool:
    """Strict project authorization; denial or lookup failure is False."""
    try:
        async with engine.async_session_factory() as db:
            await authorize_project_for_user(user, project_id, db, role)
    except Exception:  # noqa: BLE001 - denial or lookup failure fails closed
        return False
    return True


async def deployment_admin(user: dict[str, Any] | None) -> bool:
    try:
        async with engine.async_session_factory() as db:
            return await is_deployment_admin(user, db)
    except Exception:  # noqa: BLE001 - lookup failure fails closed
        return False


@project_guard
async def may_use(user: dict[str, Any] | None, session: Any) -> bool:
    if get_settings().DISABLE_AUTH and (user or {}).get("id") == "default":
        return True
    # a shell can read every deployment secret, whoever's project it sits in
    if not await deployment_admin(user):
        return False
    service = is_service_principal(user)
    uid = user.get("id") if isinstance(user, dict) else None
    if session.project_id is None:
        # a shell outside any project is its creator's (and the service principal's)
        return service or (uid is not None and uid == session.owner_id)
    if session.owner_id is None:
        return await project_ok(user, session.project_id, "admin")
    if service:
        return True
    return (
        uid is not None
        and uid == session.owner_id
        and await project_ok(user, session.project_id, "admin")
    )


project_id_for_path = project_paths.project_id_for_path
path_in_project = project_paths.path_in_project
