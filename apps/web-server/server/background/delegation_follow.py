"""Follow delegated tasks with no page open and Auto-Fix off (#1310).

Only looks: it starts no agent, no build and no paid run.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

from factory_common.logsafe import sanitize_log
from server.services.delegation_runner import AlreadyDelegatedError, file_claim
from server.services.delegation_tracker import scan_delegated_tasks
from server.services.project_paths import load_projects

logger = logging.getLogger(__name__)


async def follow_delegated_once() -> None:
    """Scan every project that has a delegated item.

    The Auto-Fix round lock keeps this to one replica, and apart from the page's
    round of the same project.
    """
    for project_id, project in load_projects().items():
        try:
            auto_fix = (project.get("settings") or {}).get("autoFix") or {}
            if not any(q.get("status") == "delegated" for q in auto_fix.get("queue", [])):
                continue
            if not project.get("path"):  # no clone: "" would mean the server's own folder
                continue
            # Never the project folder itself: a missing clone could then not be cloned again.
            state_dir = Path(project["path"]) / ".pfactory"
            state_dir.mkdir(exist_ok=True)
            with file_claim(state_dir / "auto_fix.lock"):
                await scan_delegated_tasks(project_id)
        except AlreadyDelegatedError:  # file_claim's "held elsewhere"
            logger.info(
                "[delegation_follow] a round is running, skipped project=%s",
                sanitize_log(project_id),
            )
        except Exception as e:  # noqa: BLE001 - next project
            logger.warning(
                "[delegation_follow] failed project=%s err=%s",
                sanitize_log(project_id),
                sanitize_log(e),
            )


async def delegation_follow_loop(interval_seconds: float) -> None:
    """One :func:`follow_delegated_once` per interval until cancelled."""
    while True:
        try:
            await follow_delegated_once()
        except Exception:  # a bad iteration must not kill the loop
            logger.exception("delegation follow iteration failed")
        await asyncio.sleep(interval_seconds)


@contextlib.asynccontextmanager
async def following(minutes: int) -> AsyncIterator[asyncio.Task[None] | None]:
    """The loop for the server's lifetime; 0 minutes turns it off."""
    loop = delegation_follow_loop(minutes * 60) if minutes > 0 else None
    task = asyncio.create_task(loop) if loop else None
    try:
        yield task
    finally:
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
