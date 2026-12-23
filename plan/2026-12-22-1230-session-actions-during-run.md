---
status: approved
issue: 1230
spec: spec/2026-12-22-1230-session-actions-during-run.md
tiers:
  1: "heavy — concurrency: holding the row around four writers, one of them publishing issues"
  2: "standard — error mapping in two files, with route tests"
  3: "light — changelog line"
reviewers:
  - codex   # plan review: concurrency change
  - codex   # diff review: a provider other than the implementer
files:
  - intent/2026-12-22-1230-session-actions-during-run.md
  - spec/2026-12-22-1230-session-actions-during-run.md
  - plan/2026-12-22-1230-session-actions-during-run.md
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/routes/mcp_rpc.py
  - tests/test_plan_row_writes_during_run.py
  - tests/test_plan_routes_conflict.py
  - tests/test_service_emit_contract.py
  - CHANGELOG.md
dependencies: []
---

# Plan: waive, access approval and emit hold the row (#1230)

Waive, access approval, emit and emit-contract (dry runs included) take the
hold that approve, reject and discard take, `PlanService._holding_row`. During a
run they raise `EmitInProgressError` and change nothing; while one is applied no
run is granted. No schema change. The manager does every step: they are
sequential, so none is handed off.

One rule comes first: a session with `issue_stage_requested` and no
`stage_state` is refused before the hold, so no action can take the row its
first bootstrap needs (the poller retries only a bootstrap that saved
`stage_state`). Waive and access approval answer 409; emit and emit-contract
keep their 400.

Decided: no refusal without a job store (same as approve); a held live emit
counts against the concurrency cap; readiness re-gate and the downstream outcome
callback are not changed here (follow-up issue, see Post-merge); no new retry for
automatic callers.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a waiver during a run answers 409 and changes nothing | step 1 test, step 2 route test | pre-merge |
| O2 an access approval during a run answers 409 and changes nothing | step 1 test, step 2 route test | pre-merge |
| O3 emit and emit-contract during a run answer 409, create and send nothing | step 1 test, existing emit route tests | pre-merge |
| O4 a run asked for during an emit is refused and the emit completes | step 1 test | pre-merge |
| O5 no refusal is silently dropped, no new way to lose a first bootstrap | step 1 bootstrap test, step 2 tests | pre-merge |

## Steps

