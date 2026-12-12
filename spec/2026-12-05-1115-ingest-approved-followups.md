---
status: approved
issue: 1115
intent: intent/2026-12-05-1115-ingest-approved-followups.md
---

# Spec: ingest-approved follow-ups (claim lease, 409, job row, tests)

## Design

Facts checked in the code (base `origin/dev` 6fdf1d6d):

- `PlanSessionStore.acquire_emit_lease` (`apps/web-server/server/jobstore/plan_session_store.py:179-201`)
  updates the row only when the lease is NULL or expired. A second call by the same owner returns
  False, so it cannot be used to refresh a lease.
- The admission cap counts rows with `lifecycle_state == "running"` only
  (`apps/web-server/server/jobstore/store.py:628`). `ingested` maps to `queued`, `emitted` to `done`,
  `failed`/`rejected`/`discarded` to `failed`, and `processed`/`approved`/`needs_human` to the
  non-terminal `review` (`apps/web-server/server/jobstore/lifecycle.py:36-64`).
- `JobStateStore` has no delete method. The reviewed session already has its own job row, written by
  `_save` → `_mirror` (`apps/backend/plan/service.py:918`).

### 1. Review-sized claim lease, renewed

- New module constant in `apps/backend/plan/service.py`: `_ARTIFACT_CLAIM_TTL = 60` (seconds).
  `ingest_approved` takes the claim with this TTL in place of `_emit_lease_ttl()`.
- New store method `renew_emit_lease(session_id, owner, ttl_seconds) -> bool`: one UPDATE that sets
  `emit_lease_until = now + ttl` where `session_id` and `emit_lease_owner` match and the lease is still
  live (`emit_lease_until >= now`). It returns False when the row is gone, another owner holds it, or
  the lease has expired. An expired claim is never revived: a renewal that is still in flight when
  the request cleans up cannot make a dead claim live again and block resubmits for another TTL. It is added to the store Protocol in `service.py`, to
  `PlanSessionStore` and to `tests/fake_session_store.py`.
- While the claim is held, a daemon thread calls `renew_emit_lease` every `_ARTIFACT_CLAIM_TTL / 3`
  seconds. It stops when the request ends (a `threading.Event` set in `finally`, before the claim row
  is deleted). A failed renewal call is logged and retried on the next tick. A False result while not
  stopped is logged as a lost claim and ends the thread; the review is not aborted.
- A thread, not the async `_renew_lease` pattern: `ingest_approved` is synchronous and is also called
  without an event loop.

Result: a killed pod stops renewing and the claim expires in at most 60 s. A healthy review renews
every 20 s and loses the claim only after three renewals in a row fail.

### 2. One 409 message, `Retry-After`, fewer lists

- One module constant `_ARTIFACT_BUSY = "artifact intake in progress; retry"` is raised by both
  `_artifact_claim_lock` and the cross-replica wait loop.
- The wait loop (40 passes × 25 ms, unchanged) no longer calls `find()` on every pass. Each pass tries
  to insert the claim row and take the lease. After the last failed pass it calls `find()` once: an
  existing reviewed session is returned as a dedupe, otherwise `EmitInProgressError` is raised. A
  waiting request therefore lists sessions twice (once before the loop, once after).
  This stays correct when the holder finishes during the wait: the holder deletes the claim row, the
  waiter's next pass claims it, and the `find()` at the top of the `try:` block returns the session.
- `find()` raises `EmitInProgressError` (not the bare `PlanServiceError`) when the session list is
  incomplete. It is a transient "cannot confirm" condition, the same as in the emit lock, and must
  stay retryable once item 5 narrows the router.
- The router sends `Retry-After: 5` with the 409 for `EmitInProgressError`.

### 3. Honest job row

- The `artifact-review:<uuid>` row is an admission ticket, not a plan. It is deleted when the
  worker thread that runs the review ends: on success, on dedupe and on any exception.
- The delete runs inside the worker thread (a `finally` around `ingest_approved` in the `operation`
  passed to `_durable_admit`), not in the awaiting coroutine. A cancelled caller (client disconnect)
  therefore does not delete the ticket while the review is still running; the worker deletes it when
  it ends.
- If the request ends before the worker starts (the caller is cancelled or the grant fails while
  waiting for a slot), `ingest_approved_async` deletes the ticket itself, so a granted slot is not
  held by a review that will never run.
- New `JobStateStore.delete(job_id) -> bool` (`apps/web-server/server/jobstore/store.py`).
- For an `operation`, `_durable_admit` writes neither `emitted` on success nor `failed` on an
  exception. A `failed` upsert after the worker's delete would create the row again. The session's
  own job row already records a failed review. The `process` branch is unchanged.
- A failed delete is logged and ignored. The row then leaves `running` through the lease reclaim.
- Not changed here: when the caller is cancelled, `_durable_admit` stops the heartbeat although the
  worker runs on, so after the job lease TTL the slot can be reclaimed while the review still runs.
  `process_async` has the same behaviour today. It is a separate defect of the shared admission path.

