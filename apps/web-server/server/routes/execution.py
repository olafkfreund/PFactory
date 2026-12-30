"""
Task execution routes.

Handles starting, stopping, and monitoring task execution.
"""

import contextlib
import json
import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from factory_common.logsafe import sanitize_log
from server.database.engine import get_db
from server.error_ref import error_message
from server.services import run_leases
from server.services.delegation_runner import (
    MARKER_FILE,
    PRESS_START,
    AlreadyDelegatedError,
    check_hand_over,
    claim,
    delegation_asked,
    handed_over,
    issue_claim,
    refuse_start,
    unconfirmed,
)

from ..services.agent_service import get_agent_service
from ..websockets.events import emit_task_status
from .project_authz import (
    guarded_by,
    require_project_access,
    require_task_access,
    visible_project_ids,
)
from .projects import load_projects, resolve_project_path
from .tasks import _refresh_board, split_task_id, sync_worktree_to_main_spec

logger = logging.getLogger(__name__)

router = APIRouter()

# #1312: a ticked task that cannot be handed over starts nothing.
_BUILD_HERE = (
    "To build it here, create the task again without that box, or set "
    "metadata.enableDelegation to false with PUT /api/tasks/{task_id}."
)
NO_AGENT = (
    "Not started: 'Delegate coding' is ticked, but this project's git provider has no "
    "coding agent (only GitHub and GitLab do). " + _BUILD_HERE
)
NO_ISSUE = (
    "Not started: 'Delegate coding' is ticked, but this task has no linked issue to hand "
    "over. " + _BUILD_HERE
)
NO_SPEC = (
    "Not started: 'Delegate coding' is ticked, but this task has no spec.md to hand over. "
    + _BUILD_HERE
)


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------


class StartTaskRequest(BaseModel):
    """Request to start task execution."""

    auto_continue: bool = Field(True, description="Auto-continue to next phase")
    complexity: str | None = Field(None, description="Complexity override for spec creation")
    # Task execution options (matches frontend TaskStartOptions)
    parallel: bool | None = Field(None, description="Enable parallel execution")
    workers: int | None = Field(None, description="Number of parallel workers")
    model: str | None = Field(None, description="Model override for execution")
    baseBranch: str | None = Field(None, description="Base branch for worktree creation")
    mode: str | None = Field(
        "full",
        description="Execution mode: 'quick' for simplified prompts, 'full' for comprehensive",
    )


class RecoverTaskRequest(BaseModel):
    """Request to recover a stuck task."""

    targetStatus: str | None = Field("backlog", description="Target status after recovery")
    autoRestart: bool = Field(False, description="Auto-restart the task after recovery")


class TaskExecutionStatus(BaseModel):
    """Task execution status response."""

    task_id: str
    is_running: bool
    phase: str | None = None
    message: str | None = None


class RunningTasksResponse(BaseModel):
    """Response listing all running tasks."""

    tasks: list[str]
    count: int


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


@router.get("/running", response_model=RunningTasksResponse)
@guarded_by(visible_project_ids)
async def get_running_tasks(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):
    """Get list of all currently running tasks."""
    agent_service = get_agent_service()
    running = await agent_service.get_running_tasks_anywhere()  # #805: every replica
    visible = await visible_project_ids(getattr(request.state, "user", None), db)
    running = [task_id for task_id in running if task_id.partition(":")[0] in visible]
    return RunningTasksResponse(tasks=running, count=len(running))


@router.get(
    "/{task_id}/status",
    response_model=TaskExecutionStatus,
    dependencies=[Depends(require_task_access("viewer"))],
)
async def get_task_status(task_id: str):
    """Get execution status for a specific task."""
    agent_service = get_agent_service()
    is_running = await agent_service.is_running_anywhere(task_id)

    return TaskExecutionStatus(
        task_id=task_id,
        is_running=is_running,
    )


