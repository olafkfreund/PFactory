---
status: approved
issue: 1188
spec: spec/2026-12-12-1188-cancelled-grant-releases-slot.md
coders:
  1: codex # owner rule (2026-12-10): Codex and agy implement, Claude manages
tiers:
  1: "heavy — concurrency change on the admission slot"
reviewers:
  - codex (plan) # agent-team: default plan reviewer; the step is heavy
  - claude (diff) # a provider other than the implementer (Codex)
files:
  - apps/backend/plan/service.py
  - apps/web-server/server/jobstore/store.py
  - tests/test_jobstore_state.py
  - tests/test_plan_service_durable_state.py
  - plan/2026-12-12-1188-cancelled-grant-releases-slot.md
dependencies: []
---

# Plan: a caller cancelled during the slot grant does not hold the slot

PFactory, branch `fix/1188-cancelled-grant-releases-slot` off `dev`. The PR says `Closes #1188`.

## Decisions carried from the spec

- In `_durable_admit` (`apps/backend/plan/service.py`, the grant loop at about lines 1840-1851), each attempt becomes `grant = asyncio.ensure_future(asyncio.to_thread(store.try_start, session_id))`, awaited through `asyncio.shield(grant)`. `SlotDenied` keeps today's bounded backoff.
- `apps/web-server/server/jobstore/store.py` `_try_start_async` (about lines 597-656): the idempotent return (`if me.lifecycle_state == "running": return _to_dict(me)`) becomes `return {**_to_dict(me), "granted": False}`; the final return becomes `return {**_to_dict(me), "granted": True}`. Add one sentence to the `try_start` docstring. `_to_dict` itself is unchanged.
- On `asyncio.CancelledError`: `await self._release_cancelled_grant(store, session_id, grant)`, then `raise`.
- New private method `_release_cancelled_grant(store, session_id, grant)` (async): `await grant` inside `try`; if it raises (`SlotDenied` or anything else) return (log at warning unless `SlotDenied`). If it returned a dict whose `granted` is `True` (anything else: return without writing), `await asyncio.to_thread(store.upsert, session_id, service_status="failed", error="caller cancelled before work started (#1188)")`; any exception from that is logged at warning and swallowed. It never raises except a new `CancelledError` while it waits, which may propagate.
- `failed` is the status the lease reclaim writes, so the row is terminal and the slot frees. No store change.
- Add one sentence to the `_durable_admit` docstring: a caller cancelled during the grant releases a slot it was granted (#1188).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A cancelled caller's successful grant is marked failed at once; the caller sees CancelledError | new test test_cancelled_during_grant_releases_the_slot | pre-merge |
| O2 A denied grant, or one that only returned an already-running job, writes nothing after the cancel; normal path unchanged | new tests test_cancelled_during_denied_grant_writes_nothing, test_cancelled_second_caller_leaves_the_running_job, test_try_start_reports_whether_it_granted, plus the existing durable-state, jobstore and ingest-approved tests | pre-merge |

## Steps

1. Apply the decisions in `apps/backend/plan/service.py` and `apps/web-server/server/jobstore/store.py`.
   In `tests/test_jobstore_state.py`, next to the idempotency test (about lines 200-206): `test_try_start_reports_whether_it_granted`: the first `try_start("only")` has `granted is True`, the repeat has `granted is False`.
   In `tests/test_plan_service_durable_state.py`: update `FakeStore.try_start` (about line 61) to return `{**row, "granted": False}` on its already-processing path and `{**row, "granted": True}` on a new grant (return copies, so the stored row never carries `granted`). Add a subclass `BlockingGrantStore(FakeStore)` whose `try_start` sets an `entered` `threading.Event`, then `assert release.wait(timeout=5.0)`, then runs a configurable outcome (grant via `super().try_start`, raise `FakeStore.SlotDenied`, raise `RuntimeError`). Use the existing `_wait_until` helper (about line 269) for `await _wait_until(entered.is_set)` — never call `Event.wait` on the event loop. Wrap each test body in `try: ... finally: release.set()`. Await the cancelled task with `await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)` and assert the single result is a `CancelledError` instance. The operation is a recorder (`ran = threading.Event(); operation=ran.set`) and every test asserts `not ran.is_set()` at the end.
   - `test_cancelled_during_grant_releases_the_slot`: grant outcome; after the cancel and release, the row for `j` has `service_status == "failed"` and its `error` contains `#1188`.
   - `test_cancelled_during_denied_grant_writes_nothing`: `SlotDenied` outcome; no `upsert_calls` entry for `j`.
   - `test_cancelled_second_caller_leaves_the_running_job`: pre-set the row for `j` to `processing` (so `try_start` returns `granted: False`); after the cancel, the row is still `processing` and no upsert for `j` was made.
   - `test_cancelled_grant_errors_still_raise_cancelled`: two cases (parametrise): the grant raises `RuntimeError`; or the grant succeeds and `upsert` is monkeypatched to raise `RuntimeError`. Both: the caller sees `CancelledError`, and `caplog` (logger of `plan.service`) has a warning.
   → verify by:
   ```bash
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/pytest tests/test_plan_service_durable_state.py tests/test_ingest_approved.py tests/test_jobstore_state.py -q
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff check apps/backend/plan/service.py apps/web-server/server/jobstore/store.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff format --check apps/backend/plan/service.py apps/web-server/server/jobstore/store.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py
   ```
   Red run: `test_cancelled_during_grant_releases_the_slot` before the change fails (the row stays `processing`, no `failed` upsert).
   Deps: none
   Traps:
   - Run from the worktree root; the worktree has no venv, use the main checkout's `apps/backend/.venv`.
   - The local pre-commit hook cannot pass (mcp 1.x vs 2.x); the manager commits with `--no-verify` and CI gates.
   - Do not change the #1168 work/renewal code below the grant loop.
   - Never stage, commit or push; the manager does.

## Post-merge

None.

## Tests

The commands under step 1, all green.

## Rollback

Revert the merge commit.

## Deviations

- Step 1 (Codex): the cancellation tests share one helper for the bounded wait, the `finally` gate release and the operation-recorder assertion, so every case runs the same sequence.

## Evidence

- 1: `pytest tests/test_plan_service_durable_state.py tests/test_ingest_approved.py tests/test_jobstore_state.py -q` → 63 passed; `ruff format --check` → service.py and the durable-state test clean, `tests/test_jobstore_state.py` reports lines from 545 that are unchanged and fail the same way on origin/dev; `ruff check` → no finding on changed lines
- 1 red: `pytest tests/test_plan_service_durable_state.py::test_cancelled_during_grant_releases_the_slot -q` (before the change) → AssertionError: assert 'processing' == 'failed'
- O1: `pytest tests/test_plan_service_durable_state.py -q -k releases_the_slot` → passed
- O2: `pytest tests/test_plan_service_durable_state.py tests/test_jobstore_state.py -q -k "denied_grant or second_caller or reports_whether or errors_still"` → passed

## Review triage

- claude-diff r1: 3 findings
- claude-diff r1 F1 a second cancel while waiting on the grant cancels the grant future and leaves a granted slot to the lease => rejected: accepted in the spec (a second cancel may propagate; the lease TTL bounds it, as before this change)
- claude-diff r1 F2 a concurrent second caller of the same session could get granted: False between our grant and our release upsert => rejected: millisecond window that needs duplicate concurrent processing, which already misbehaves today; the plan's case (a non-granting caller never writes) is handled and tested
- claude-diff r1 F3 Evidence claimed ruff format clean, but tests/test_jobstore_state.py has pre-existing unformatted lines => fixed (Evidence corrected)
- codex-plan r1: 4 findings
- codex-plan r1 F1 [blocker] the idempotent try_start path returns another caller's running row; releasing it would kill that job => fixed (intent/spec/plan: release only when try_start reports granted)
- codex-plan r1 F2 test waits could block the loop or hang on a regression => fixed (plan: _wait_until, wait_for bound, release gate asserted)
- codex-plan r1 F3 no test that grant or cleanup errors still surface CancelledError => fixed (plan: test_cancelled_grant_errors_still_raise_cancelled)
- codex-plan r1 F4 operation-never-ran was not observable => fixed (plan: recording operation)
