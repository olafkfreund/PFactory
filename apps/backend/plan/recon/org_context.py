"""Org context pack for the Decompose prompt (#1198, Factory#3866).

Reads CONTRIBUTING, CODEOWNERS, AGENTS.md, CLAUDE.md, the PR and issue templates
and the ADRs from the read-only reconnaissance checkout and renders them with the
hub's ``factory_common.org_context.build_org_context`` (bounded, redacted, framed
as reference material). Opt-in: ``PFACTORY_ORG_CONTEXT=true``.

Best-effort, like :func:`plan.emit.constitution.read_constitution_md`: a missing
repo, a failed clone, no org files or a failing builder all give ``""``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def org_context_enabled() -> bool:
    """On only when ``PFACTORY_ORG_CONTEXT`` is ``true`` (case-insensitive)."""
    return os.environ.get("PFACTORY_ORG_CONTEXT", "").strip().lower() == "true"


def read_org_context(repo: str | None, base_ref: str | None = None) -> str:
    """The pack's prompt text for ``repo``, or ``""``. **Never raises.**"""
    if not org_context_enabled() or not repo:
        return ""
    try:
        # Lazy: factory_common is vendored under apps/web-server, which the
        # backend CLI does not have on its path; the flag-off path must not need it.
        from factory_common.org_context import build_org_context  # noqa: PLC0415
        from plan.recon.clone import clone_for_recon  # noqa: PLC0415 - keep clone machinery lazy

        with clone_for_recon(repo, base_ref) as c:
            if not c.ok or c.path is None:
                return ""
            pack = build_org_context(Path(c.path))
            return pack.text if pack is not None else ""
    except Exception as exc:  # noqa: BLE001 - reference material is best-effort, never fatal
        logger.warning("org context read failed for %s: %s", repo, exc)
        return ""
