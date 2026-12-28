"""Run the Copilot delegation flow for a prepared spec.

Shared by ``auto_fix_service.start_auto_fix`` and the wizard task-start
route (``routes/execution.py::start_task``). Both paths converge here so
there's exactly one place that knows how to:

1. Spawn the planner-only subprocess.
2. **Await** that subprocess to completion (gap #3 from issue #144 — the
   original V1-B inline path returned immediately after spawn, which meant
   the enrichment comment was rendered before ``test_plan.json``
   was written).
3. Render the PFactory enrichment comment.
4. Skip if a previous run already posted an enrichment comment on the same
   issue (bonus dedupe from #144).
5. Post the comment + assign Copilot.
6. Persist the queue/task state + emit a ``task:status`` event.

Without a plan, or when the assignment is refused, the task and the queue item
say why and :class:`NotDelegatedError` is raised (#1305).

Caller is responsible for having already verified that the project's
``gitProvider == "github"`` and that the task wants delegation. This
helper does not gate on either — it assumes the policy decision is done.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from factory_common.logsafe import sanitize_log
from server.services.git_utils import safe_spec_component

logger = logging.getLogger(__name__)


# Marker the formatter emits on every enrichment comment. We grep for it to
# detect a prior delegation run on the same issue so we don't double-post.
ENRICHMENT_MARKER = "## ✨ PFactory enrichment"

# How long to wait for the planner subprocess to write test_plan.json before
# killing it and failing the delegation. 5 min covers the 95p planner runtime.
PLANNER_TIMEOUT_SECONDS = 300
# How long to wait, after the planner exited, for the process monitor to finish.
MONITOR_TIMEOUT_SECONDS = 60

ASSIGNMENT_REFUSED = (
    "the provider did not accept the assignment. Check that Copilot (GitLab: Duo) "
    "is switched on for this repository and that the token may start it"
)
# The whole HTTP answer: our own text, never an exception's.
NOT_DELEGATED = "Not delegated. The task says why."


class NotDelegatedError(Exception):
    """No plan was made or nobody was assigned; the message is our own text."""


async def run_delegation(
    *,
    project_id: str,
    project_path: Path,
    spec_id: str,
    issue_number: int,
    provider: Any,  # GitProvider — typed loosely to avoid the import dance
) -> dict[str, Any]:
    """Execute the Copilot delegation flow for the given spec + issue.

    Returns a dict describing the outcome: ``{"status": "delegated", ...}``
    on success; ``{"status": "delegated", "warning": "..."}`` if a step
    degraded but the flow still completed (e.g. comment failed to post but
    Copilot was assigned). Raises :class:`NotDelegatedError` when the planner
    failed, timed out or made no plan, or the assignment was refused.
    """
    from ..services.agent_service import get_agent_service
    from ..websockets.events import broadcast_event, emit_task_status
    from .delegation_formatter import render_plan_as_comment

    spec_id = safe_spec_component(spec_id)  # #335: barrier before it becomes a path
    task_id = f"{project_id}:{spec_id}"
    spec_dir = project_path / ".pfactory" / "specs" / spec_id

    # ------------------------------------------------------------------
    # 1. Spawn the planner-only subprocess and AWAIT it (gap #3).
    # ------------------------------------------------------------------
    await emit_task_status(task_id, "planning")
    agent_service = get_agent_service()
    try:
        proc = await agent_service.start_task_execution(
            task_id=task_id,
            project_path=project_path,
            spec_id=spec_id,
            auto_continue=True,
            force=True,
            stop_after_planning=True,
        )
    except ValueError as e:
        # "Already running" → another caller is already planning. Wait for
        # the running process to finish before reading the plan file.
        proc = agent_service.running_tasks.get(task_id)
        if "already running" not in str(e) or proc is None:
            raise  # nothing to wait for here, so nothing to judge

    proc, timed_out = await _wait_for_planner(agent_service, task_id, proc)
    failure = _planner_failure(spec_dir, proc, timed_out)
    if failure:
        await _record_failure(project_path, project_id, spec_id, failure)

    # ------------------------------------------------------------------
    # 2. Render the enrichment comment.
    # ------------------------------------------------------------------
    plan_md = render_plan_as_comment(
        spec_dir / "test_plan.json",
        spec_dir / "spec.md",
    )

    # ------------------------------------------------------------------
    # 3. Dedupe — skip if a previous run already posted the marker.
    # ------------------------------------------------------------------
    posted = False
    skipped_dup = False
    try:
        existing = await _existing_enrichment_comment(provider, issue_number)
        if existing is not None:
            logger.info(
                "[delegation_runner] enrichment comment already exists on issue=%s (id=%s) — "
                "skipping re-post",
                sanitize_log(issue_number),
                sanitize_log(existing),
            )
            skipped_dup = True
        else:
            await provider.add_comment(str(issue_number), plan_md)
            posted = True
    except Exception as e:
        logger.warning(
            "[delegation_runner] comment post failed project=%s issue=%s err=%s",
            sanitize_log(project_id),
            sanitize_log(issue_number),
            sanitize_log(e),
        )

    # ------------------------------------------------------------------
    # 4. Assign Copilot.
    # ------------------------------------------------------------------
    try:
        answer = await provider.assign_to_user(str(issue_number), ["Copilot"])
    except NotImplementedError:
        answer = False  # no agent at this provider
    # Only False is a refusal. None is "cannot tell": a second paid run is worse
    # than waiting.
    if answer is False:
        await _record_failure(project_path, project_id, spec_id, ASSIGNMENT_REFUSED)

    # ------------------------------------------------------------------
    # 5. Emit status + broadcast event.
    # ------------------------------------------------------------------
    delegated_at = datetime.now(UTC).isoformat()
    _mark_queue(
        project_id,
        spec_id,
        status="delegated",
        error=None,  # of an earlier refusal
        delegatedAt=delegated_at,
        updatedAt=delegated_at,
    )
    await emit_task_status(task_id, "delegated")
    await broadcast_event(
        "auto_fix:delegated",
        {
            "projectId": project_id,
            "issueNumber": issue_number,
            "specId": spec_id,
            "delegateAgent": "github-copilot",
        },
    )

    return {
        "specId": spec_id,
        "taskId": task_id,
        "status": "delegated",
        "delegatedAt": delegated_at,
        "commentPosted": posted,
        "commentSkippedAsDuplicate": skipped_dup,
        "copilotAssigned": True,
    }


async def _wait_for_planner(agent_service: Any, task_id: str, proc: Any) -> tuple[Any, bool]:
    """Wait for the planner and its monitor: ``(last process, timed_out)``."""
    timed_out = False
    while proc is not None:
        try:
            await asyncio.wait_for(proc.wait(), timeout=PLANNER_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.warning(
                "[delegation_runner] planner timed out after %ss task=%s",
                sanitize_log(PLANNER_TIMEOUT_SECONDS),
                sanitize_log(task_id),
            )
            timed_out = True
            # The monitor retries a failed run only on attempt 1. Our kill must
            # not start a paid run that nothing judges.
            agent_service._task_profiles.setdefault(task_id, {})["attempt"] = 2
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        # The monitor copies the plan out of the worktree after the exit.
        for _ in range(int(MONITOR_TIMEOUT_SECONDS / 0.1)):
            if agent_service.running_tasks.get(task_id) is not proc:
                break
            await asyncio.sleep(0.1)
        # It may also start a retry (profile failover, model fallback); judge that.
        retry = agent_service.running_tasks.get(task_id)
        if timed_out or retry in (None, proc):
            break
        proc = retry
    return proc, timed_out


def _planner_failure(spec_dir: Path, proc: Any, timed_out: bool) -> str | None:
    """Why this run gave nothing to hand over, or None.

    The exit code is not enough: ``run.py`` exits 0 when the planner fails.
    """
    from server.services.delegation_formatter import _iter_subtasks, _read_plan  # noqa: PLC0415

    if timed_out:
        return f"the planner did not finish within {PLANNER_TIMEOUT_SECONDS} s"
    if proc is not None and proc.returncode != 0:
        return f"the planner process exited with code {proc.returncode}"
    if not any(_iter_subtasks(_read_plan(spec_dir / "test_plan.json"))):
        return "the planner did not produce a plan"
    return None


def _mark_queue(project_id: str, spec_id: str, **fields: str | None) -> None:
    """Update the Auto-Fix queue item of this spec; a task may have none."""
    from server.services.auto_fix_service import _upsert_queue_item, get_queue  # noqa: PLC0415

    for item in get_queue(project_id):
        if item.get("specId") == spec_id:
            _upsert_queue_item(project_id, {**item, **fields})


async def _record_failure(
    project_path: Path, project_id: str, spec_id: str, reason: str
) -> NoReturn:
    """Say on the task and the queue item why it was not delegated, then raise."""
    # Lazy, as in run_delegation: agent_service would be an import cycle.
    from server.services.agent_service import get_agent_service  # noqa: PLC0415
    from server.services.task_log_writer import TaskLogWriter  # noqa: PLC0415
    from server.services.task_models import TaskPhase  # noqa: PLC0415
    from server.websockets.events import emit_task_status  # noqa: PLC0415

    task_id = f"{project_id}:{spec_id}"
    # The plan comment is already on the issue when the assignment is refused.
    done = (
        "Nobody was assigned."
        if reason == ASSIGNMENT_REFUSED
        else ("Nothing was posted or assigned.")
    )
    note = f"Not delegated: {reason}. {done}"
    logger.warning(
        "[delegation_runner] not delegated task=%s: %s",
        sanitize_log(task_id),
        sanitize_log(reason),
    )
    spec_dir = project_path / ".pfactory" / "specs" / spec_id
    writer = TaskLogWriter(spec_dir, task_id=task_id, project_id=project_id)
    writer.add_entry(spec_id, TaskPhase.PLANNING, "error", note)
    writer.set_phase_status(spec_id, TaskPhase.PLANNING, "failed")
    await writer.flush_db()
    _mark_queue(
        project_id,
        spec_id,
        status="failed",
        error=note,
        updatedAt=datetime.now(UTC).isoformat(),
    )
    agent_service = get_agent_service()
    await agent_service._update_plan_status(
        project_path, spec_id, "failed", task_id, emit_events=False
    )
    # It writes nothing without phases in the plan; the failed phase in the task
    # log still says so, and other replicas need the board row built from it.
    await agent_service._save_board_now(task_id, spec_dir)
    await emit_task_status(task_id, "human_review", "errors")
    raise NotDelegatedError(reason)


async def _existing_enrichment_comment(provider: Any, issue_number: int) -> int | None:
    """Return the comment ID of any prior PFactory enrichment comment
    on this issue, or None.

    Reads the thread through the provider protocol's ``fetch_comments``
    (Factory#3771), so it works for every provider rather than only GitHub.
    """
    try:
        comments = await provider.fetch_comments(str(issue_number))
    except Exception as e:
        logger.debug(
            "[delegation_runner] could not list comments on issue=%s: %s",
            sanitize_log(issue_number),
            sanitize_log(e),
        )
        return None
    for c in comments:
        if ENRICHMENT_MARKER in c.body and c.id.isdigit():
            return int(c.id)
    return None