### 4. Tests (`tests/test_ingest_approved.py`)

- Readback mismatch → `unknown`: live `emit_contract` on an approved artifact session with a fake
  transport whose create succeeds and whose read-back returns a different title. Assert
  `contract_result["outcome"] == "unknown"` and the same in `contract_emit_record`.
- Hard readiness failure blocks emit: approve a ready session as a user, then make
  `unwaived_hard_failures` return a failure and assert live `emit_contract` raises `PlanServiceError`
  matching `unwaived hard readiness failures` with no transport call.
- Crash mid-review: snapshot the fake store's rows and leases inside the review, raise, then put the
  snapshot back. That is the state a killed process leaves: the session row as saved before the
  review (`ingested`), claim leased, no cleanup. Assert a resubmit gets `EmitInProgressError`; expire the lease; assert the next resubmit
  creates a reviewed session. Replaces the `KeyboardInterrupt` test.
- Durable admission on the real `JobStateStore` (SQLite file, schema as in
  `tests/test_jobstore_state.py:45-73`): after `ingest_approved_async`, the ticket row is gone,
  `running_count() == 0`, and the same holds for a dedupe call and for a failed review. A cancelled
  caller leaves the ticket `running` until the worker ends, then it is gone; a caller cancelled during
  the grant leaves no ticket and the slot is free at once. Replaces the
  fake-JobStore test.
- Renewal in the service: with a small `_ARTIFACT_CLAIM_TTL` and a slow review, the fake store records
  at least one `renew_emit_lease` call for the claim, with the claim owner and the TTL, and none after
  the request ends.
- Renewal in the store (real `PlanSessionStore` on SQLite): a renewed lease still blocks another owner
  after the original deadline has passed, another owner can take it once the renewed deadline has
  passed, and a renewal of an expired lease returns False.

### 5. Router mapping (`apps/web-server/server/mcp_stdio/router.py:760-763`)

| Exception | Status | `Retry-After` |
| --- | --- | --- |
| `ArtifactIngestError` (unchanged) | 422 | no |
| `EmitInProgressError` | 409 | `5` |
| `PlanInputError` (includes `ArtifactProjectError`) | 422 | no |
| other `PlanServiceError` (includes `ArtifactSessionError`) | 409 | no |

### 6. Step parser (`apps/backend/plan/ingest/artifacts.py:63-68`)

One helper marks the lines that are a fence or inside one. A fence opens with three or more backticks
or tildes and closes only on a line of the same character, at least as long, with nothing after it
(the CommonMark rule), so a `~~~` line inside a four-backtick block does not close it. Both
`_section` (heading search) and the step loop use the helper. A marked line is appended to the
current step and never starts a new one. Fenced text before the first step is dropped, as unfenced
text is today.

## Alternatives rejected

- **Make `acquire_emit_lease` refresh for the same owner.** One line less, but it changes the lease
  semantics of live emits and issue intake, which this issue must not touch.
- **Renew from the event loop like `_renew_lease`.** `ingest_approved` runs in a worker thread and has
  sync callers; a thread works for both.
- **Longer wait instead of `Retry-After`.** Holds a request thread and an admission slot for the
  length of a review.
- **End the ticket row as `failed`/`discarded`/`processed`.** `failed` and `discarded` show failures
  that did not happen; `processed` is non-terminal and the row would stay forever.
- **Use the session id as the job id.** The session id is not known before admission.
- **Env variable for the claim TTL.** Nobody asked for it; the constant is one line to change.
- **400 for `PlanInputError`** as in `routes/plan_pipeline.py`. This route already answers 422 for
  every other input error (blob SHA, `ArtifactIngestError`).

## Risks

- If the database is unreachable for more than 60 s during a review, the claim expires and a second
  replica can review the same triple, giving two sessions. Before this change the window was a
  review longer than 30 minutes.
- Callers that matched the old cross-replica message `artifact intake is already running` see the
  unified message. The only in-repo match is the test at `tests/test_ingest_approved.py:214`, which
  already expects `in progress; retry`.
- Deleting ticket rows removes them from any report that counted `artifact-review:*` rows. No code
  reads them by prefix.
- `service.py` is a hot file in this wave: expect rebase conflicts around `ingest_approved`.

## Verification

- `pytest tests/test_ingest_approved.py tests/test_mcp_stdio_proxy.py tests/test_ingest_artifacts.py tests/test_jobstore_state.py`
  passes from the worktree with the main clone's `apps/backend/.venv`.
- A router test shows 409 + `Retry-After: 5` for `EmitInProgressError`, 422 for `PlanInputError`, and
  409 without `Retry-After` for another `PlanServiceError`.
- A parser test shows a fenced `1. …` line stays in its step, also inside a four-backtick block that
  contains a `~~~` line.
- Pre-commit hooks pass.
