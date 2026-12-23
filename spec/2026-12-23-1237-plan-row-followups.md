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
   `started_at`. The cap count skips rows where the two are equal. A row with no
   `hold`, or no `admission`, still counts. `capped=False` is used only by
   `PlanService._holding_row`, so only holds are skipped. A later grant stamps a
   new `started_at`, so a run on the same row counts again. `running_count()`
   still counts holds; its docstring says so.
2. `apps/backend/plan/service.py`, `_refuse_before_bootstrap` (waive, re-gate
   and access approval): both refusals name "first stage setup of
   <repo>#<issue>". With `bootstrap_owed` the advice stays "retry after it".
   Without it, the message says the setup is not queued for an automatic retry,
   may still be running, or failed, or the plan was rejected or discarded. If it
   ended without success, submit the issue again (intake respawns the setup
   while there is no `stage_state`). A resubmitted setup does not set
   `bootstrap_owed`, so the message must not say it failed. The exception type
   and HTTP 409 are unchanged.
3. `apps/web-server/server/routes/plan_pipeline.py`: `waive` and
   `approve_access` call the service with `asyncio.to_thread`, as the emit
   routes already do. It copies the context, so grant variables work as before.
   The re-gate, approve, reject and discard routes stay on the event loop: the
   issue names only two routes. They are a possible follow-up.

## Alternatives rejected

- Document the count only: leaves runs waiting behind a slow emit.
- A new `lifecycle_state` for holds: every reader of `running` (grant refusal,
  lease reclaim, mirror guards) would need the second value.
- A new column: needs a migration for one flag.
- Store the setup error on the session and show it: new field, and error text
  can carry details that should stay in the log.

## Risks

- Holds are no longer bounded by the cap for the queue: emits can run beside
  four runs. A hold was already granted without the cap (`capped=False`).
- Rolling upgrade: an old replica still counts holds, as today. Its grant keeps
  an earlier `hold` stamp but writes a new `started_at`, so new replicas count
  that run. Rollback is safe: old code ignores the key.
- While a waive or access approval thread holds a plan's row, a second waive,
  access approval, approve, reject, discard or re-gate on that plan in the same
  process now gets 409 (with the job store), as across replicas already. Before,
  the event loop ran them in turn. Without a job store (no `DATABASE_URL`,
  single process) they can overlap, as they already can with emit.
- The PostgreSQL form of the filter was compiled, not run here.

## Verification

- O1: `tests/test_plan_row_followups.py`, the three store tests (SQLite); CI's
  PostgreSQL jobstore tests cover the statement's grant path.
- O2: `test_refusal_names_the_stage_setup`, all cases.
- O3: `test_route_calls_the_service_off_the_event_loop`, both routes.
