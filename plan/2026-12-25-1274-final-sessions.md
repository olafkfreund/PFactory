---
status: draft
issue: 1274
spec: spec/2026-12-25-1274-final-sessions.md
tiers:
  1: "heavy — concurrency: the guard must hold against runs, emits and discards"
  2: "standard — five portal components and three locales, with a new test"
  3: "light — documentation"
reviewers:
  - agy (plan)  # look for a writer of a final session the guard does not cover
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-25-1274-final-sessions.md
  - spec/2026-12-25-1274-final-sessions.md
  - plan/2026-12-25-1274-final-sessions.md
  - apps/backend/plan/service.py
  - tests/test_plan_final_sessions.py
  - tests/test_plan_process_failed.py
  - apps/frontend-web/src/components/planning/ApprovalPanel.tsx
  - apps/frontend-web/src/components/planning/PlanEditor.tsx
  - apps/frontend-web/src/components/planning/AnnotationPanel.tsx
  - apps/frontend-web/src/components/planning/ReadinessPanel.tsx
  - apps/frontend-web/src/components/planning/PlanBoard.tsx
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/routes/mcp_rpc.py
  - apps/frontend-web/src/components/planning/__tests__/finalSession.test.tsx
  - apps/frontend-web/src/shared/i18n/locales/en/common.json
  - apps/frontend-web/src/shared/i18n/locales/fr/common.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/common.json
  - guides/agent-handoff.md
  - CHANGELOG.md
dependencies: []
---

# Plan: an emitted or discarded plan session is final (#1274)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

| Action | emitted | discarded |
|---|---|---|
| edit, approve, reject, process | refused | refused |
| waive, re-gate, approve access, emit, emit contract | allowed | refused |
| discard | refused | no-op (unchanged) |
| poll stage | unchanged | returns the session, does nothing |

- A rejected plan can be processed again.
- One guard in the service. No REST route, OpenAPI, setting or dependency change.
- The refusal is a `PlanServiceError` with the text edits use today. Each route keeps its own
  mapping: process and apply-suggestions 404, the others 400.
- Emitted stays open to the contract emit and to what it needs (#317).
- Leave #1273 (emit after a dry run, inside `_emit`) and #1275 (plan pane, `SessionDetail.tsx`,
  `plan-store.ts`) alone.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 approve, reject and process are refused on a final session and change nothing | `tests/test_plan_final_sessions.py` | pre-merge |
| O2 no other action changes a final session | `tests/test_plan_final_sessions.py` | pre-merge |
| O3 a rejected plan can be processed again | `test_a_rejected_session_can_be_processed_again` | pre-merge |
| O4 the portal offers no refused action and says why | `finalSession.test.tsx` | pre-merge |

## Steps

