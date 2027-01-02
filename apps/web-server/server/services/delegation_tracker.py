"""Track delegated tasks for the resulting Copilot PR.

The server runs this itself (``background/delegation_follow.py``, #1310), and an
Auto-Fix round (``POST /api/projects/{id}/auto-fix/check-new``) still runs it for
its project. Both hold the project's round lock. Nothing here starts a run.
For every queue item with status ``delegated``:

1. Search the provider's PRs, whatever their state, by Copilot's bot login
   that reference the originating issue number. A closed or merged one is an
   answer too.
2. If a match is found: transition the queue item to ``in_review``,
   persist the resulting PR number, emit a ``task:status`` WebSocket
   event so the UI updates without a refresh.
3. If 24 hours have elapsed with no matching PR: transition the queue
   item to ``declined`` and emit a notice so the user can choose to
   re-run with the local agent.

The tracker is provider-aware only for GitHub today. GitLab Duo
delegation lands in V1.5 (#98); ADO is permanently unsupported.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from factory_common.logsafe import sanitize_log
from server.error_ref import error_message
from server.services.delegation_runner import MARKER_FILE, AlreadyDelegatedError, claim
from server.services.git_utils import safe_spec_component

logger = logging.getLogger(__name__)

# Copilot Coding Agent posts PRs under one of these logins. We accept
# either spelling to be resilient to GitHub renaming the bot.
COPILOT_PR_AUTHORS = frozenset(
    {
        "copilot-swe-agent",
        "github-copilot[bot]",
        "github-copilot",
        "copilot-swe-agent[bot]",
        "copilot",
    }
)

# GitLab Duo Workflow posts MRs under one of these usernames. The exact
# username may shift across GitLab versions; we accept the common forms.
GITLAB_DUO_MR_AUTHORS = frozenset(
    {
        "gitlab-duo",
        "gitlab-duo[bot]",
        "gitlab-bot",
        "duo",
    }
)

# Unified set used by the per-PR matcher — it doesn't care which vendor
# authored the PR, only that it's an AI-bot we delegated to.
_DELEGATED_PR_AUTHORS = COPILOT_PR_AUTHORS | GITLAB_DUO_MR_AUTHORS

DECLINE_AFTER_HOURS = 24
_PR_LIMIT = 200
# A pull request this much older than the hand-over is from an earlier one.
_HANDOVER_SLACK = timedelta(minutes=60)


async def scan_delegated_tasks(project_id: str) -> dict[str, Any]:
    """Inspect every delegated queue item and advance its status if possible.

    Returns a summary of transitions made this pass — useful for the
    caller (``check_new_and_start_all``) to surface in logs/responses.
    """
    from .auto_fix_service import _provider_for, get_queue

    queue = get_queue(project_id)
    delegated = [q for q in queue if q.get("status") == "delegated"]
    if not delegated:
        return {"checked": 0, "promoted": [], "declined": []}

    try:
        # Off the loop: without ``gitRepo`` it asks git for the repository.
        provider = await asyncio.to_thread(_provider_for, project_id)
    except Exception as e:
        logger.warning(
            "[delegation_tracker] provider unavailable project=%s err=%s",
            sanitize_log(project_id),
            sanitize_log(e),
        )
        return {
            "checked": 0,
            "promoted": [],
            "declined": [],
            "error": error_message(logger, "operation failed", e, "The operation failed"),
        }

    # GitHub Copilot (V1) and GitLab Duo Workflow (V1.5) are both wired.
    # Azure DevOps has no autonomous agent equivalent — skip with a notice.
    provider_type_str = str(getattr(provider, "provider_type", "")).lower()
    is_supported = provider_type_str.endswith("github") or provider_type_str.endswith("gitlab")
    if not is_supported:
        return {
            "checked": len(delegated),
            "promoted": [],
            "declined": [],
            "skipped": f"unsupported provider: {provider_type_str}",
        }

    promoted: list[dict[str, Any]] = []
    declined: list[dict[str, Any]] = []

    try:
        prs, incomplete = await _fetch_prs(provider, delegated)
    except Exception as e:
        logger.warning(
            "[delegation_tracker] fetch_prs failed project=%s err=%s",
            sanitize_log(project_id),
            sanitize_log(e),
        )
        return {
            "checked": len(delegated),
            "promoted": [],
            "declined": [],
            "error": error_message(logger, "operation failed", e, "The operation failed"),
        }

    now = datetime.now(UTC)
    # Sent after the writes: an await between them lets another writer in.
    events: list[tuple[dict[str, Any], str, int | None]] = []

    for item in delegated:
        issue_number = item.get("issueNumber")
        if issue_number is None:
            continue

        handed_over_at = _parse_iso(item.get("delegatedAt"))
        match = _find_copilot_pr_for_issue(
            prs, issue_number, handed_over_at - _HANDOVER_SLACK if handed_over_at else None
        )
        if match is not None:
            updated = dict(item)
            updated["status"] = "in_review"
            updated["prNumber"] = match["number"]
            updated["prUrl"] = match["url"]
            updated["updatedAt"] = now.isoformat()
            # Skipped if the item changed while we waited; the next poll looks again.
            if _store(project_id, item, updated):
                promoted.append(
                    {
                        "issueNumber": issue_number,
                        "prNumber": match["number"],
                        "prUrl": match["url"],
                    }
                )
                events.append((item, "in_review", match["number"]))
            continue

        # No match yet — check the decline window.
        delegated_at = _parse_iso(item.get("delegatedAt") or item.get("updatedAt"))
        # A wrong 'declined' can cost a second paid run: only on a whole list.
        if (
            not incomplete
            and delegated_at is not None
            and now - delegated_at >= timedelta(hours=DECLINE_AFTER_HOURS)
        ):
            updated = dict(item)
            updated["status"] = "declined"
            updated["declinedAt"] = now.isoformat()
            updated["updatedAt"] = now.isoformat()
            if _store(project_id, item, updated):
                declined.append({"issueNumber": issue_number})
                events.append((item, "declined", None))

    for item, new_status, pr_number in events:
        await _emit_status(project_id, item, new_status, pr_number=pr_number)

    logger.info(
        "[delegation_tracker] scan project=%s delegated=%d promoted=%d declined=%d",
        sanitize_log(project_id),
        len(delegated),
        len(promoted),
        len(declined),
    )
    return {"checked": len(delegated), "promoted": promoted, "declined": declined}


async def _fetch_prs(provider: Any, delegated: list[dict[str, Any]]) -> tuple[list[Any], bool]:
    """The provider's PRs in every state, and whether some may be missing."""
    from runners.github.providers.protocol import PRFilters  # noqa: PLC0415

    # GitLab's ``fetch_prs`` logs and drops a merge request that fails to load.
    dropped: list[int] = []
    fetch_one: Any = getattr(provider, "fetch_pr", None)

    async def noting(number: int) -> Any:
        try:
            return await fetch_one(number)
        except Exception:
            dropped.append(number)
            raise

    if fetch_one is not None:
        provider.fetch_pr = noting

    starts = [_parse_iso(q.get("delegatedAt")) for q in delegated]
    known = [start for start in starts if start is not None]
    # Only a narrowing: the gh and GitLab providers ignore ``since``.
    since = min(known) - _HANDOVER_SLACK if known and len(known) == len(starts) else None
    prs = await provider.fetch_prs(PRFilters(state="all", since=since, limit=_PR_LIMIT))
    # A full list that does not reach back past ``since`` may have left a PR out.
    cut_off = len(prs) >= _PR_LIMIT and (since is None or all(p.updated_at >= since for p in prs))
    return prs, cut_off or bool(dropped)


