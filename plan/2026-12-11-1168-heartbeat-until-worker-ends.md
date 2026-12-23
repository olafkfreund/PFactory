---
status: approved
issue: 1168
spec: spec/2026-12-11-1168-heartbeat-until-worker-ends.md
coders:
  1: agy # owner rule (2026-12-10): Codex and agy implement, Claude manages; Codex has no shell this session
tiers:
  1: "heavy — concurrency change on the admission lease"
reviewers:
  - agy (plan) # agent-team: the step is heavy; Codex, the default plan reviewer, cannot run shell commands this session
  - claude (diff) # a provider other than the implementer (agy)
files:
  - apps/backend/plan/service.py
  - tests/test_plan_service_durable_state.py
  - plan/2026-12-11-1168-heartbeat-until-worker-ends.md
dependencies: []
---

# Plan: the lease heartbeat lives until the worker thread ends

PFactory, branch `fix/1168-heartbeat-until-worker-ends` off `dev`. The PR says `Closes #1168`.

## Decisions carried from the spec

- In `_durable_admit` (`apps/backend/plan/service.py`, about lines 1798-1880), after the slot-grant loop and the `renew = asyncio.create_task(...)` line, define an inner `async def _run()` that holds the current `try` body and its `except Exception` block unchanged (the `operation` branch with its `emitted` upsert, the `self.process` branch, and the `failed` upsert that re-raises).
- `work = asyncio.create_task(_run())`; add done-callbacks that (a) call `renew.cancel()`, (b) discard `work` from `self._detached_runs`, (c) call `t.exception()` when `not t.cancelled()` so a failure after the caller left is retrieved. Add `work` to `self._detached_runs`, initialised in `PlanService.__init__` (about lines 706-762) as `self._detached_runs: set[asyncio.Task[Any]] = set()`.
- `return await asyncio.shield(work)`. Remove the old `try/except/finally` around the work and the `finally: renew.cancel()`.
- Update the docstring paragraph on the lease with one sentence: a cancelled caller leaves the work and its renewal running until the thread ends (#1168).
- No other change to `process_async`, `ingest_approved_async` or the store.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Renewal continues after the caller is cancelled and stops when the thread ends | new test test_cancelled_caller_keeps_renewing_until_the_worker_ends | pre-merge |
| O2 The caller sees CancelledError at once; normal path unchanged | the same test, plus the existing durable-state and ingest-approved tests | pre-merge |
| O3 Bookkeeping still runs after a cancel | new tests asserting emitted, and failed when the operation raises | pre-merge |

## Steps

1. `apps/backend/plan/service.py`: apply the decisions. In `tests/test_plan_service_durable_state.py`, reusing its fake store (it records `heartbeats`) and the fixture that patches `server.jobstore` (`lease_heartbeat_interval`; patch it to about 0.01 s for these tests):
   - Every test with a blocking operation: `op` waits with `event.wait(timeout=5.0)`, and the test body is wrapped in `try: ... finally: event.set()` so a failing assertion cannot hang the executor shutdown.
   - `test_cancelled_caller_keeps_renewing_until_the_worker_ends`: `operation` blocks on a `threading.Event`; start `svc._durable_admit("j", operation=op)` as a task, wait until a heartbeat is recorded, cancel the task, assert `CancelledError` from awaiting it while the event is still unset, record the heartbeat count, sleep a few intervals, assert the count grew, set the event, wait for `svc._detached_runs` to empty, sleep one more interval (an in-flight heartbeat may still land), record the count, sleep a few intervals, assert it no longer grows.
   - `test_cancelled_caller_still_records_emitted`: same, then assert the store's row for `j` has `service_status == "emitted"`.
   - `test_cancelled_caller_still_records_failure`: the operation raises after the event; assert `service_status == "failed"`, then `gc.collect()` and assert `caplog` (logger `asyncio`) has no "exception was never retrieved" record. Do not use `recwarn`: asyncio reports this through logging, not warnings.
   → verify by:
   ```bash
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/pytest tests/test_plan_service_durable_state.py tests/test_ingest_approved.py -q
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff check apps/backend/plan/service.py tests/test_plan_service_durable_state.py
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff format --check apps/backend/plan/service.py tests/test_plan_service_durable_state.py
   ```
   Red run: the first new test before the change fails (the heartbeat count stops growing after the cancel).
   Deps: none
   Traps:
   - Run from the worktree root; the worktree has no venv, use the main checkout's `apps/backend/.venv`.
   - The local pre-commit hook cannot pass (mcp 1.x vs 2.x); the manager commits with `--no-verify` and CI gates.
   - Use the existing test helpers; do not add a new fake store.

## Post-merge

None.

## Tests

The commands under step 1, all green.

## Rollback

Revert the merge commit.

## Deviations

- Step 1: the settle wait before the no-longer-grows baseline is 0.1 s (about ten intervals), not one interval, so an in-flight heartbeat thread on a slow CI runner cannot flake the check (Claude diff review r1 F1).

## Evidence

- 1: `pytest tests/test_plan_service_durable_state.py tests/test_ingest_approved.py -q` → 29 passed; `ruff format --check` → clean; `ruff check` → no finding on changed lines (legacy debt only; CI's diff-scoped ratchet gates)
- 1 red: `pytest tests/test_plan_service_durable_state.py -q -k cancelled_caller` (before the change) → 3 failed: test_cancelled_caller_keeps_renewing_until_the_worker_ends with lease renewal stopped while the worker thread was still running (assert 1 > 1); the other two with AttributeError (no `_detached_runs`)
- O1: `pytest tests/test_plan_service_durable_state.py -q -k keeps_renewing` → passed
- O2: `pytest tests/test_plan_service_durable_state.py tests/test_ingest_approved.py -q` → 29 passed
- O3: `pytest tests/test_plan_service_durable_state.py -q -k still_records` → passed

## Review triage

- claude-diff r1: 4 findings
- claude-diff r1 F1 the no-longer-grows baseline can flake on a slow machine => fixed (settle wait 0.1 s)
- claude-diff r1 F2 red run: two tests failed with AttributeError, not on the status => fixed (Evidence line corrected)
- claude-diff r1 F3 a caller cancelled while waiting for a slot can leave a granted slot with no work until the lease lapses => deferred: #1188
- claude-diff r1 F4 closing the event loop cancels the work and its renewal => rejected: unchanged from before the change; noted in the PR
- agy-plan r1: 4 findings
- agy-plan r1 F1 [blocker] a blocking threading.Event can hang pytest teardown on a failed assertion => fixed (plan: bounded wait and try/finally event.set)
- agy-plan r1 F2 [blocker] recwarn cannot see asyncio's never-retrieved report => fixed (plan: caplog on the asyncio logger plus gc.collect)
- agy-plan r1 F3 in-flight heartbeat can flake the no-longer-grows check => fixed (plan: wait one interval before the baseline)
- agy-plan r1 F4 use create_task and initialise the set in __init__ => fixed (plan decisions)
