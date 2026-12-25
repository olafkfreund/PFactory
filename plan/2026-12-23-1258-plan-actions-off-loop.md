---
status: approved
issue: 1258
spec: spec/2026-12-23-1258-plan-actions-off-loop.md
tiers:
  1: "heavy — concurrency: a new lock around every person's action on a plan"
  2: "heavy — concurrency: four actions move off the event loop"
  3: "heavy — concurrency: writes with side effects move off the loop"
  4: "light — a comment and a changelog entry"
reviewers:
  - agy (plan)   # independent check of the concurrency points
  - agy (diff)   # independent check of the diff
files:
  - intent/2026-12-23-1258-plan-actions-off-loop.md
  - spec/2026-12-23-1258-plan-actions-off-loop.md
  - plan/2026-12-23-1258-plan-actions-off-loop.md
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/routes/contract_events.py
  - apps/web-server/server/main.py
  - tests/test_plan_actions_off_loop.py
  - tests/test_plan_routes_conflict.py
  - tests/test_mcp_stdio_proxy.py
  - CHANGELOG.md
dependencies: []
---

# Plan: plan actions no longer stop the event loop (#1258)

`re_gate`, `approve`, `reject` and `discard` call the synchronous service from `async` handlers,
so a slow store stops the replica. Running on the loop also ran them one after the other. So
they move to threads, and the service takes a per-session lock that keeps that order.

Decided by the manager on the owner's pre-approval of 2026-12-23:

- Routes use the `approve_access` form. No route helper.
- A decorator `_one_action_at_a_time` in the service holds a per-session `threading.RLock` around
  `update_plan`, `apply_suggestions`, `re_gate`, `approve`, `waive`, `reject`, `discard`,
  `delete_session` and `approve_access`. Between replicas the row hold and version check stay.
- `record_downstream` takes the same lock around its reload and save, and its route threads it.
- A `/process` or MCP dry run that overlaps an action may now be refused with "retry". Accepted
  (spec, race table).
- `_guard_session` reads off the loop too. Without that the four actions still stall.
- Other one-line store calls in the file move too, without closing the request's session.
- Error answers do not change.

The tried diff is the reference for every step. It applies to `origin/dev` with `git apply`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 The replica answers while the store is slow during the four actions | `test_a_slow_store_does_not_stop_the_loop`, `test_the_guard_read_does_not_stop_the_loop`, `test_the_read_before_a_run_is_off_the_loop`; the first also checks that the database session was closed before each action | pre-merge |
| O2 Two actions on one plan give the same result and answers; approve still audits | `test_actions_on_one_plan_run_one_at_a_time`, `test_two_applied_suggestions_both_survive`, `test_the_other_locked_actions_take_turns`, `test_a_callback_does_not_bring_back_a_deleted_plan`, `test_approve_audits_through_the_session_it_closed` | pre-merge |
| O3 The other one-line store calls run off the loop | `test_no_route_calls_the_service_on_the_loop` | pre-merge |

## Steps

1. `apps/backend/plan/service.py`: add `_one_action_at_a_time` above `class PlanService`
   (import `wraps`, `Concatenate`, `ParamSpec`, `TypeVar`). Add
   `self._action_locks: WeakValueDictionary[str, threading.RLock]` (an unused lock goes) beside `_emit_locks`. The lock is taken from
   that dict under `_store_lock`. Decorate the nine methods above. The
   lock lookup is `_action_lock(session_id)`, which `record_downstream` also uses from its reload
   to its save, returning False if the plan is gone. In
   `apps/web-server/server/routes/contract_events.py`, call `record_downstream` with
   `await asyncio.to_thread(...)`. `process_async` reads the session with `to_thread` too. Add
   `tests/test_plan_actions_off_loop.py`. → verify: its `test_actions_on_one_plan…`,
   `test_two_applied…`, `test_the_other_locked…`, `test_a_callback…` and
   `test_across_replicas…` tests pass; all but the last fail before.
   Deps: none
   Traps: the lock is re-entrant: `apply_suggestions` calls `update_plan`. Do not put it on
   `emit` or `process`. It is safe inside a row hold because a row hold never waits.
   Skills: none
