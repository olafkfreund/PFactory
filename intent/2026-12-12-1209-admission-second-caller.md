---
status: approved
issue: 1209
author: olafkfreund
---

# Intent: one run per job, and a cancelled grant frees only its own slot

## Problem

The durable admission path (`PlanService._durable_admit`, `apps/backend/plan/service.py`) lets two callers work on one job row at the same time, and lets one of them free the slot the other is using.

The store's `try_start` answers a row that is already `running` with `granted: False`. `_durable_admit` ignores that flag and starts the work anyway. So this sequence is possible:

1. Caller A's `try_start` grants the slot. A is cancelled before it sees the answer.
2. Caller B calls `try_start` for the same session, is told `granted: False`, and starts the pipeline.
3. A's `_release_cancelled_grant` writes `failed` on the row.

The row is now `failed` while B's pipeline runs. The slot is free, so the admission cap is exceeded by one, and B's lease renewal stops because the row is no longer `running`. A deterministic test on the fake store reproduces it on `origin/dev` and on PR #1204's head `304c8fe0`.

Two separate weaknesses make this up:

- A caller told "already running" starts a second run of the same job. Even without a cancellation that means two pipelines on one session and one slot.
- An edit hides a running row. `update_plan` saves the session as `ingested`, and the save mirrors that status over the durable row, which then reads `queued`. The next `try_start` grants a fresh slot next to the run in progress. Both edit routes do exactly this: `process` with an edit, and `suggestions/apply`. So refusing on `granted: False` alone does not stop an edit-then-process from running twice (plan review r1 F1).
- The cancelled-grant release writes `failed` without checking that the row is still the grant it is releasing. If the row was reclaimed and granted again in between, it fails someone else's run.

`process_async` has three route callers (`plan_pipeline.py` `process` and `apply_suggestions`, `github.py` PR intake) and two internal ones (the issue-stage bootstrap and the stage poll). None guards against two calls for one session.

## Proposed outcome

- **O1.** A caller of `_durable_admit` whose `try_start` answers `granted: False` starts no work and gets an "already being processed; retry" error.
- **O2.** The release of a cancelled caller's grant fails the row only while that grant still owns it. A row that is no longer `running`, or that a later grant has taken over, is left untouched. This holds in the PostgreSQL store, the SQLite store and the test fake.
- **O3.** `POST /{session_id}/process` and `POST /{session_id}/suggestions/apply` answer 409 for that error, not 404.
- **O4.** Existing behaviour is otherwise unchanged: a cancelled caller that still owns its grant frees its slot, and the existing admission, cancellation and route tests pass.
- **O5.** An edit while the session's run is in progress is refused and not saved: `update_plan` raises the same error, both edit routes answer 409, the plan text is unchanged and no second run starts.

## Affected users and systems

- PFactory backend: `PlanService._durable_admit` and `_release_cancelled_grant`.
- PFactory web server: `JobStateStore` (`apps/web-server/server/jobstore/store.py`) and the two plan routes in `apps/web-server/server/routes/plan_pipeline.py`.
- Anyone who presses Process twice, or re-processes or edits a session that is still running: they now get a 409 instead of a second concurrent pipeline.
- Every replica that shares the admission cap through the job store.

## Constraints

- Owner decision on the issue: a caller told `granted: False` must not start a second run, and the release becomes conditional in the store.
- Manager decision at plan review r1: `update_plan` refuses while the durable row is `running`; an edit during a run is refused with 409 and not saved.
- No schema change and no migration: the release matches the `admission.started_at` value that `try_start` already writes.
- `try_start` keeps its contract (idempotent for a running row, `granted` says whether this call acquired the slot).
- The artifact-review path (`ingest_approved_async`) uses a fresh ticket id per call and is not affected.
- PR #1204 changed the same functions and is merged; this work is based on `dev`.
- No deploy, cluster or secret change is needed to prove any outcome.

## Open questions

None. The answer for the routes (409, not "return the running session") is argued in the spec.
