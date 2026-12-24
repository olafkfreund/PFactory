---
status: draft
issue: 1237
intent: intent/2026-12-23-1237-plan-row-followups.md
---

# Spec: small follow-ups to holding the plan row during session actions

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23.

1. `apps/web-server/server/jobstore/store.py`, `_try_start_async`: a
   `capped=False` grant writes `admission["hold"]`, the same stamp as
   `started_at`. A normal grant removes `hold`. So a run counts whatever the
   clock says. The cap count skips a row only when `hold` and `started_at` both
   exist and are equal. A missing or unreadable value counts. The comparison
   stays for rolling upgrades: an old replica keeps an earlier `hold` but writes
   a new `started_at`. `capped=False` is used only by
   `PlanService._holding_row`, so only holds are skipped. `running_count()`
   still counts holds; its docstring says so.
2. `apps/backend/plan/service.py`: `_refuse_before_bootstrap` (waive, re-gate
   and access approval) has two answers.
   - "session '<id>' awaits its first stage setup of <repo>#<issue>; retry
     after it". Only when the poller will run the setup.
   - Otherwise: "session '<id>': the plan's first stage setup[ of
     <repo>#<issue>] has not finished. The server log says why, and submitting
     the issue again may continue it or make a new plan".
   The poller will run the setup when all of these hold: the repository and
   issue number are known; `ISSUE_STAGES_ENABLED` and `STAGE_POLLER_ENABLED`
   are on; `status` is not `failed`; and `_dropped(session, True)` is false (the
   setup is owed, and the plan is not rejected or discarded). A new module
   helper, `_poller_sets_up`, holds the last four checks. If `server.config`
   cannot be imported there is no poller. The exception type and HTTP 409 are
   unchanged.
3. `apps/web-server/server/routes/plan_pipeline.py`: `waive` and
   `approve_access` close the request's database session and then call the
   service with `asyncio.to_thread`, as `emit` does. The thread gets a copy of
   the context, so grant variables work as before. The re-gate, approve, reject
   and discard routes stay on the event loop: the issue names only two routes.

## Alternatives rejected

- Document the count only: leaves runs waiting behind a slow emit.
- A new `lifecycle_state` for holds: every reader of `running` (grant refusal,
  lease reclaim, mirror guards) would need the second value.
- A new column: needs a migration for one flag.
- Store the setup error on the session and show it: new field, and error text
  can carry details that should stay in the log.
- Say "it failed" or "it is running": the session does not record either.

## Risks

- Holds are no longer bounded by the cap for the queue: emits can run beside
  four runs. A hold was already granted without the cap (`capped=False`).
- Rolling upgrade: an old replica still counts holds, as today. Rollback is
  safe: old code ignores the key.
- While a waive or access approval thread holds a plan's row, a second waive,
  access approval, approve, reject, discard or re-gate on that plan in the same
  process now gets 409 (with the job store), as across replicas already. Without
  a job store (no `DATABASE_URL`, single process) they can overlap on the shared
  session object, as they already can with emit.
- `_guard_session` still reads the session on the event loop, as for `emit`.
- The neutral sentence says "may". A plan rejected and then failed on reprocess
  is found again by intake, but its setup does not go on. Neither "continue" nor
  "new plan" happens until its text changes.
- The poller check reads this process's settings. Replicas are assumed to share
  them.
- The PostgreSQL form of the filter was compiled, not run here.

## Verification

- O1: the seven store tests in `tests/test_plan_row_followups.py` (SQLite);
  CI's PostgreSQL jobstore tests cover the statement's grant path.
- O2: the nine `refusal` tests there.
- O3: `test_route_calls_the_service_off_the_event_loop`, both routes.