2. `apps/web-server/server/routes/plan_pipeline.py`: `_guard_session` reads with
   `await asyncio.to_thread(...)`. `re_gate`, `approve`, `reject`, `discard`: `await db.close()`
   then `await asyncio.to_thread(...)`; in `approve`, close after `db.get(User, ...)`. Exception
   handlers stay. In `tests/test_plan_routes_conflict.py` and `tests/test_mcp_stdio_proxy.py`,
   give the fake sessions a `close` (those calls passed `None` or a fake without it).
   → verify: the new test file and the two edited ones pass.
   Deps: 1
   Traps: `approve` keeps using `db` after the close for the audit entry and the commit.
   Skills: none
3. Same route file, one `to_thread` each: `get_session`, `audit_pack`, the second `get` in `emit`
   and `emit_contract`, `org_stamps` and `list_sessions`, the three `ingest_text` calls,
   `ingest_bytes`, `find_existing`, `update_plan` in `process`, `apply_suggestions` and the `get`
   after it, `delete_session`. No `db.close()` here.
   → verify: `pytest tests/test_plan_*.py tests/test_tenant_scoping.py -n 4`.
   Deps: 1
   Traps: private work touches this file. Keep to these lines.
   Skills: none
4. `apps/web-server/server/main.py` near line 81: say that `app = create_app()` runs at import.
   `CHANGELOG.md`, `## Unreleased`, `### Bug Fixes`: one entry for #1258. No OpenAPI or guide
   change: requests and answers are the same.
   → verify: `git diff` shows only the comment and the entry.
   Deps: 2, 3
   Traps: none
   Skills: none

## Tests

Run from the repository root with a temporary `HOME`.

- `pytest tests/test_plan_actions_off_loop.py -n 4` → 26 pass. With the old `apps/` code 23 fail
  and 3 pass (the two cross-replica cases and the audit case).
- `pytest tests apps/web-server/tests -n 4 -m "not slow"` → only failures that the base also has.
  On the tried copy those were `test_multi_arch_buildable` (no registry access),
  `test_worktree_falls_back_to_the_main_checkout_venv` and `test_never_returns_slash_tmp`.
- `ruff check` and `mypy` report nothing new in the changed files.

## Rollback

Revert the commit. No data or schema changes.

## Deviations

- The test file has 28 cases, not 26: two came from the plan review. On the old code
  25 fail and 3 pass, not 23 and 3.
- `test_no_route_calls_the_service_on_the_loop` also checks the two service methods the
  route calls through a local name (`find_existing`, `ingest_issue`), from the code review.

## Evidence

- 1 red: `pytest tests/test_plan_actions_off_loop.py -n 4` with the old code → 25 failed, 3 passed
- 2 red: `pytest tests/test_plan_actions_off_loop.py -k slow_store` with the old code → failed, in the same run
- 3 red: `pytest tests/test_plan_actions_off_loop.py -k no_route_calls` with the old code → failed, in the same run
- 1: `pytest tests/test_plan_actions_off_loop.py -n 4` → 28 passed
- 2: `pytest tests apps/web-server/tests -n 4 -m "not slow"` → 7243 passed, 54 skipped, 9 xfailed, 1 xpassed, 2 failed; both also fail on dev (multi-arch build, rmux socket folder)
- 3: `python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → PASSED
- 4: CHANGELOG.md
- O1: `pytest tests/test_plan_actions_off_loop.py -k "slow_store or guard_read or read_before_a_run"` → passed
- O2: `pytest tests/test_plan_actions_off_loop.py -k "one_at_a_time or both_survive or take_turns or deleted_plan or audits"` → passed
- O3: `pytest tests/test_plan_actions_off_loop.py -k no_route_calls` → passed; fails when `to_thread` is taken from the two aliased calls

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 No test notices a missing db.close => rejected: test_a_slow_store_does_not_stop_the_loop asserts closed for each of the four actions; now named in the plan
- agy-plan r1 F2 The lock table keeps one lock per plan for ever => fixed (b51d9d8d61)
- agy-plan r1 F3 process_async still reads the session on the loop => fixed (b51d9d8d61)
- agy-plan r1 F4 Two statements in the spec are not right => fixed (b51d9d8d61)
- agy-diff r1: 3 findings
- agy-diff r1 F1 The plan counts 26 cases and the file has 28 => fixed (plan/2026-12-23-1258-plan-actions-off-loop.md)
- agy-diff r1 F2 The route test does not see service methods called through a local name => fixed (tests/test_plan_actions_off_loop.py)
- agy-diff r1 F3 session_id is now positional only in the locked methods => rejected: no caller passes it by name, and the full suite passes
