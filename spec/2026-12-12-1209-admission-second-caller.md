---
status: approved
issue: 1209
intent: intent/2026-12-12-1209-admission-second-caller.md
---

# Spec: one run per job, and a cancelled grant frees only its own slot

## Design

Three small changes, built on PR #1204's branch.

### 1. The store gets a conditional release

`JobStateStore` (`apps/web-server/server/jobstore/store.py`) gets `release_grant(job_id, started_at, *, error) -> bool`. It is one UPDATE:

```sql
UPDATE job_states
   SET service_status = 'failed', lifecycle_state = 'failed',
       error = :error, ended_at = now, lease_expires_at = NULL
 WHERE job_id = :job_id
   AND lifecycle_state = 'running'
   AND admission ->> 'started_at' = :started_at
```

It returns True when a row matched. `try_start` already writes `admission.started_at` (an ISO timestamp with microseconds) on every grant and returns it, so the value identifies one grant and no schema change is needed. In SQLAlchemy the JSON comparison is `JobState.admission["started_at"].as_string() == started_at`, which works on PostgreSQL and SQLite. The write is atomic, so a release racing a reclaim or a new grant either matches its own grant or matches nothing.

### 2. The service refuses a second run and releases conditionally

In `PlanService._durable_admit`, the answer of `try_start` is read. When it is a dict with `granted` exactly `False`, the caller raises `EmitInProgressError("session '<id>' is already being processed; retry")` and starts nothing: no lease renewal, no worker thread. `SlotDenied` (cap full) still waits and retries as today.

`_release_cancelled_grant` calls `store.release_grant(session_id, <the grant's admission.started_at>, error="caller cancelled before work started (#1188)")` in place of the unconditional `upsert`. The rest of the function, and #1204's detached release, stay as they are.

`EmitInProgressError` is reused on purpose. It is already the service's "someone else is on it, retry" error, the routes already map it to 409 elsewhere, and the two internal callers of `process_async` (`bootstrap_issue_stage` and `poll_issue_stage`, both run from `stage_poller.py`) already catch it and try again on the next tick.

### 3. What the callers answer

How each `process_async` caller answers today, and after this change:

| Caller | Today for a service error | For "already being processed" |
|---|---|---|
| `plan_pipeline.process` (line 651) | `StaleSessionError` 409, `ArtifactSessionError` 409, `PlanInputError` 400, other `PlanServiceError` 404 | **409** (added to the `StaleSessionError` arm) |
| `plan_pipeline.apply_suggestions` (line 698) | the same chain | **409** (the same change) |
| `github.py` PR intake (line 586) | `PlanServiceError` 400 | unchanged: it processes a session it created a moment before, so the row cannot be running |
| `bootstrap_issue_stage`, `poll_issue_stage` | the stage poller logs `EmitInProgressError` at debug and retries next tick | unchanged, retried next tick |

Without the route change the new error would fall into the generic `PlanServiceError` arm and say 404, "no such session", which is false.

Why 409 and not "return the running session": both routes exist to return the result of processing what the caller just submitted. `process` may carry an edit and promises that the review it returns describes that text; `apply_suggestions` returns the verdict after the accepted suggestions. Returning the session of the run that was already in progress would hand back a `processing` session, or a result for older text, as if it were the answer. 409 says the truth: nothing ran for this call, retry.

## Alternatives rejected

- **Return the running session with 200.** Rejected above: it reports someone else's run as this call's result.
- **Wait for the running job, then run.** The second caller would queue like a `SlotDenied` caller and run once the first ends. It keeps "edit then re-run" in one call, but a double click then runs the pipeline twice (LLM cost twice), and after a pod crash the caller would hang until the lease lapses (10 minutes by default) instead of getting an answer.
- **Only the conditional release, keep starting on `granted: False`.** Leaves two pipelines on one session and one slot; the owner decided against it on the issue.
- **Only the refusal, keep the unconditional release.** With the refusal the reported sequence is closed, but a release delayed past a reclaim and a new grant would still fail the new owner's row. The owner asked for both.
- **A new lease-token column.** A migration for something `admission.started_at` already provides.
- **A new exception class.** `EmitInProgressError` already has the meaning and the handlers.

## Risks

- **A retry right after a pod crash is refused until the lease lapses.** The dead pod's row stays `running` until its lease expires (`PFACTORY_PLAN_LEASE_TTL_SECONDS`, default 600 s). Today a retry in that window is told `granted: False` and runs anyway; after this change it gets 409 until the lease lapses and the next grant reclaims the row. That is the price of never running two pipelines on one row.
- **An edit or accepted suggestions are saved before the 409.** Both routes write first and process second. If the session is already running, the write is kept and the re-run is refused. Retrying the same `process` call is safe (the same edit is applied again). Retrying `apply_suggestions` may find its suggestions already applied; the caller can call `process` instead. Today the same request starts a second concurrent pipeline, which is worse.
- **Two grants of one row with the same `started_at`.** They would need the same microsecond timestamp on the same job after a release in between; not a practical risk.
- **PR #1204 changes before it merges.** This branch is based on its head `304c8fe0`; a later change there means merging it in again.
- No host or deployment is touched.

## Verification

- O1: a service test on the fake store. The first caller's grant is committed and its answer held back; a second caller for the same job raises `EmitInProgressError` and its operation never runs. Red before the change (the operation runs).
- O2: store tests on SQLite (`tests/test_jobstore_state.py`) and PostgreSQL (`tests/postgres/test_jobstore_for_update.py`): the release with the wrong `started_at` returns False and leaves the row `running`; with the right one it fails the row and frees the slot; after a new grant the old value no longer matches; a row that is not `running` is untouched. A service test on the fake: a cancelled caller whose row was granted again leaves that row `processing`. Red before the change.
- O3: `tests/test_plan_routes_conflict.py`: both routes answer 409 for `EmitInProgressError`. Red before the change (404).
- O4: the existing tests in `tests/test_plan_service_durable_state.py`, `tests/test_jobstore_state.py` and `tests/test_plan_routes_conflict.py` pass; one of them (`test_cancelled_grant_errors_still_raise_cancelled`) is updated to fail the new release call instead of `upsert`. The backend and web-server suites and the lint ratchet pass.