@router.get("/{task_id}/running", dependencies=[Depends(require_task_access("viewer"))])
async def is_task_running(task_id: str):
    """Check if a specific task is currently running."""
    agent_service = get_agent_service()
    is_running = await agent_service.is_running_anywhere(task_id)

    return {
        "task_id": task_id,
        "is_running": is_running,
    }


@router.post("/{task_id}/start", dependencies=[Depends(require_task_access("member"))])
async def start_task(task_id: str, request: StartTaskRequest, raw_request: Request):
    """Start execution of a task.

    The task must already exist (have a spec directory).
    This will run the planner, coder, and QA agents.
    """
    import logging

    logger = logging.getLogger(__name__)
    logger.info("[StartTask] ===== START ENDPOINT CALLED ===== task_id: %s", sanitize_log(task_id))

    # Parse task ID
    if ":" not in task_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid task ID format. Expected 'project_id:spec_id'",
        )

    project_id, spec_id = split_task_id(task_id)
    project_path = resolve_project_path(project_id)
    spec_dir = project_path / ".pfactory" / "specs" / spec_id

    if not spec_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task/spec not found",
        )

    # #1308: a handed-over task runs nothing here, not even spec creation. A
    # hand-over holds its claim from here, before anything is written or stopped.
    hands_over = _hands_over(project_id, spec_dir)
    try:
        refuse_start(project_id, spec_id, spec_dir)  # this task's own answer first
        # #1318: the issue's claim before the task's, as in Auto-Fix.
        with (
            issue_claim(project_path, hands_over) if hands_over else contextlib.nullcontext(),
            claim(spec_dir) if hands_over else contextlib.nullcontext(),
        ):
            if hands_over:
                await check_hand_over(
                    project_id, spec_id, spec_dir, get_agent_service(), hands_over
                )
            elif blocker := _cannot_hand_over(project_id, spec_dir):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=blocker)
            return await _start_task(task_id, request, raw_request, project_id, spec_id, hands_over)
    except AlreadyDelegatedError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=e.detail) from None


def _hands_over(project_id: str, spec_dir: Path) -> int | None:
    """The issue Start gives to Copilot/Duo instead of building the task, or None."""
    from server.services.auto_fix_service import _read_task_metadata  # noqa: PLC0415

    if not delegation_asked(spec_dir) or _cannot_hand_over(project_id, spec_dir):
        return None
    return _issue_number(_read_task_metadata(spec_dir).get("githubIssueNumber"))


def _cannot_hand_over(project_id: str, spec_dir: Path) -> str | None:
    """Why a task that asks for delegation cannot be handed over, in our words."""
    from server.services.auto_fix_service import _read_task_metadata  # noqa: PLC0415

    delegation = _read_task_metadata(spec_dir)
    if not delegation.get("enableDelegation"):
        return None
    provider_type = (
        ((load_projects().get(project_id) or {}).get("settings") or {}).get("gitProvider")
        or "github"
    ).lower()
    if provider_type not in ("github", "gitlab"):
        return NO_AGENT
    issue_number = delegation.get("githubIssueNumber")
    if _issue_number(issue_number) is None:
        return NO_ISSUE
    if not (spec_dir / "spec.md").exists():
        return NO_SPEC
    return None


def _issue_number(value: object) -> int | None:
    """A linked issue's number: a positive int or digit string, never a bool."""
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    return value if type(value) is int and value > 0 else None


def _refuse_changed(hands_over: int | None, wants_delegation: bool, takes: int | None) -> None:
    """start_task decided on an earlier read; never build on a changed one (#1312)."""
    changed = not (wants_delegation and takes == hands_over) if hands_over else wants_delegation
    if changed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Not started: the task or project settings changed. Press Start again.",
        )


