---
status: draft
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
  - tests/test_plan_service_durable_state.py
  - plan/2026-12-12-1188-cancelled-grant-releases-slot.md
dependencies: []
---

# Plan: a caller cancelled during the slot grant does not hold the slot

PFactory, branch `fix/1188-cancelled-grant-releases-slot` off `dev`. The PR says `Closes #1188`.

## Decisions carried from the spec

- In `_durable_admit` (`apps/backend/plan/service.py`, the grant loop at about lines 1840-1851), each attempt becomes `grant = asyncio.ensure_future(asyncio.to_thread(store.try_start, session_id))`, awaited through `asyncio.shield(grant)`. `SlotDenied` keeps today's bounded backoff.
- On `asyncio.CancelledError`: `await self._release_cancelled_grant(store, session_id, grant)`, then `raise`.
- New private method `_release_cancelled_grant(store, session_id, grant)` (async): `await grant` inside `try`; if it raises (`SlotDenied` or anything else) return (log at warning unless `SlotDenied`). If it returned, `await asyncio.to_thread(store.upsert, session_id, service_status="failed", error="caller cancelled before work started (#1188)")`; any exception from that is logged at warning and swallowed. It never raises except a new `CancelledError` while it waits, which may propagate.
- `failed` is the status the lease reclaim writes, so the row is terminal and the slot frees. No store change.
- Add one sentence to the `_durable_admit` docstring: a caller cancelled during the grant releases a slot it was granted (#1188).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A cancelled caller's successful grant is marked failed at once; the caller sees CancelledError | new test test_cancelled_during_grant_releases_the_slot | pre-merge |
| O2 A denied grant after the cancel writes nothing; normal path unchanged | new test test_cancelled_during_denied_grant_writes_nothing, plus the existing durable-state and ingest-approved tests | pre-merge |

## Steps

1. `apps/backend/plan/service.py`: apply the decisions. In `tests/test_plan_service_durable_state.py`, reuse `FakeStore` (about line 30; it records upserts and has `try_start`) with a subclass or monkeypatched `try_start` that blocks on a `threading.Event` with `event.wait(timeout=5.0)` and then grants (or raises `SlotDenied`), and the fixture that patches `server.jobstore`. Wrap each test body in `try: ... finally: event.set()` so a failed assertion cannot hang executor teardown.
   - `test_cancelled_during_grant_releases_the_slot`: start `svc._durable_admit("j", operation=lambda: None)` as a task, wait until `try_start` has been entered (a second event set inside it), cancel the task, set the release event, assert awaiting the task raises `CancelledError`, then assert the store's row for `j` has `service_status == "failed"` and the error mentions `#1188`, and that the operation never ran.
   - `test_cancelled_during_denied_grant_writes_nothing`: same, but `try_start` raises `SlotDenied` after the event; assert `CancelledError` and no upsert for `j`.
   → verify by:
   ```bash
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/pytest tests/test_plan_service_durable_state.py tests/test_ingest_approved.py -q
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff check apps/backend/plan/service.py tests/test_plan_service_durable_state.py
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff format --check apps/backend/plan/service.py tests/test_plan_service_durable_state.py
   ```
   Red run: the first new test before the change fails (the row stays `running`/`processing`, no `failed` upsert).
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

None yet.

## Evidence

## Review triage
