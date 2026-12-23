---
status: draft
issue: 1237
spec: spec/2026-12-23-1237-plan-row-followups.md
tiers:
  1: "heavy — concurrency: changes what the admission cap counts"
  2: "light — message text in one function, with a test"
  3: "heavy — concurrency: two routes move off the event loop"
  4: "light — changelog entry"
reviewers:
  - agy (plan)   # independent check of the concurrency points
  - agy (diff)   # independent check of the diff
files:
  - intent/2026-12-23-1237-plan-row-followups.md
  - spec/2026-12-23-1237-plan-row-followups.md
  - plan/2026-12-23-1237-plan-row-followups.md
  - apps/web-server/server/jobstore/store.py
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_plan_row_followups.py
  - CHANGELOG.md
dependencies: []
---

# Plan: small follow-ups to holding the plan row during session actions

Decided by the manager on the owner's pre-approval of 2026-12-23:

- Holds are left out of the running-plan cap (not just documented).
- The refusal names the setup; no error text is stored.
- Only the waive and access approval routes move to a thread.

A tried patch and test file exist outside the repo (manager's scratchpad,
`wave4/pf1237.patch`). The steps below are complete without them. Line numbers
are at `7207649c`. #1246 and #1224 edit `service.py` and `plan_pipeline.py`:
rebase, do not reformat.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A held row does not take a running-plan slot; other running rows do | the three store tests | pre-merge |
| O2 The refusal names the setup and how to retry it | `test_refusal_names_the_stage_setup` | pre-merge |
| O3 Waive and access approval run off the event loop | `test_route_calls_the_service_off_the_event_loop` | pre-merge |

## Steps

1. `apps/web-server/server/jobstore/store.py`, `_try_start_async` (about 843-860):
   - stamp once: `stamp = _now().isoformat()`, use it for `started_at`, and on
     a `capped=False` grant also write `"hold": stamp` into `me.admission`.
   - count with `hold = JobState.admission["hold"].as_string()` and a second
     condition `or_(hold.is_(None), hold !=
     JobState.admission["started_at"].as_string())` (comment: a person's hold
     on a row is not a running plan, #1237). A missing key or NULL `admission`
     still counts, and so does an old replica's later grant on a once-held row.
   - `try_start` docstring (792): say that such a hold is not counted against
     the cap while it lasts either (#1237).
   - `running_count` docstring (492): "Rows in ``running``, including action
     holds, which the cap does not count."
   Test first: new `tests/test_plan_row_followups.py` with a SQLite
   `JobStateStore(max_concurrent=1)` on `tmp_path`: a `capped=False` grant
   leaves the slot free for another row; a later capped grant on that row
   takes it; a running row with NULL `admission`, no `hold`, or a `hold` older
   than `started_at` (set with `sqlite3`) takes it.
   Deps: none
   Traps: never use `DATABASE_URL` in the test; do not change what
   `running_count()` returns.
2. `apps/backend/plan/service.py`, `_refuse_before_bootstrap` (1775-1780,
   used by waive, re-gate and access approval): return unless
   `issue_stage_requested and not stage_state`. Let
   `setup = f"first stage setup of {session.repo}#{session.origin_issue_number}"`.
   If `session.bootstrap_owed`: `EmitInProgressError` "session '<id>' awaits its
   <setup>; retry after it". Else: `EmitInProgressError` "session '<id>': the
   <setup> is not queued for an automatic retry. It may still be running, or it
   failed (see the server log), or the plan was rejected or discarded. If it
   ended without success, submit the issue again and retry when that setup
   ends". A resubmitted setup runs with `bootstrap_owed` false, so never say it
   failed. Test through `waive` on `PlanService(persist=False)` with
   `DATABASE_URL` removed.
   Deps: none
   Traps: no job store and no plan store in this test; change nothing else in
   the file.
3. `apps/web-server/server/routes/plan_pipeline.py`, `approve_access` (813) and
   `waive` (840): `await asyncio.to_thread(SERVICE.<method>, ...)`; in `waive`
   keep the result in `session` and return `_session_dict(session)`. Error
   mapping unchanged. Do not move `re_gate`, `approve`, `reject` or `discard`.
   Test: patch the service method to assert
   `asyncio.get_running_loop()` raises, patch `_guard_session` and
   `_session_dict`, call both route functions.
   Deps: none
   Traps: patch the service method so no real store is touched.
4. `CHANGELOG.md`, top of Unreleased, Bug Fixes: "An action that holds a plan
   (waive, approve, emit and the like) no longer takes one of the
   `PFACTORY_MAX_CONCURRENT_PLANS` slots; a waive, re-gate or access approval
   refused before the first stage setup names that setup and says when to
   submit the issue again; the waive and access approval routes run off the
   event loop (#1237)." No guide, OpenAPI or setting describes this behaviour,
   so nothing else changes.
   Deps: 1, 2, 3
   Traps: none

## Tests

- `pytest tests/test_plan_row_followups.py` → 10 pass.
- Related, with `-n 4`: every `tests/test_*.py` that mentions waive,
  approve_access, try_start, JobStateStore or bootstrap_issue_stage, plus
  `tests/test_issue_stage_machine.py` → all pass.
- `ruff check` adds no finding to the three source files (they have 40 now).

## Rollback

Revert the commit. No data to undo; the `hold` key is ignored by old code.

## Deviations

None yet.

## Evidence

## Review triage