1. Service, test first. Line numbers are `a2cf65bf`.
   - Add `tests/test_plan_final_sessions.py`. It uses the `svc`, `store`, `url` and `shared`
     fixtures and `_processed`, `_approve` of `tests/test_plan_row_writes_during_run.py`. It
     checks each refused action, that the session and job row do not change, a refusal that comes
     after the slot grant, that a discarded session is not polled, and the re-run of a rejected plan. See it fail first.
   - `apps/backend/plan/service.py:96`: rename `_KEEP_ON_FAILED_PROCESS` to `_FINAL_STATUSES`.
   - Before `_one_action_at_a_time` (953): add `SessionFinalError(PlanServiceError)`,
     `_refuse_final(session, what, statuses=_FINAL_STATUSES)` and `_DISCARDED`.
   - `update_plan` (2024): use the guard.
   - `process` (after the `_SETUP_RUN` block, 2178): when final, `self._mirror(session)` to free
     the granted row, then refuse. Remove `prior_status` and the #862 branch (2184, 2210-2213).
   - `process_async` (2392): refuse before admission, only when `_SETUP_RUN.get()` is None. A stage
     setup must still drop a discarded plan quietly in `process` (#1234); without this condition
     `test_dropped_plan_gets_no_draft_pr[before_grant-discard]` fails.
   - `_durable_admit._run` (2537): re-raise a `SessionFinalError` without writing `failed`.
   - `approve` (2999) and `reject` (3063): refuse both statuses, inside `_holding_row`.
   - `re_gate`, `waive`, `approve_access`: refuse discarded, inside `_holding_row`.
   - `_discard`: refuse emitted before the mutation, after the `expected_status` checks, so a
     mismatch stays 409.
   - `emit` (after `current = self.get`) and `emit_contract` (inside `_holding_row`, on a fresh
     `get`): refuse discarded.
   - `poll_issue_stage` (3532): return a discarded session unchanged. A discard can also land
     during the provider calls, so check again after the row is taken: in `needs_human`, the
     pending-advance hold and the comment-approval hold.
   - `mcp_rpc._tool_get_task_contract`: pass the `SessionFinalError` message on.
   - `tests/test_plan_process_failed.py`: the two tests that re-ran an emitted or discarded
     session now expect the refusal.
   Deps: none
   Traps: the refusal after the grant must not mark the row `failed`; do not refuse waive or
   contract emit on emitted sessions
   Skills: none
2. Portal.
   - `ApprovalPanel`: hide the form and the gates warning for `emitted` and `discarded`, and show
     `finalSession.<status>`.
   - `PlanEditor`: disable `reprocess-btn` and the edit fields, and show the same line.
   - `AnnotationPanel`: disable Apply and show the line in place of the select prompt.
   - `ReadinessPanel`: pass `discarded` to `CheckRow`, hide Waive and show the line.
   - `PlanBoard` `isFailed`: false for `emitted`, so the card has no Re-run or Dismiss.
   - Add `finalSession.emitted` and `finalSession.discarded` to en, fr and pt-BR `common.json`.
   - Add `__tests__/finalSession.test.tsx`.
   - `PlanSessionStatus` has no `discarded`, so compare a `string`. Do not extend the type:
     `SessionDetail.tsx` belongs to #1275.
   Deps: none
   Traps: run frontend checks with a temporary `HOME`
   Skills: none
3. `CHANGELOG.md` (Unreleased, Bug Fixes) and one paragraph in `guides/agent-handoff.md`. The
   changelog says damaged sessions are not repaired.
   - The discard docstrings in `plan_pipeline.py` and `service.py` say "any status except
     `emitted`". No committed OpenAPI file carries this text.
   Deps: 1
   Traps: none
   Skills: none

## Tests

Each Python run uses a temporary `HOME`. All are under `tests/`; skip `tests/docker`.

- `pytest tests/test_plan_final_sessions.py tests/test_plan_process_failed.py` passes.
- `pytest tests/test_plan_*.py tests/test_service_*.py tests/test_ingest_*.py
  tests/test_issue_stage_machine.py tests/test_stage_*.py tests/test_jobstore_state.py -n 4`
  passes.
- In `apps/frontend-web`: `npx vitest run src/components/planning`, `npx tsc --noEmit` and
  `npx eslint src/components/planning` (no errors).

## Rollback

Revert the commit. No stored data changes shape.

## Deviations

None yet.

## Not covered

Sessions already damaged by this bug and partial emits (#119). See the spec, Risks.

## Evidence

Trial run on a copy (draft, nothing implemented in the worktree):

- New tests and `test_plan_process_failed.py`: 47 passed. On the old code: 38 failed,
  9 passed.
- Related Python tests (the list above, plus the MCP, skills and invariant files), `-n 4`:
  1054 passed.
- `vitest run src/components/planning`: 96 passed. `finalSession.test.tsx` on the old components:
  8 failed, 1 passed. `eslint src/components/planning`: no errors. `ruff check` on the changed
  Python files: no new finding. `tsc --noEmit`: no errors.

## Review triage

- MCP task-contract tool hid the reason: fixed, with a test.
- A discard during a stage poll could be undone without a shared store: fixed, with a test.
- Spec overstated the hold: sentence corrected.
- ruff E501 and PLW0108: fixed. Editor fields of a final plan: now disabled.
- REST approve and reject answer 400, an edit through process 404: kept, each route keeps its
  mapping. For the manager to confirm.
