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

An issue is handed over once per project (#1318): :func:`issue_claim`, then the
task's claim, then a look at the other tasks.

A task is handed over once (#1308), under one file lock (:func:`claim`) from
before the planner until the assignment is answered. :data:`MARKER_FILE` is
written before the assignment and marked confirmed after the answer. It goes on
a refusal, when Recover releases an unconfirmed one, and when the tracker marks
the task declined. A hand-over always has a queue item for the tracker to follow.

Caller is responsible for having already verified that the project's
``gitProvider == "github"`` and that the task wants delegation. This
helper does not gate on either — it assumes the policy decision is done.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import re
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from factory_common.logsafe import sanitize_log
from server.services.git_utils import safe_spec_component
from server.services.task_log_writer import TaskLogWriter
from server.services.task_models import TaskPhase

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
# For routes that would build here a task the person asked to hand over (#1312).
PRESS_START = "'Delegate coding' is ticked: nothing was started here. Press Start to hand it over."
HELD_BACK = "'Delegate coding' is ticked: nothing more is started here."
# The whole HTTP answer: our own text, never an exception's.
NOT_DELEGATED = "Not delegated. The task says why."


ALREADY_DELEGATED = (
    "This task is already handed to Copilot or GitLab Duo, or is being handed "
    "over. Nothing was started."
)
UNCONFIRMED = (
    "This task is perhaps already handed to Copilot or GitLab Duo: the hand-over "
    "is not confirmed. Check the issue first, then use Recover. Nothing was started."
)
RUN_GOING = "A run of this task is already going. Nothing was handed over or started."
ISSUE_STARTING = "This issue is already being started. Nothing was started."
ISSUE_TAKEN = (
    "Another task handed this issue to Copilot or GitLab Duo, or may have. Check the "
    "issue and that task first. Nothing was started."
)
MARKER_FILE = "delegation.json"
LOCK_FILE = "delegation.lock"
# Queue statuses that alone say so: hand-overs from before the marker.
HANDED_OVER_STATUSES = frozenset({"delegated", "in_review"})


class AlreadyDelegatedError(Exception):
    """No run may start; ``detail`` is our own text for the HTTP answer."""

    def __init__(self, detail: str = ALREADY_DELEGATED) -> None:
        super().__init__(detail)
        self.detail = detail


@contextlib.contextmanager
def file_claim(path: Path, detail: str = ALREADY_DELEGATED) -> Iterator[None]:
    """Hold ``path`` alone, across replicas on the shared volume.

    The kernel frees it when the owner process is gone.
    """
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyDelegatedError(detail) from None
        yield


def claim(spec_dir: Path) -> contextlib.AbstractContextManager[None]:
    """One hand-over of a task at a time."""
    return file_claim(spec_dir / LOCK_FILE)


def issue_claim(project_path: Path, issue_number: int) -> contextlib.AbstractContextManager[None]:
    """One start of an issue at a time; take it before the task's :func:`claim`."""
    (project_path / ".pfactory").mkdir(exist_ok=True)
    return file_claim(
        project_path / ".pfactory" / f"issue-{int(issue_number)}.lock", ISSUE_STARTING
    )


def _repo(project_id: str) -> str:
    from server.routes.projects import load_projects  # noqa: PLC0415

    settings = (load_projects().get(project_id) or {}).get("settings") or {}
    return str(settings.get("gitRepo") or "")


def _marker_record(project_id: str, marker: Path) -> dict[str, Any]:
    """The issue and repository a task was handed over for."""
    from server.services.auto_fix_service import _read_task_metadata  # noqa: PLC0415

    try:
        record = json.loads(marker.read_text())
    except (OSError, ValueError):
        record = None  # unreadable: it still counts
    if isinstance(record, dict) and "issueNumber" in record:
        return record
    # A marker from before it named them.
    for item in _queue_items(project_id, marker.parent.name):
        return item
    number = _read_task_metadata(marker.parent).get("githubIssueNumber")
    if number is None and (named := re.match(r"\d+-(?:gh|mr)(\d+)-", marker.parent.name)):
        number = named[1]  # Auto-Fix names the task's folder after its issue
    return {"issueNumber": number}


def refuse_taken_issue(project_id: str, project_path: Path, spec_id: str, number: int) -> None:
    """Raise when another task has, or may have, handed this issue over (#1318)."""
    from server.services.auto_fix_service import get_queue  # noqa: PLC0415

    repo = _repo(project_id)

    def same(record: dict[str, Any]) -> bool:
        other = record.get("repo")  # unknown counts as this one
        return str(record.get("issueNumber")) == str(number) and (
            not repo or not other or other == repo
        )

    queued = any(
        i.get("specId") != spec_id and i.get("status") in HANDED_OVER_STATUSES and same(i)
        for i in get_queue(project_id)
    )
    if queued or any(
        marker.parent.name != spec_id and same(_marker_record(project_id, marker))
        for marker in (project_path / ".pfactory" / "specs").glob(f"*/{MARKER_FILE}")
    ):
        raise AlreadyDelegatedError(ISSUE_TAKEN)


def handing_over(spec_dir: Path) -> bool:
    """Whether a hand-over of this task is running, on any replica."""
    try:
        with (spec_dir / LOCK_FILE).open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def _queue_items(project_id: str, spec_id: str) -> list[dict[str, Any]]:
    from server.services.auto_fix_service import get_queue  # noqa: PLC0415

    return [i for i in get_queue(project_id) if i.get("specId") == spec_id]


def _queued_as_handed_over(project_id: str, spec_id: str) -> bool:
    return any(i.get("status") in HANDED_OVER_STATUSES for i in _queue_items(project_id, spec_id))


def handed_over(project_id: str, spec_id: str, spec_dir: Path) -> bool:
    """Whether the agent has, or may have, this task."""
    return (spec_dir / MARKER_FILE).exists() or _queued_as_handed_over(project_id, spec_id)


def delegation_asked(spec_dir: Path) -> bool:
    """Whether the task is to be handed over, not built here."""
    from server.services.auto_fix_service import _read_task_metadata  # noqa: PLC0415

    return bool(_read_task_metadata(spec_dir).get("enableDelegation"))


def unconfirmed(project_id: str, spec_id: str, spec_dir: Path) -> bool:
    """Whether the only record says the assignment was never answered."""
    if _queued_as_handed_over(project_id, spec_id):
        return False
    try:
        return json.loads((spec_dir / MARKER_FILE).read_text()).get("confirmed") is False
    except (OSError, ValueError, AttributeError):
        return False  # none, or unreadable: nothing says it may be released


def refuse_start(
    project_id: str, spec_id: str, spec_dir: Path, *, own_planner: bool = False
) -> None:
    """Raise when nothing may run here; ``own_planner`` is the hand-over itself."""
    if not own_planner and handing_over(spec_dir):
        raise AlreadyDelegatedError
    if handed_over(project_id, spec_id, spec_dir):
        unsure = unconfirmed(project_id, spec_id, spec_dir)
        raise AlreadyDelegatedError(UNCONFIRMED if unsure else ALREADY_DELEGATED)


async def check_hand_over(
    project_id: str, spec_id: str, spec_dir: Path, agent_service: Any, issue_number: int
) -> None:
    """Under both claims: refuse a second hand-over, and one next to another run."""
    refuse_start(project_id, spec_id, spec_dir, own_planner=True)
    refuse_taken_issue(project_id, spec_dir.parents[2], spec_id, issue_number)
    if await agent_service.is_running_anywhere(f"{project_id}:{spec_id}"):
        raise AlreadyDelegatedError(RUN_GOING)


class NotDelegatedError(Exception):
    """No plan was made or nobody was assigned; the message is our own text."""


async def run_delegation(  # noqa: PLR0913
    *,
    project_id: str,
    project_path: Path,
    spec_id: str,
    issue_number: int,
    provider: Any,  # GitProvider — typed loosely to avoid the import dance
    claimed: bool = False,
) -> dict[str, Any]:
    """Execute the Copilot delegation flow for the given spec + issue.

    Returns a dict describing the outcome: ``{"status": "delegated", ...}``
    on success; ``{"status": "delegated", "warning": "..."}`` if a step
    degraded but the flow still completed (e.g. comment failed to post but
    Copilot was assigned). Raises :class:`NotDelegatedError` when the planner
    failed, timed out or made no plan, or the assignment was refused, and
    :class:`AlreadyDelegatedError` when the task is already handed over or
    running. ``claimed`` says the caller already holds :func:`issue_claim` and
    :func:`claim`.
    """
    spec_id = safe_spec_component(spec_id)  # #335: barrier before it becomes a path
    spec_dir = project_path / ".pfactory" / "specs" / spec_id
    from server.services.agent_service import get_agent_service  # noqa: PLC0415

    with (
        contextlib.nullcontext() if claimed else issue_claim(project_path, issue_number),
        contextlib.nullcontext() if claimed else claim(spec_dir),
    ):
        await check_hand_over(project_id, spec_id, spec_dir, get_agent_service(), issue_number)
        _queue_for_tracker(project_id, spec_id, issue_number)
        return await _hand_over(
            project_id=project_id,
            project_path=project_path,
            spec_id=spec_id,
            issue_number=issue_number,
            provider=provider,
        )


async def _hand_over(
    *, project_id: str, project_path: Path, spec_id: str, issue_number: int, provider: Any
) -> dict[str, Any]:
    """The flow of :func:`run_delegation`, under its claim."""
    from ..services.agent_service import get_agent_service
    from ..websockets.events import broadcast_event, emit_task_status
    from .delegation_formatter import render_plan_as_comment

    task_id = f"{project_id}:{spec_id}"
    spec_dir = project_path / ".pfactory" / "specs" / spec_id
    from core.file_utils import write_json_atomic  # noqa: PLC0415 - path set by git_utils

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
        if "already running" not in str(e):
            raise
        # Not our planner: it may be a full build, so never join it and assign.
        raise AlreadyDelegatedError(RUN_GOING) from None

    proc, timed_out = await _wait_for_planner(agent_service, task_id, proc)
    failure = _planner_failure(spec_dir, proc, timed_out)
    if failure:
        await _record_failure(project_path, project_id, spec_id, failure)
    # The monitor leaves a planner run open (#1308): not built here, so not
    # completed. Written before anything below can fail.
    await agent_service._update_plan_status(
        project_path, spec_id, "backlog", task_id, emit_events=False
    )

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
    delegated_at = datetime.now(UTC).isoformat()
    marker = spec_dir / MARKER_FILE
    # Before the call: if its answer is lost, the agent may still have started.
    record = {"delegatedAt": delegated_at, "issueNumber": issue_number, "repo": _repo(project_id)}
    write_json_atomic(marker, {**record, "confirmed": False})
    await _announce_assignment(project_path, project_id, spec_id)
    try:
        answer = await provider.assign_to_user(str(issue_number), ["Copilot"])
    except NotImplementedError:
        answer = False  # no agent at this provider
    # Only False is a refusal. None is "cannot tell": a second paid run is worse
    # than waiting.
    if answer is False:
        marker.unlink()
        await _record_failure(project_path, project_id, spec_id, ASSIGNMENT_REFUSED)

    # ------------------------------------------------------------------
    # 5. Emit status + broadcast event.
    # ------------------------------------------------------------------
    _mark_queue(
        project_id,
        spec_id,
        status="delegated",
        error=None,  # of an earlier refusal
        delegatedAt=delegated_at,
        updatedAt=delegated_at,
    )
    write_json_atomic(marker, {**record, "confirmed": True})
    await agent_service._update_plan_status(
        project_path, spec_id, "backlog", task_id, emit_events=False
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


async def _announce_assignment(project_path: Path, project_id: str, spec_id: str) -> None:
    """Show the task as running and say what to do if it stays so.

    Left like this by a raise or a stopped server, the card shows "stuck" and
    offers Recover, which releases it.
    """
    from server.services.agent_service import get_agent_service  # noqa: PLC0415
    from server.websockets.events import emit_task_status  # noqa: PLC0415

    task_id = f"{project_id}:{spec_id}"
    await get_agent_service()._update_plan_status(
        project_path, spec_id, "in_progress", task_id, emit_events=False
    )
    spec_dir = project_path / ".pfactory" / "specs" / spec_id
    writer = TaskLogWriter(spec_dir, task_id=task_id, project_id=project_id)
    writer.add_entry(
        spec_id,
        TaskPhase.PLANNING,
        "info",
        "Asking the provider to assign Copilot or GitLab Duo. If this task stays "
        "in progress, check the issue first, then use Recover.",
    )
    # The entry reopens the phase, and an open phase reads as a run.
    writer.set_phase_status(spec_id, TaskPhase.PLANNING, "completed")
    await writer.flush_db()
    await emit_task_status(task_id, "in_progress")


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


def _queue_for_tracker(project_id: str, spec_id: str, issue_number: int) -> None:
    """Set the queue item to planning; Start and the wizard may have none yet."""
    from server.services.auto_fix_service import _upsert_queue_item  # noqa: PLC0415

    now = datetime.now(UTC).isoformat()
    if _queue_items(project_id, spec_id):
        _mark_queue(project_id, spec_id, status="planning", error=None, updatedAt=now)
        return
    _upsert_queue_item(
        project_id,
        {
            "issueNumber": issue_number,
            "repo": _repo(project_id),
            "status": "planning",
            "specId": spec_id,
            "createdAt": now,
            "updatedAt": now,
        },
    )


def _mark_queue(project_id: str, spec_id: str, **fields: str | None) -> None:
    """Update the Auto-Fix queue item of this spec, if it has one."""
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
