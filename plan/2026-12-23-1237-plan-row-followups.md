---
status: approved
issue: 1237
spec: spec/2026-12-23-1237-plan-row-followups.md
tiers:
  1: "heavy — concurrency: changes what the admission cap counts"
  2: "standard — the message now depends on whether the poller runs"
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
  - tests/test_access_approve_route.py
  - tests/test_plan_routes_conflict.py
  - CHANGELOG.md
dependencies: []
---

# Plan: small follow-ups to holding the plan row during session actions

## Why

- A person's action holds the plan's job row as `running`. The cap on running
  plans counts it, so a slow emit makes new runs wait.
- The refusal before the first stage setup says "retry after it". Since #1234
  nothing always retries, so the advice can be false.
- The waive and access approval routes block the event loop.

Decided by the manager on the owner's pre-approval of 2026-12-23:

- Holds are left out of the running-plan cap (not just documented).
- A normal grant removes the hold key. An unreadable or missing key counts as a
  run. One too many is better than one too few.
- The refusal says "retry after it" only when the poller will run the setup.
  Otherwise it is one neutral sentence that claims no failure and no run.
- The message never prints `None`. No error text is stored.
- Only the waive and access approval routes move to a thread.

A tried patch and the new test file exist outside the repo (manager's
scratchpad, `wave4/pf1237.patch` and `wave4/pf1237-tests/`). The steps below are
complete without them. Line numbers are at `7207649c`. #1246 merges first. It
edits `service.py` near the setup code, not `_refuse_before_bootstrap`. #1246
and #1224 may touch these files: rebase, do not reformat.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A held row does not take a running-plan slot; every other running row does | the seven store tests | pre-merge |
| O2 The refusal is true in every state | the nine `refusal` tests | pre-merge |
| O3 Waive and access approval run off the event loop, with no pooled connection held | `test_route_calls_the_service_off_the_event_loop` | pre-merge |

## Steps

Write the tests of a step first, in the new file
`tests/test_plan_row_followups.py`. Run its `red:` command and see it fail. Then
change the code.

