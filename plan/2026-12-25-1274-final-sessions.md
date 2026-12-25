---
status: approved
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
- #1273 and #1275 are merged on `dev`. Build on `origin/dev` (`24592579` or later) and keep their
  code: in `PlanEditor`, `reprocess-btn` keeps the `actionBusy` condition.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 approve, reject and process are refused on a final session and change nothing | `tests/test_plan_final_sessions.py` | pre-merge |
| O2 no other action changes a final session | `tests/test_plan_final_sessions.py` | pre-merge |
| O3 a rejected plan can be processed again | `test_a_rejected_session_can_be_processed_again` | pre-merge |
| O4 the portal offers no refused action and says why | `finalSession.test.tsx` | pre-merge |

## Steps

1. Service, test first. Line numbers are `a2cf65bf`; on `origin/dev` they have moved.
   - Add `tests/test_plan_final_sessions.py`. It uses the `svc`, `store`, `url` and `shared`
     fixtures and `_processed`, `_approve` of `tests/test_plan_row_writes_during_run.py`. It
     checks each refused action, that the session and job row do not change and no completion event
     is sent, a refusal that comes after the slot grant, the REST codes of approve, reject and
     process, that a discarded session is not polled, a discard during a poll (needs a human,
     closed PR, moved head, pending handoff, while the comments are read, around a spec revision,
     around each stage push, a failed push, just before the contract POST), and the re-run of a
     rejected plan. See it fail first.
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
     during the provider calls, so add two local helpers that read `self.get(session_id).status`:
     `discarded()` and `refuse_discarded()`. Do not reassign `session` from them: it must keep its
     version, so a save over another replica's change is still refused.
     - After each `_holding_row` (needs a human, closed PR, pending advance, moved head, refused
       comment, spec store, comment approval): if `discarded()`, return the stored session.
     - Around the spec revision's `process_async` call: catch `SessionFinalError` and return the
       stored session. A discard can land after the hold is released, before the run is admitted.
     - First line of the two `before_push` and two `after_push` callbacks: `refuse_discarded()`.
       The first advance path catches `SessionFinalError`, and the second one's handler checks
       `discarded()`; both return the stored session.
   - Contract POST: in `_emit_contract`'s `on_signed`, `_refuse_final(self.get(session_id),
     "contract emits", _DISCARDED)`. `_finish_stage_handoff` catches `SessionFinalError` before its
     catch-all and returns the stored session without saving.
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
   - `AnnotationPanel`: disable Apply and show the line in place of the select prompt, and in place
     of the "none applicable" text when only manual suggestions are left.
   - `ReadinessPanel`: pass `discarded` to `CheckRow`, hide Waive and show the line.
   - `PlanBoard` `isFailed`: false for `emitted`, so the card has no Re-run or Dismiss.
   - Add `finalSession.emitted` and `finalSession.discarded` to en, fr and pt-BR `common.json`.
   - Add `__tests__/finalSession.test.tsx`. Open the readiness row before asserting that Waive is
     gone, and give the session failed gates so the hidden gates warning is checked.
   - `PlanSessionStatus` has no `discarded`, so compare a `string`. Do not extend the type:
     `SessionDetail.tsx` would need new entries.
   Deps: none
   Traps: run frontend checks with a temporary `HOME`
   Skills: none
3. `CHANGELOG.md` (Unreleased, Bug Fixes) and one paragraph in `guides/agent-handoff.md`. The
   changelog says damaged sessions are not repaired, and no more.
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

Sessions already damaged by this bug and partial emits (#119) are not repaired.

## Evidence

- 1 red: `pytest` on the new tests on dev → 70 failed, 6 passed
- 1: `pytest tests/test_plan_final_sessions.py tests/test_plan_process_failed.py` → 81 passed
- 1: `pytest -n 4` on the related tests → 3054 passed, 52 skipped
- 2: `vitest run` → 50 files passed; the new file fails 10 of 11 on dev
- 2: `tsc`, `eslint` and `vite build` → no errors
- 3: CHANGELOG.md
- O1: `pytest tests/test_plan_final_sessions.py` → passed within the 81
- O2: `pytest tests/test_plan_final_sessions.py` → passed within the 81
- O3: `pytest` on test_a_rejected_session_can_be_processed_again → passed within the 81
- O4: `vitest run` finalSession.test.tsx → passed within the 50 files

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 [blocker] poll_issue_stage can still change or hand off a plan discarded during provider calls => fixed (apps/backend/plan/service.py: fresh status read after each row hold, in the push callbacks and right before the contract POST; the spec revision run's SessionFinalError is caught and the stored session returned; tests/test_plan_final_sessions.py). The session is deliberately not reloaded as the review suggested, because a reload would let a save overwrite another replica's change.
- agy-plan r1 F2 ReadinessPanel and gates-warning tests pass on the old code => fixed (apps/frontend-web/src/components/planning/__tests__/finalSession.test.tsx: opens the row and uses failed gates)
- agy-plan r1 F3 no test for the missing completion event or the route status codes => fixed (tests/test_plan_final_sessions.py: notify_completion not called; approve and reject 400, process 404; MCP proxies the same route functions)
- agy-plan r1 F4 manual-only suggestions on a final plan point at disabled controls => fixed (apps/frontend-web/src/components/planning/AnnotationPanel.tsx)
- agy-diff r1: 0 findings