1. `apps/backend/plan/service.py`, tests first in
   `tests/test_plan_row_writes_during_run.py`.
   - Next to `_holding_row` (about line 1630), add:

     ```python
     def _refuse_before_bootstrap(self, session: PlanSession) -> None:
         """Keep the row for a first stage bootstrap: take no hold before it (#1230)."""
         if session.issue_stage_requested and not session.stage_state:
             raise EmitInProgressError(
                 f"session {session.session_id!r} awaits its stage bootstrap; retry after it"
             )
     ```

   - `waive` (about line 2689): after `session = self.get(session_id)`, call
     `self._refuse_before_bootstrap(session)`, then run the rest up to the
     return inside `with self._holding_row(session):`.
   - `approve_access` (about line 3828): the same, around the lookup of the
     requirement, the curation and `_save`, with the same
     `_refuse_before_bootstrap` call before the hold.
   - `emit` (about line 2957):
     `with self._emit_lock(session_id, live=live):`, then `first = self.get(session_id)`,
     then raise the existing "staged plans emit only through the stage handoff"
     if `first.issue_stage_requested or first.stage_state`, then
     `with self._holding_row(first):` around the rest.
     The existing `current = self.get(session_id)` inside stays: it is the read
     after the hold.
   - `emit_contract` (about line 2975): the same shape, with
     `live = not kwargs.get("dry_run", True)`; raise the message `_emit_contract`
     already uses ("staged plans emit only after PR approval in the stage
     machine") before the hold, only when `not kwargs.get("stage_handoff")`
     (`tests/test_service_emit_contract.py` passes it).
   - Do not add a hold to `_emit`, `_emit_contract` or `_finish_stage_handoff`.

   Tests, new functions using the file's `svc`, `store`, `_processed`,
   `_during_run` and `_setup` (leave `ACTIONS` and `AFTER` alone), with `_Gh`
   from `tests/test_emit_resumable.py`:
   - parametrized over waive, access approval, live emit, dry emit and dry
     emit-contract: the action during a run raises `EmitInProgressError`, the
     session's waivers, access approvals, emit result, contract result and issue
     number are unchanged, `_Gh` created nothing, and the run completes. For
     waive, first give the epic one child that covers no criterion, so
     `ac-child-coverage` is a hard failure. For access approval, set
     `contract_result` with one class B requirement and pass
     `ref_exists=lambda _r: True`. For live emit, approve first.
   - live emit gated inside `_Gh`: `process_async` raises
     `EmitInProgressError`, the emit finishes `emitted`, and a second emit with a
     fresh `_Gh` creates nothing.
   - live emit-contract with a fake `http`, during a run: refused, the fake was
     never called.
   - a staged session not yet bootstrapped: waive and access approval raise
     `EmitInProgressError`, emit and emit-contract a `PlanServiceError`, and
     `store.try_start` is never called;
   - the same waive while a bootstrap is parked right after `process_async`
     returns (wrap it on the instance; fake provider as in the file's stage
     tests): refused, and the bootstrap still saves `bootstrap_pending`.
   - one test per action that no run is granted while it is applied, following
     `test_no_run_is_granted_while_an_action_is_being_applied` (line 277), if the
     two tests above do not already cover it.

   → verify by `pytest tests/test_plan_row_writes_during_run.py -q` (red before
   the service change in the `shared_sessions` and `memory` variants, green
   after), then `pytest tests -q -k "emit or waive or access or stage or contract"`.
   Deps: none.
   Traps: the hold fails closed, so a job-store fake without
   `mirror_unless_running` and `try_start` now fails these four methods; fix the
   fake in the test file and record it as a deviation. Never run against the
   real `~/.pfactory`: use a temporary `HOME`.
   Skills: none.
2. Make the refusal a 409 or a retry message; tests in
   `tests/test_plan_routes_conflict.py`.
   - `apps/web-server/server/routes/plan_pipeline.py`, `approve_access` (about
     line 817) and `waive` (about line 846):
     `except StaleSessionError` becomes
     `except (EmitInProgressError, StaleSessionError)`. It must stay above the
     `PlanServiceError` clause, which would answer 400.
   - `apps/web-server/server/routes/mcp_rpc.py`, `_tool_get_task_contract`
     (about line 247): import `EmitInProgressError` and catch it with
     `StaleSessionError`, so the tool returns the message that says to retry.
   - Tests: extend `test_an_action_during_a_run_is_409` with `waive` and
     `approve_access` (add their entries to the file's route table near line 60),
     and add one test that the MCP tool's error carries the retry message.
   → verify by `pytest tests/test_plan_routes_conflict.py -q`, red for the two
   new routes before the change.
   Deps: 1.
   Traps: none.
   Skills: none.
3. `CHANGELOG.md`, under `## Unreleased` / `### Bug Fixes`: one line, "Waive,
   access approval and emit answer 409 while a pipeline run holds the plan, and
   no run starts while they are applied (#1230)".
   → verify by `git diff --stat CHANGELOG.md`.
   Deps: 2.
   Traps: none.
   Skills: none.

## Post-merge

1. File one follow-up issue: the readiness re-gate (`re_gate`) and the
   downstream outcome callback (`record_downstream`) save without the hold; a
   first stage bootstrap refused by the emit lock or another hold is not retried
   by the poller; a lost row lease does not stop the holder.

## Tests

```
export HOME=$(mktemp -d)
pytest tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py -q
pytest tests -q
ROW_WRITES_TEST_DB_URL=postgresql+asyncpg://<local throwaway database> \
  pytest tests/test_plan_row_writes_during_run.py -q
```

All pass. `tests/test_mcp_remote_session_key.py` fails locally with a stale
installed `mcp` package; CI is the check for it.

Run before approval with throwaway code, not committed: a first prototype of the
hold passed the interleavings on SQLite and PostgreSQL; with the
before-bootstrap refusal added, 1331 tests of the emit, waive, stage, readiness,
contract, MCP and plan files passed, the only four failures being the
stale-package ones above. The bootstrap tests named in step 1 were not run.

## Rollback

Revert the commit. No data or schema change; a row held at that moment is freed
when its lease lapses.

## Deviations

- The pre-commit hook ran with a `docker` shim that reports Docker as
  unavailable: with a temporary `HOME` the Docker tests cannot log in to pull
  the private base image, so they skipped. This change touches no Docker file.

- `tests/test_service_emit_contract.py`, not in the plan's file list, edits a
  plan while its contract is emitted. With a job store that edit is now refused
  (the spec's intended 409 during an emit), so that one test runs without a job
  store and `tests/test_plan_row_writes_during_run.py` asserts the refusal. The
  PostgreSQL acceptance job in CI found it; local runs had no `DATABASE_URL`.

## Evidence

Run on 2026-12-22, Python 3.12, temporary `HOME`, `origin/dev` merged.

- Red before the service change: 32 failed, 83 passed in
  `tests/test_plan_row_writes_during_run.py` (SQLite), the parked-bootstrap
  interleaving among the failures. Green after: 115 passed.
- The same file on a throwaway PostgreSQL database: 115 passed.
- `tests/test_plan_routes_conflict.py`: the waive, access approval and MCP tool
  tests failed before the route change; 35 passed after.
- Pre-commit hook on the code commit: 6349 passed, 56 skipped.
- `pytest tests -n 6 -m "not slow"`: 6566 passed, 1 failed
  (`tests/rmux/test_wrapper.py::TestDefaultSocketDir::test_never_returns_slash_tmp`;
  the temporary `HOME` was under `/tmp`).
- `pytest apps/web-server/tests -m "not slow"`: 466 passed, 2 failed
  (`test_workspace_slug_traversal.py`, `no such table: org_members`); both also
  fail on unchanged `origin/dev`.
- Lint ratchet against `origin/dev` (ruff and mypy): passed.

## Review triage

- codex r1: 4 findings
- codex r1 F1 [blocker] a refusal before the first `bootstrap_pending` save drops that bootstrap => fixed (step 1: a helper skipped the hold on such a session, replaced after r2; the older lock and hold paths deferred to the follow-up in Post-merge)
- codex r1 F2 [blocker] the synchronous `process` takes no grant, so an emit can overlap it => rejected: no server route or tool calls it (`agent_api.plan_process` has only test callers) and approve, reject and discard have the same property; recorded in the spec risks
- codex r1 F3 [medium] the agent tool and the access CLI do not show the retry text => fixed (O5 reworded: the refusal is visible; spec caller table corrected)
- codex r1 F4 [medium] a lost lease does not stop an emit in flight => fixed (guarantee stated in the spec risks; stopping on loss is in the Post-merge follow-up)
- codex r2: 3 findings (last round; the three resolutions below were not re-reviewed)
- codex r2 F1 [blocker] processing saves `review` before bootstrap takes the row, so waive or access approval could still win it => fixed (step 1: refuse on `stage_state` alone, before the hold; parked-bootstrap test)
- codex r2 F2 [blocker] without a shared store a review can appear after the helper skipped the hold, and waive then writes unheld => fixed (step 1: the helper is gone; the check refuses instead of skipping the hold)
- codex r2 F3 [medium] a lost lease does not guarantee a save conflict => fixed (spec risks corrected)