1. `apps/web-server/server/jobstore/store.py`, `_try_start_async` (about
   843-860):
   - `stamp = _now().isoformat()`; use it for `started_at`.
   - build `me.admission` from the old dict without the `hold` key. On a
     `capped=False` grant also write `"hold": stamp`.
   - count rows that are `running` and
     `or_(hold.is_(None), started.is_(None), hold != started)`, where
     `hold = JobState.admission["hold"].as_string()` and `started` is the same
     for `started_at`. Comment why (#1237).
   - `try_start` docstring (792): such a hold is not counted against the cap
     while it lasts either (#1237).
   - `running_count` docstring (492): "Rows in ``running``, including action
     holds, which the cap does not count."
   Tests: a SQLite `JobStateStore(max_concurrent=1)` on `tmp_path`.
   - a held row leaves the slot free;
   - a later normal grant on that row takes it;
   - a running row takes it when `admission` (set with `sqlite3`) is NULL, has
     no `hold`, has no `started_at`, or has a `hold` older than `started_at`;
   - with `store._now` frozen, a normal grant after a hold has no `hold` key and
     takes the slot.
   red: `pytest tests/test_plan_row_followups.py -k "slot or tick"` (on old
   code `test_a_held_row_takes_no_slot` fails; the other six guard the change)
   Deps: none
   Traps: never use `DATABASE_URL` in the test; do not change what
   `running_count()` returns.
2. `apps/backend/plan/service.py`:
   - after `_dropped` add `_poller_sets_up(session) -> bool`. Import
     `get_settings` from `server.config` inside it; on `ImportError` return
     False. Return true only if `ISSUE_STAGES_ENABLED`, `STAGE_POLLER_ENABLED`,
     `session.status != "failed"` and `not _dropped(session, True)`.
   - `_refuse_before_bootstrap` (1775-1780): return unless
     `issue_stage_requested and not stage_state`.
     `ref = " of <repo>#<number>"`, or `""` when the repository or the number is
     missing. If `ref and _poller_sets_up(session)`: raise
     `EmitInProgressError` "session '<id>' awaits its first stage setup<ref>;
     retry after it". Else raise `EmitInProgressError` "session '<id>': the
     plan's first stage setup<ref> has not finished".
   Tests: call `waive` on `PlanService(persist=False)` with `DATABASE_URL`
   removed. Retry case: both settings on, setup owed. Neutral cases, one change
   each: not owed, status `failed`, `rejected_text` set, either setting off,
   `server.config` not importable, repository missing, number missing.
   red: `pytest tests/test_plan_row_followups.py -k refusal` (all nine fail on
   old code)
   Deps: none
   Traps: no job store and no plan store in this test; change nothing else in
   the file (#1246 edits it).
3. `apps/web-server/server/routes/plan_pipeline.py`, `approve_access` (813) and
   `waive` (840): after `_guard_session`, `await db.close()`. Then
   `await asyncio.to_thread(SERVICE.<method>, ...)`. In `waive` keep the result
   in `session` and return `_session_dict(session)`. Error mapping unchanged. Do
   not move `re_gate`, `approve`, `reject` or `discard`.
   Two existing tests pass `db=None` to these routes. Give them a fake session:
   `AsyncMock()` in `tests/test_access_approve_route.py`, `_Session()` for
   `waive` and `approve_access` in `tests/test_plan_routes_conflict.py`.
   Test: patch `_guard_session`, `_session_dict` and the service method. The
   method asserts that `db.close` ran and that `asyncio.get_running_loop()`
   raises.
   red: `pytest tests/test_plan_row_followups.py -k route_calls` (both fail on
   old code)
   Deps: none
   Traps: patch the service method so no real store is touched.
4. `CHANGELOG.md`, top of Unreleased, Bug Fixes: "An action that holds a plan
   (waive, approve, emit and the like) no longer takes one of the
   `PFACTORY_MAX_CONCURRENT_PLANS` slots; a waive, re-gate or access approval
   refused before the first stage setup names that setup and says to retry only
   when the stage poller will run it; the waive and access approval routes run
   off the event loop (#1237)." No guide, OpenAPI or setting describes this
   behaviour, so nothing else changes.
   Deps: 1, 2, 3
   Traps: none

## Tests

- `pytest tests/test_plan_row_followups.py` → 18 pass. On old code 12 fail and
  6 pass.
- Related, with `-n 4`: every `tests/test_*.py` that mentions waive,
  approve_access, try_start, JobStateStore or bootstrap_issue_stage, plus
  `tests/test_issue_stage_machine.py` → all pass (563 in the trial).
- `ruff check` adds no finding to the three source files (they have 40 now).

## Rollback

Revert the commit. No data to undo; the `hold` key is ignored by old code.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_plan_row_followups.py` on the old code → 12 failed, 6 passed
- 1: `pytest tests/test_plan_row_followups.py` → 18 passed
- 1: 34 test files that touch the job store, stages or plan routes → 678 passed in 1163.71s (0:19:23)
- 1: `scripts/ratchet_lint.py` → PASSED
- 2: `pytest tests/test_plan_row_followups.py -k refusal` → passed
- 3: `pytest tests/test_access_approve_route.py tests/test_plan_routes_conflict.py` → passed
- 4: CHANGELOG.md
- O1: `pytest tests/test_plan_row_followups.py -k "hold or slot"` → passed
- O2: `pytest tests/test_plan_row_followups.py -k refusal` → passed
- O3: `pytest -k test_route_calls_the_service_off_the_event_loop` → passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] the refusal text is not true in every state => fixed (f7940457c3)
- agy-plan r1 F2 two cases undercount a running plan => fixed (917e30ae57)
- agy-plan r1 F3 a database session is kept across the thread => fixed (917e30ae57)
- agy-plan r2: 2 findings
- agy-plan r2 F1 [blocker] the second half of the text is still false in four states => fixed (f7940457c3)
- agy-plan r2 F2 an old replica granting in the same microsecond leaves a run uncounted => rejected: only during a rolling upgrade, in one microsecond, and it costs one extra slot
- agy-diff r1: 2 findings
- agy-diff r1 F1 a risk note in the spec still describes the earlier neutral sentence => rejected: true, but only wording; the plan and the code agree on "has not finished"
- agy-diff r1 F2 one test calls the helper and not waive => rejected: the review confirms that branch is covered through waive in another test