async def _start_task(  # noqa: PLR0913
    task_id: str,
    request: StartTaskRequest,
    raw_request: Request,
    project_id: str,
    spec_id: str,
    hands_over: int | None,
) -> dict[str, Any]:
    """:func:`start_task` once it is known that something may run."""
    project_path = resolve_project_path(project_id)
    spec_dir = project_path / ".pfactory" / "specs" / spec_id
    # Fix 3: Check if a VALID test_plan.json exists - if not, run spec creation first
    # This handles the case where projects.py created the spec directory but spec_runner.py hasn't run yet
    # A valid plan MUST have "phases" array - minimal plans with just {"status": "..."} are invalid
    import logging

    logger = logging.getLogger(__name__)
    test_plan = spec_dir / "test_plan.json"
    logger.info("[StartTask] Checking for test_plan.json at %s", sanitize_log(test_plan))
    logger.info("[StartTask] test_plan.json exists: %s", sanitize_log(test_plan.exists()))

    # Check if plan is valid (has phases/subtasks structure)
    plan_is_valid = False
    if test_plan.exists():
        try:
            import json

            plan_data = json.loads(test_plan.read_text())
            # Valid plan must have "phases" key (even if empty array)
            plan_is_valid = "phases" in plan_data and isinstance(
                plan_data.get("phases"), (list, dict)
            )
            logger.info(
                "[StartTask] Plan validity check: has_phases=%s, keys=%s",
                sanitize_log(plan_is_valid),
                sanitize_log(list(plan_data.keys())),
            )

            # Guard against re-starting a completed task
            if plan_data.get("status") == "done":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot start a completed task. Reset the task status first.",
                )
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("[StartTask] Failed to parse test_plan.json: %s", sanitize_log(e))
            plan_is_valid = False

    # A hand-over to Copilot/Duo plans for itself, so no spec creation first. An
    # Auto-Fix task keeps its flags in requirements.json only (#1305).
    from server.services.auto_fix_service import _read_task_metadata  # noqa: PLC0415

    delegation = _read_task_metadata(spec_dir)
    provider_type = (
        ((load_projects().get(project_id) or {}).get("settings") or {}).get("gitProvider")
        or "github"
    ).lower()
    issue_number = _issue_number(delegation.get("githubIssueNumber"))
    wants_delegation = bool(delegation.get("enableDelegation"))
    _refuse_changed(
        hands_over,
        wants_delegation,
        issue_number if provider_type in ("github", "gitlab") else None,
    )

    if not hands_over and (not test_plan.exists() or not plan_is_valid):
        # Need to run spec creation first - read title/description from requirements.json
        import json
        from datetime import datetime

        logger.info(
            "[StartTask] No valid implementation plan found, will run spec creation for %s",
            sanitize_log(task_id),
        )
        requirements_file = spec_dir / "requirements.json"
        if not requirements_file.exists():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Task has no implementation plan and no requirements.json for spec creation",
            )

        try:
            requirements = json.loads(requirements_file.read_text())
            title = requirements.get("title", spec_id)
            description = requirements.get("description", "")
        except json.JSONDecodeError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid requirements.json format",
            )

        # Read complexity from request, or fall back to task metadata
        complexity = request.complexity
        if not complexity:
            metadata = requirements.get("metadata", {})
            meta_complexity = metadata.get("complexity")
            if meta_complexity in ("simple", "standard", "complex"):
                complexity = meta_complexity

        # === FAST PATH: Simple tasks skip spec creation entirely ===
        if complexity == "simple":
            logger.info(
                "[StartTask] Simple task fast path: generating spec + plan programmatically for %s",
                sanitize_log(task_id),
            )

            # 1. Generate minimal spec.md
            spec_file = spec_dir / "spec.md"
            if not spec_file.exists():
                spec_content = f"# {title}\n\n{description}\n"
                spec_file.write_text(spec_content)

            # 2. Generate test_plan.json with 1 subtask
            plan_data = {
                "feature": title,
                "workflow_type": "feature",
                "status": "in_progress",
                "current_phase": "coding",
                "phases": [
                    {
                        "phase": 1,
                        "name": "Implementation",
                        "subtasks": [
                            {
                                "id": "1.1",
                                "description": f"{title}: {description}" if description else title,
                                "status": "pending",
                            }
                        ],
                    }
                ],
                "last_updated": datetime.now().isoformat(),
            }
            test_plan.write_text(json.dumps(plan_data, indent=2))

            # 3. Pre-approve (skip review gate)
            review_state_file = spec_dir / "review_state.json"
            review_state_file.write_text(
                json.dumps(
                    {
                        "approved": True,
                        "approved_by": "auto-simple",
                        "approved_at": datetime.now().isoformat(),
                    },
                    indent=2,
                )
            )

            # 4. Set task_metadata for quick mode + reduced thinking
            task_metadata_file = spec_dir / "task_metadata.json"
            task_metadata = {}
            if task_metadata_file.exists():
                try:
                    task_metadata = json.loads(task_metadata_file.read_text())
                except (json.JSONDecodeError, OSError):
                    pass
            task_metadata["complexity"] = "simple"
            task_metadata["mode"] = "quick"
            task_metadata["isAutoProfile"] = True
            task_metadata["phaseThinking"] = {
                "spec": "low",
                "planning": "low",
                "coding": "medium",
                "qa": "low",
            }
            task_metadata_file.write_text(json.dumps(task_metadata, indent=2))

            # Mark plan as valid so we fall through to the execution path below
            plan_is_valid = True
            logger.info("[StartTask] Fast path: spec + plan generated, proceeding to execution")

        else:
            # === STANDARD PATH: Run full spec creation ===
            agent_service = get_agent_service()

            try:
                await agent_service.start_spec_creation(
                    task_id=task_id,
                    project_path=project_path,
                    title=title,
                    description=description,
                    complexity=complexity,
                    auto_continue=request.auto_continue,
                )

                # Persist status to test_plan.json for page refresh survival
                # Create minimal plan file if it doesn't exist
                try:
                    if test_plan.exists():
                        plan = json.loads(test_plan.read_text())
                    else:
                        plan = {}
                    plan["status"] = "in_progress"
                    plan["phase"] = "spec_creation"
                    test_plan.write_text(json.dumps(plan, indent=2))
                    logger.info(
                        "[StartTask] Persisted status=in_progress (spec creation) to %s",
                        sanitize_log(test_plan),
                    )
                except (json.JSONDecodeError, OSError) as e:
                    logger.warning(
                        "[StartTask] Failed to persist spec creation status: %s", sanitize_log(e)
                    )

                _refresh_board(project_id, spec_dir)
                # Emit status to show spec creation in progress
                await emit_task_status(task_id, "in_progress")
                return {
                    "success": True,
                    "task_id": task_id,
                    "message": "Spec creation started (no implementation plan found)",
                }
            except AlreadyDelegatedError:
                raise
            except run_leases.RunAlreadyActiveError:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail="Task is already running"
                ) from None
            except Exception as e:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=error_message(
                        logger, "Failed to start spec creation", e, "Failed to start spec creation"
                    ),
                )

    # Sync runtime options to task_metadata.json for backend to read
    # This ensures model/thinking/baseBranch overrides are available to run.py
    import json

    task_metadata_file = spec_dir / "task_metadata.json"
    task_metadata = {}
    if task_metadata_file.exists():
        try:
            task_metadata = json.loads(task_metadata_file.read_text())
        except json.JSONDecodeError:
            pass

    # Apply runtime overrides
    if request.model:
        task_metadata["model"] = request.model
    if request.baseBranch:
        task_metadata["baseBranch"] = request.baseBranch

    # Write updated task_metadata.json if we have any settings
    if task_metadata:
        task_metadata_file.write_text(json.dumps(task_metadata, indent=2))

    # Determine mode: use request mode if provided, otherwise fall back to task_metadata
    effective_mode = request.mode
    if not effective_mode or effective_mode == "full":
        # Check if mode was set during task creation
        effective_mode = task_metadata.get("mode", "full")

    # Auto-derive quick mode from simple complexity
    if effective_mode == "full":
        task_complexity = task_metadata.get("complexity")
        if task_complexity == "simple":
            effective_mode = "quick"
            logger.info("[StartTask] Auto-derived quick mode from simple complexity")

    agent_service = get_agent_service()

    # Check if plan was manually approved - if so, use --force to bypass review check
    force_execution = False
    review_state_file = spec_dir / "review_state.json"
    if review_state_file.exists():
        try:
            review_data = json.loads(review_state_file.read_text())
            if review_data.get("approved", False):
                force_execution = True
                logger.info(
                    "[StartTask] Plan was manually approved for %s, using --force",
                    sanitize_log(task_id),
                )
        except (json.JSONDecodeError, OSError):
            pass

    if agent_service.is_running(task_id):
        if force_execution:
            # Plan was approved — clean up stale spec creation process before starting execution
            logger.info(
                "[StartTask] Cleaning up stale spec creation process for approved task %s",
                sanitize_log(task_id),
            )
            try:
                await agent_service.stop_task(task_id)
            except Exception as stop_err:
                logger.warning(
                    "[StartTask] Failed to stop stale process: %s", sanitize_log(stop_err)
                )
                agent_service.running_tasks.pop(task_id, None)
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Task is already running",
            )
    elif await agent_service.is_running_anywhere(task_id):
        # #805: another replica runs it. An approved plan replaces the stale
        # spec-creation run there, as the local branch above does here.
        if not force_execution:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Task is already running",
            )
        if not await run_leases.stop_and_wait("task", task_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Task is still stopping on another replica; retry shortly",
            )

    # If review is required but not yet approved, set human_review status
    # and return early WITHOUT starting the subprocess (which would just exit)
    if not force_execution:
        task_metadata_file = spec_dir / "task_metadata.json"
        require_review = False
        if task_metadata_file.exists():
            try:
                tm = json.loads(task_metadata_file.read_text())
                require_review = tm.get("requireReviewBeforeCoding", False)
            except (json.JSONDecodeError, OSError):
                pass

        if require_review:
            try:
                if test_plan.exists():
                    plan = json.loads(test_plan.read_text())
                    plan["status"] = "human_review"
                    plan["reviewReason"] = "plan_review"
                    test_plan.write_text(json.dumps(plan, indent=2))
                    logger.info(
                        "[StartTask] Plan requires approval for %s, set human_review",
                        sanitize_log(task_id),
                    )
            except (json.JSONDecodeError, OSError) as e:
                logger.warning(
                    "[StartTask] Failed to persist human_review status: %s", sanitize_log(e)
                )

            _refresh_board(project_id, spec_dir)
            await emit_task_status(task_id, "human_review", "plan_review")

            return {
                "success": True,
                "task_id": task_id,
                "message": "Task requires plan approval before coding can begin",
                "status": "human_review",
                "reviewReason": "plan_review",
            }

    # Extract user_id from auth context for email notifications
    _user = getattr(raw_request.state, "user", None)
    _user_id = _user["id"] if isinstance(_user, dict) and _user.get("id") else ""

    # Delegation branch (gap #1 from #144) — when the task asks for
    # Copilot delegation AND the project's git provider is GitHub AND we
    # know which issue this task came from, hand off to the shared
    # delegation runner instead of running the local coder/QA pipeline.
    if wants_delegation and provider_type in ("github", "gitlab") and issue_number is not None:
        from server.services.delegation_runner import (
            NOT_DELEGATED,
            NotDelegatedError,
            run_delegation,
        )

        from ..services.auto_fix_service import _provider_for

        try:
            provider = _provider_for(project_id)
            result = await run_delegation(
                project_id=project_id,
                project_path=project_path,
                spec_id=spec_id,
                issue_number=issue_number,
                provider=provider,
                claimed=hands_over is not None,
            )
        except AlreadyDelegatedError:
            raise  # start_task answers 409
        except NotDelegatedError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=NOT_DELEGATED
            ) from None
        except Exception as e:
            logger.exception("[StartTask] Delegation failed for %s", sanitize_log(task_id))
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=error_message(logger, "Delegation failed", e, "Delegation failed"),
            )
        return {
            "success": True,
            "task_id": task_id,
            "status": "delegated",
            "delegatedAt": result["delegatedAt"],
            "commentPosted": result["commentPosted"],
            "commentSkippedAsDuplicate": result["commentSkippedAsDuplicate"],
            "copilotAssigned": result["copilotAssigned"],
        }

    try:
        await agent_service.start_task_execution(
            task_id=task_id,
            project_path=project_path,
            spec_id=spec_id,
            auto_continue=request.auto_continue,
            base_branch=request.baseBranch,
            mode=effective_mode,
            force=force_execution,
            user_id=_user_id,
        )

        # Persist status to test_plan.json for page refresh survival
        # This ensures the task shows as "in_progress" even after browser refresh
        try:
            if test_plan.exists():
                plan = json.loads(test_plan.read_text())
                plan["status"] = "in_progress"
                test_plan.write_text(json.dumps(plan, indent=2))
                logger.info(
                    "[StartTask] Persisted status=in_progress to %s", sanitize_log(test_plan)
                )
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("[StartTask] Failed to persist status: %s", sanitize_log(e))

        _refresh_board(project_id, spec_dir)
        # Emit status change for real-time frontend update
        await emit_task_status(task_id, "in_progress")
    except AlreadyDelegatedError:
        raise
    except run_leases.RunAlreadyActiveError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Task is already running"
        ) from None
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_message(logger, "Failed to start task", e, "Failed to start task"),
        )

    return {
        "success": True,
        "task_id": task_id,
        "message": "Task execution started",
    }


