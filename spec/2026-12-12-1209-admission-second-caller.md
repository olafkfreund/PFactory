---
status: approved
issue: 1209
intent: intent/2026-12-12-1209-admission-second-caller.md
---

# Spec: one run per job, and a cancelled grant frees only its own slot

## Design

Four small changes, based on `dev` (PR #1204 is merged).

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

It returns True when a row matched, and False without touching anything when `started_at` is empty or None. `try_start` already writes `admission.started_at` (an ISO timestamp with microseconds) on every grant and returns it, so the value identifies one grant and no schema change is needed. In SQLAlchemy the JSON comparison is `JobState.admission["started_at"].as_string() == started_at`, which works on PostgreSQL and SQLite. The write is atomic, so a release racing a reclaim or a new grant either matches its own grant or matches nothing.

### 2. The service refuses a second run and releases conditionally

In `PlanService._durable_admit`, the answer of `try_start` is read. When it is a dict with `granted` exactly `False`, the caller raises `EmitInProgressError("session '<id>' is already being processed; retry")` and starts nothing: no lease renewal, no worker thread. `SlotDenied` (cap full) still waits and retries as today.

`_release_cancelled_grant` calls `store.release_grant(session_id, <the grant's admission.started_at>, error="caller cancelled before work started (#1188)")` in place of the unconditional `upsert`. The rest of the function, and #1204's detached release, stay as they are.

`EmitInProgressError` is reused on purpose. It is already the service's "someone else is on it, retry" error, the routes already map it to 409 elsewhere, and the two internal callers of `process_async` (`bootstrap_issue_stage` and `poll_issue_stage`, both run from `stage_poller.py`) already catch it and try again on the next tick.

### 3. An edit is refused while the run is in progress

Refusing on `granted: False` is not enough on its own. `update_plan` sets the session to `ingested` and saves it; `_save` calls `_mirror`, which writes that status over the durable row, and `ingested` maps to `queued`. A row that was `running` now reads `queued`, so the `try_start` that follows grants a second slot next to the run in progress. Both edit paths go through `update_plan`: the `process` route when it carries an edit, and `apply_suggestions` (the service method calls `update_plan`).

*Changed 2026-12-22 (owner decision on issue #1209, given in the manager session): an edit may reset the job row only if the row has not started running, checked and written in one database step.* The first version read the row, then saved; a grant landing between the two was mirrored over, and a second grant followed.

*Approved 2026-12-22 (owner, issue #1209): (1) the edit first does one conditional database write that refuses a running row and also creates a missing one, and only then changes and saves the content; (2) a run granted after that write leaves the edit saved and only its re-run gets 409.*

`JobStateStore` gets `mirror_unless_running(job_id, *, service_status, correlation_key, usage, artifacts, tenant_id) -> bool`: one `UPDATE ... WHERE job_id = :job_id AND lifecycle_state != 'running'`, and with no row an INSERT in the same transaction (if another writer inserted first, the UPDATE runs again). True when the row was written or created, False when it is `running` (nothing written). On PostgreSQL the UPDATE waits for a grant holding the row lock and re-checks the condition; on SQLite writers are serialised.

The order in `update_plan` is: validate the whole input, then that one write, then change and save the content.

- The write comes first so that a refusal leaves nothing to undo: no field of the cached session, the shared session row or the disk copy has changed. It answers `EmitInProgressError("session '<id>' is being processed; edit it when the run ends")`.
- The edit's save does not mirror the job row. A grant that lands after the write stays `running`, and the edit caller's own `try_start` is told `granted: False`.
- That edit was accepted and saved; only its re-run is refused. Both edit routes answer 409 with a message that says the edit was saved. In that rare case a run on another replica may use the old text.
- Validation comes first so that a rejected input does not reset the row.
- The save can still fail with `StaleSessionError` after the row was written. A cached copy that was not reloaded still carries the refused edit and is evicted. The job status is put back with the same conditional write: the reloaded session's status, or the status from before the edit when there was no reload. A session deleted elsewhere is left alone.
- A store that cannot be written logs a warning, the edit is saved and the job row is left alone (fail open, as before).

`update_plan` has two callers: the `process` route and `PlanService.apply_suggestions`, whose only caller is the `suggestions/apply` route. The MCP `plan_process` proxy calls the `process` route without an edit. There is no internal caller. Both routes get the 409 arm below, so the refusal reaches the client as 409.

### 4. What the callers answer

How each `process_async` caller answers today, and after this change:

| Caller | Today for a service error | For "already being processed" |
|---|---|---|
| `plan_pipeline.process` (line 651) | `StaleSessionError` 409, `ArtifactSessionError` 409, `PlanInputError` 400, other `PlanServiceError` 404 | **409** (added to the `StaleSessionError` arm), for the refused edit and for the refused run |
| `plan_pipeline.apply_suggestions` (line 698) | the same chain | **409** (the same change) |
| `github.py` PR intake (line 586) | `PlanServiceError` 400 | unchanged: it processes a session it created a moment before, so the row cannot be running |
| `bootstrap_issue_stage`, `poll_issue_stage` | the stage poller logs `EmitInProgressError` at debug and retries next tick | unchanged, retried next tick |

Without the route change the new error would fall into the generic `PlanServiceError` arm and say 404, "no such session", which is false.

Why 409 and not "return the running session": both routes exist to return the result of processing what the caller just submitted. `process` may carry an edit and promises that the review it returns describes that text; `apply_suggestions` returns the verdict after the accepted suggestions. Returning the session of the run that was already in progress would hand back a `processing` session, or a result for older text, as if it were the answer. 409 says the truth: nothing ran for this call, retry.

## Alternatives rejected

- **Return the running session with 200.** Rejected above: it reports someone else's run as this call's result.
- **Wait for the running job, then run.** The second caller would queue like a `SlotDenied` caller and run once the first ends. It keeps "edit then re-run" in one call, but a double click then runs the pipeline twice (LLM cost twice), and after a pod crash the caller would hang until the lease lapses (10 minutes by default) instead of getting an answer.
- **Only the conditional release, keep starting on `granted: False`.** Leaves two pipelines on one session and one slot; the owner decided against it on the issue.
- **Stop the mirror from downgrading a running row** instead of refusing the edit. It would keep the slot, but the edit would be saved while the pipeline is still working on the old text, and the result of that run would then be stored over the edited session or fail as stale. Refusing the edit is simpler to reason about.
- **Only the refusal, keep the unconditional release.** With the refusal the reported sequence is closed, but a release delayed past a reclaim and a new grant would still fail the new owner's row. The owner asked for both.
- **A new lease-token column.** A migration for something `admission.started_at` already provides.
- **A new exception class.** `EmitInProgressError` already has the meaning and the handlers.

## Risks

- **A retry right after a pod crash is refused until the lease lapses.** The dead pod's row stays `running` until its lease expires (`PFACTORY_PLAN_LEASE_TTL_SECONDS`, default 600 s). Today a retry in that window is told `granted: False` and runs anyway; after this change it gets 409 until the lease lapses and the next grant reclaims the row. That is the price of never running two pipelines on one row.
- **An edit during a run is refused with 409 and not saved.** The caller repeats the same request when the run has ended. Today the same request saves the edit and starts a second concurrent pipeline.
- **A grant can land between the conditional write and the content save.** It cannot start a second pipeline. On the same replica the edit is one synchronous call on the event loop, so the granted run starts after the edit is saved. A run on another replica may have read the old text; its save then fails as stale (#758) and the edit stands. The edit is saved and the edit caller is told 409, with a message saying so.
- **A session deleted on another replica in the middle of an edit leaves a `queued` row.** The write creates it, the save then fails as stale. The stale-ingest sweep ends it as an orphan once it is older than the setting `STALE_INGEST_TTL_HOURS` (default 168; 0 turns the sweep off).
- **Other saves during a run are out of scope.** `approve`, `reject`, `discard` and the stage machine also save, and so also mirror their status over a running row. They do not lead into a second `process` in the same request, and they are unchanged here. Tracked in #1223.
- **An unwritable store lets the edit through.** Same rule as the mirror: a database hiccup must not break the request. The job row is then not touched by the edit.
- **Two grants of one row with the same `started_at`.** They would need the same microsecond timestamp on the same job after a release in between; not a practical risk.
- **PR #1204 changes before it merges.** This branch is based on its head `304c8fe0`; a later change there means merging it in again.
- No host or deployment is touched.

## Verification

- O1: a service test on the fake store. The first caller's grant is committed and its answer held back; a second caller for the same job raises `EmitInProgressError` and its operation never runs. Red before the change (the operation runs).
- O2: store tests on SQLite (`tests/test_jobstore_state.py`) and PostgreSQL (`tests/postgres/test_jobstore_for_update.py`): the release with the wrong `started_at` returns False and leaves the row `running`; with the right one it fails the row and frees the slot; after a new grant the old value no longer matches; a row that is not `running` is untouched. A service test on the fake: a cancelled caller whose row was granted again leaves that row `processing`. Red before the change.
- O3: `tests/test_plan_routes_conflict.py`: both routes answer 409 for `EmitInProgressError`. Red before the change (404).
- O5: a service test starts a real run on the fake store, held inside the review runner, and calls `update_plan`: it raises, the row stays `processing`, a second `process_async` is refused, and the title is unchanged after the run. A route test with no stubbed error runs a first `process` request, held inside the pipeline, and sends a second request through each edit route: 409, one pipeline run, plan text unchanged. Red before the change. Added 2026-12-22, with the real `JobStateStore`: a grant forced right before the edit's write makes the edit raise and save nothing, and no second grant follows; a grant forced between that write and the content save stays `running`; a store whose conditional write raises lets the edit through. Store tests for `mirror_unless_running` on SQLite and PostgreSQL.
- O4: the existing tests in `tests/test_plan_service_durable_state.py`, `tests/test_jobstore_state.py` and `tests/test_plan_routes_conflict.py` pass, as do `tests/test_admission_cancel_races.py`, `tests/test_ingest_approved.py` and `tests/test_plan_suggestions_apply.py`; one of them (`test_cancelled_grant_errors_still_raise_cancelled`) is updated to fail the new release call instead of `upsert`. The backend and web-server suites and the lint ratchet pass.