def _store(project_id: str, item: dict[str, Any], updated: dict[str, Any]) -> bool:
    """Write a hand-over's queue item under its claim; a busy one waits a round.

    Declined also removes the record, in the same step (#1308).
    """
    from server.routes.projects import load_projects  # noqa: PLC0415 - routes import services
    from server.services.auto_fix_service import _upsert_queue_item  # noqa: PLC0415

    root = (load_projects().get(project_id) or {}).get("path")
    spec_id = item.get("specId")
    spec_dir = None
    if root and spec_id:
        spec_dir = Path(root) / ".pfactory" / "specs" / safe_spec_component(spec_id)
        if not spec_dir.is_dir():
            spec_dir = None  # deleted: nothing to claim or to unblock
    try:
        with claim(spec_dir) if spec_dir else contextlib.nullcontext():
            if not _upsert_queue_item(project_id, updated, expected=item):
                return False
            if spec_dir and updated["status"] == "declined":
                (spec_dir / MARKER_FILE).unlink(missing_ok=True)
    except AlreadyDelegatedError:
        return False
    return True


def _find_copilot_pr_for_issue(
    prs: list[Any], issue_number: int, not_before: datetime | None = None
) -> dict[str, Any] | None:
    """Return a PR/MR that (a) was authored by an AI bot we delegated to
    (Copilot OR GitLab Duo), (b) references ``#{issue_number}`` in its title
    or body and (c) was not created before ``not_before``. An open or merged
    one wins over one that was closed without merging.

    The PR objects come from ``GitProvider.fetch_prs`` so they expose the
    ``PRData`` fields — same shape for GitHub and GitLab.
    """
    needle = re.compile(rf"#{int(issue_number)}(?!\d)")
    closed = None
    for pr in prs:
        # ``gh`` prints an app as ``app/<name>``.
        author = (getattr(pr, "author", "") or "").lower().removeprefix("app/")
        if author not in _DELEGATED_PR_AUTHORS:
            continue
        title = getattr(pr, "title", "") or ""
        body = getattr(pr, "body", "") or ""
        if not (needle.search(title) or needle.search(body)):
            continue
        if not_before is not None and pr.created_at < not_before:
            continue
        match = {"number": getattr(pr, "number", 0), "url": getattr(pr, "url", "")}
        if str(getattr(pr, "state", "")).lower() != "closed":
            return match
        closed = closed or match
    return closed


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        # Python tolerates the "Z" suffix only via fromisoformat in 3.11+.
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


async def _emit_status(
    project_id: str,
    item: dict[str, Any],
    new_status: str,
    pr_number: int | None = None,
) -> None:
    """Broadcast a ``task:status`` event for the delegated item."""
    spec_id = item.get("specId")
    if not spec_id:
        return
    try:
        from ..websockets.events import emit_task_status

        task_id = f"{project_id}:{spec_id}"
        await emit_task_status(task_id, new_status)
        if pr_number is not None:
            logger.info(
                "[delegation_tracker] task %s → %s (PR #%s)",
                sanitize_log(task_id),
                sanitize_log(new_status),
                sanitize_log(pr_number),
            )
    except Exception as e:  # pragma: no cover — never let WebSocket errors abort tracking
        logger.warning(
            "[delegation_tracker] emit_status failed project=%s spec=%s err=%s",
            sanitize_log(project_id),
            sanitize_log(spec_id),
            sanitize_log(e),
        )