@router.post("/{task_id}/stop", dependencies=[Depends(require_task_access("member"))])
async def stop_task(task_id: str):
    """Stop a running task."""
    agent_service = get_agent_service()

    if not agent_service.is_running(task_id):
        # #805: the run may live on another replica; its owner stops it.
        if await run_leases.request_stop("task", task_id):
            return {
                "success": True,
                "task_id": task_id,
                "message": "Stop requested on the replica running it",
            }
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task is not running",
        )

    success = await agent_service.stop_task(task_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to stop task",
        )

    # Emit status change for real-time frontend update
    await emit_task_status(task_id, "backlog")

    return {
        "success": True,
        "task_id": task_id,
        "message": "Task stopped",
    }


def _release_unconfirmed(project_id: str, spec_id: str, spec_dir: Path) -> bool:
    """Release a hand-over that was never answered; 409 on any other (#1308).

    True when released: Recover then starts nothing by itself.
    """
    try:
        with claim(spec_dir):
            if unconfirmed(project_id, spec_id, spec_dir):
                (spec_dir / MARKER_FILE).unlink(missing_ok=True)
                return True
            if handed_over(project_id, spec_id, spec_dir):
                raise AlreadyDelegatedError
    except AlreadyDelegatedError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=e.detail) from None
    return False


