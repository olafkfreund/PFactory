---
status: draft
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
- `work = asyncio.ensure_future(_run())`; add done-callbacks that (a) call `renew.cancel()`, (b) discard `work` from `self._detached_runs`, (c) call `t.exception()` when `not t.cancelled()` so a failure after the caller left is retrieved. Add `work` to `self._detached_runs` (a `set` created lazily with `getattr(self, "_detached_runs", None)` or in `__init__`; use `__init__` if the class has one that sets other attributes).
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
   - `test_cancelled_caller_keeps_renewing_until_the_worker_ends`: `operation` blocks on a `threading.Event`; start `svc._durable_admit("j", operation=op)` as a task, wait until a heartbeat is recorded, cancel the task, assert `CancelledError` from awaiting it while the event is still unset, record the heartbeat count, sleep a few intervals, assert the count grew, set the event, wait for `svc._detached_runs` to empty, record the count, sleep a few intervals, assert it no longer grows.
   - `test_cancelled_caller_still_records_emitted`: same, then assert the store's row for `j` has `service_status == "emitted"`.
   - `test_cancelled_caller_still_records_failure`: the operation raises after the event; assert `service_status == "failed"` and no "never retrieved" warning (use `caplog` or `recwarn`).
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

None yet.

## Evidence

## Review triage