@router.post("/{task_id}/recover", dependencies=[Depends(require_task_access("member"))])
async def recover_task(task_id: str, request: RecoverTaskRequest = RecoverTaskRequest()):
    """Recover a stuck task by resetting its status.

    Use this when a task shows as running but the process has died.
    Optionally auto-restart the task after recovery.
    """

    # Parse task ID
    if ":" not in task_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid task ID format. Expected 'project_id:spec_id'",
        )

    project_id, spec_id = split_task_id(task_id)
    project_path = resolve_project_path(project_id)
    spec_dir = project_path / ".pfactory" / "specs" / spec_id

    if not spec_dir.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task/spec not found",
        )

    # #1308: before anything is stopped or written.
    # A released hand-over restarts nothing: the call releases, so it comes first.
    auto_restart = not _release_unconfirmed(project_id, spec_id, spec_dir) and request.autoRestart

    # Clean up from running_tasks if present
    agent_service = get_agent_service()
    # #805: never recover (and possibly restart) a task another replica still
    # runs -- ask it to stop first.
    remote = task_id not in agent_service.running_tasks and await run_leases.is_active(
        "task", task_id
    )
    if remote and not await run_leases.stop_and_wait("task", task_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task is still running on another replica; retry shortly",
        )
    if task_id in agent_service.running_tasks:
        try:
            proc = agent_service.running_tasks[task_id]
            proc.terminate()
            await proc.wait()
        except Exception:
            pass
        # Only delete if still present (might have been cleaned up by monitor)
        if task_id in agent_service.running_tasks:
            del agent_service.running_tasks[task_id]

    # Sync from worktree to main spec first to preserve progress
    sync_worktree_to_main_spec(project_path, spec_id)

    # Reset status in test_plan.json
    plan_file = spec_dir / "test_plan.json"
    plan = {}
    if plan_file.exists():
        try:
            plan = json.loads(plan_file.read_text())
        except json.JSONDecodeError:
            pass

    # Reset status from request body or default to backlog
    reset_status = request.targetStatus or "backlog"
    auto_restarted = False
    # #1312: a restart here would build a task that is to be handed over.
    auto_restart_error = PRESS_START if auto_restart and delegation_asked(spec_dir) else None

    # Reset any reviewReason when moving out of human review states
    if reset_status in ("backlog", "in_progress", "ai_review", "done"):
        plan.pop("reviewReason", None)

    plan["status"] = reset_status
    plan_file.write_text(json.dumps(plan, indent=2))

    # Auto-restart if requested
    if auto_restart and not auto_restart_error:
        try:
            await agent_service.start_task_execution(
                task_id=task_id,
                project_path=project_path,
                spec_id=spec_id,
                auto_continue=True,
            )
            auto_restarted = True
            reset_status = "in_progress"

            # Persist updated status so UI doesn't immediately revert to backlog on refresh
            plan["status"] = reset_status
            plan.pop("reviewReason", None)
            plan_file.write_text(json.dumps(plan, indent=2))
        except Exception:
            # If auto-restart fails, still return success for recovery
            logger.exception("Auto-restart failed for %s", sanitize_log(task_id))
            auto_restart_error = "Auto-restart failed; task remains in reset state"

    _refresh_board(project_id, spec_dir)
    # Emit status change via WebSocket (single final status to avoid UI flicker)
    await emit_task_status(task_id, reset_status)

    # Return wrapped response to match frontend expectations
    return {
        "success": True,
        "data": {
            "task_id": task_id,
            "message": "Task recovered"
            + (" and restarted" if auto_restarted else f" and reset to {reset_status}"),
            "newStatus": reset_status,
            "autoRestarted": auto_restarted,
            "autoRestartError": auto_restart_error,
            "recovered": True,
        },
    }


@router.post("/create-and-run", dependencies=[Depends(require_project_access("member"))])
async def create_and_run_task(
    project_id: str,
    title: str,
    description: str,
    request: StartTaskRequest,
):
    """Create a new task and immediately start execution.

    This is a convenience endpoint that combines task creation
    with spec creation and execution.
    """
    project_path = resolve_project_path(project_id)
    agent_service = get_agent_service()

    # Generate a temporary task ID for spec creation
    import uuid

    temp_task_id = f"{project_id}:pending-{uuid.uuid4().hex[:8]}"

    try:
        await agent_service.start_spec_creation(
            task_id=temp_task_id,
            project_path=project_path,
            title=title,
            description=description,
            complexity=request.complexity,
            auto_continue=request.auto_continue,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_message(
                logger, "Failed to start task creation", e, "Failed to start task creation"
            ),
        )

    return {
        "success": True,
        "task_id": temp_task_id,
        "message": "Task creation started. Connect to WebSocket for progress updates.",
    }
