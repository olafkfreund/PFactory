---
status: approved
issue: 1312
spec: spec/2026-12-28-1312-wizard-delegate.md
author: olafkfreund
tiers:
  1: "standard - two model fields and one sync list, with tests"
  2: "heavy - money: a wrong branch starts a paid run in place of a hand-over"
  3: "standard - page code, with store tests and the type check"
  4: "light - changelog"
reviewers:
  - agy (plan)  # what a refused or restarted task may do
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-28-1312-wizard-delegate.md
  - spec/2026-12-28-1312-wizard-delegate.md
  - plan/2026-12-28-1312-wizard-delegate.md
  - apps/web-server/server/routes/tasks.py
  - apps/web-server/server/routes/execution.py
  - apps/web-server/server/services/delegation_runner.py
  - apps/web-server/server/services/agent_process_monitor.py
  - tests/test_refused_assignment_1305.py  # expected spec creation for a ticked task without spec.md
  - apps/frontend-web/src/lib/api-adapter.ts
  - apps/frontend-web/src/shared/types/ipc.ts
  - apps/frontend-web/src/stores/task-store.ts
  - apps/frontend-web/src/stores/__tests__/task-store.test.ts
  - apps/frontend-web/src/__tests__/project-routing.test.tsx  # step 3
  - tests/test_wizard_delegate_1312.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a ticked "delegate" box never turns into a build here (#1312)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

A ticked task without a linked issue, which every wizard task is, gets a paid local run.

## Proposed outcome

As in the intent, O1 to O5.

## Design

As in the spec: the field on the two models; 409 from Start when a ticked task cannot be handed
over (no agent, no linked issue, no `spec.md`); no build of a ticked task by Recover, plan
approval or the end of a spec creation; the queue record of #1308 as it is; the page shows the
refusal and the status the server has.

## Done when

| Outcome | Proven by (`tests/test_wizard_delegate_1312.py`) | When |
|---|---|---|
| O1 the choice is kept | `test_the_wizard_route_keeps_the_choice_and_the_board_shows_it`, `test_the_other_create_route_keeps_the_choice`, `test_update_keeps_the_choice_only_when_sent` | pre-merge |
| O2 handed over, one record, followed | `test_start_hands_over_and_the_server_follows` | pre-merge |
| O3 refusal, nothing starts | `test_start_says_why_it_cannot_hand_over`, `test_start_refuses_a_ticked_task_without_a_spec`, `test_an_unticked_task_still_runs_here` | pre-merge |
| O4 Recover, approval and spec creation build nothing | `test_recover_does_not_restart_a_ticked_task_here`, `test_approving_the_plan_does_not_start_a_ticked_task_here`, `test_a_finished_spec_creation_builds_only_an_unticked_task` | pre-merge |
| O5 the page shows the reason and the right status | `a refused start shows the reason ...`, `... cannot be read back`, `a duplicate click ...` and `a successful start ...` in `task-store.test.ts`, and the type check | pre-merge |

## Steps

1. Tests first, then the field on the two models and in the update's sync list -> verify by the
   three O1 tests.
   Deps: none
   Traps: the wizard uses the project route, not `POST /api/tasks`; an update writes only what
   was sent.
   Skills: none
2. The refusal in Start; no build in Recover, plan approval and at the end of spec creation ->
   verify by the O2 to O4 tests.
   Deps: 1
   Traps: red line: a ticked task never reaches `start_task_execution` for a build from Start,
   Recover, plan approval or a finished spec creation, and Start never sends it to spec creation; the refusal comes before any write; an already handed-over task
   keeps its answer; Auto-Fix is unchanged.
   Skills: none
3. `startTask` returns the answer; the page stops writing `in_progress` itself; on a refusal the
   store shows the text and reads the tasks again. Also the CI fix in
   `project-routing.test.tsx`: wait for the element (`findByTestId`), it failed once in CI ->
   verify by `task-store.test.ts`, that test file and the type check.
   Deps: 2
   Traps: never persist an earlier status; a duplicate click returns no answer and must leave the
   card as it was.
   Skills: none
4. `CHANGELOG.md` -> verify by `git diff`.
   Deps: 3
   Traps: first "Unreleased" heading.
   Skills: none

## Tests

`tests/test_wizard_delegate_1312.py`, then every `tests/` and `apps/web-server/tests` file that names a changed module.
`ruff format` and `ruff check`.

## Rollback

Revert the PR. No data migration.

## Deviations

- Spec creation: a ticked task is parked in `backlog` only if nothing is past planning; work already built keeps its end state and gets a log reason instead.
- Spec creation reads and writes only the task's own spec folder, not the newest one; without that folder nothing is started or written.
- Auto-continuation and retries start no further round for a task ticked meanwhile; the log says why.
- Start answers 409 when the tick, provider or issue changes between its two reads.
- The page reads the tasks back after a refused start only if that project is still selected.

## Evidence

- 1: `pytest tests/test_wizard_delegate_1312.py` → 26 passed
- 2 red: `pytest tests/test_wizard_delegate_1312.py` with the new tests on dev's code → 24 failed, 2 passed
- 2: `pytest tests/test_wizard_delegate_1312.py` → 26 passed
- 2: `pytest` on the tests/ files that name delegation, auto_fix, the providers or the settings → 937 passed, 26 skipped
- 2: `pytest` on apps/web-server/tests → 468 passed
- 3: `vitest run task-store.test.ts` with the first new tests on dev's page → 4 failed, 2 passed
- 3: `npm test`, `npm run typecheck`, `npm run lint`, `npm run build` → 53 test files passed, all exit 0
- 4: CHANGELOG.md
- O1: `pytest tests/test_wizard_delegate_1312.py` → 26 passed
- O2: `pytest tests/test_wizard_delegate_1312.py` → 26 passed
- O3: `pytest tests/test_wizard_delegate_1312.py` → 26 passed
- O4: `pytest tests/test_wizard_delegate_1312.py` → 26 passed
- O5: `npm test` → 53 test files passed

## Review triage

- agy-plan r1: 6 findings
- agy-plan r1 F1 [blocker] Ticked task without spec.md reached spec creation and a local build => fixed (apps/web-server/server/routes/execution.py)
- agy-plan r1 F2 [blocker] Page wrote the earlier status over what the server recorded => fixed (apps/frontend-web/src/stores/task-store.ts)
- agy-plan r1 F3 Duplicate click left the card in in_progress on page and disk => fixed (apps/frontend-web/src/stores/task-store.ts)
- agy-plan r1 F4 No test for the shown reason; spec and plan said untested => fixed (apps/frontend-web/src/stores/__tests__/task-store.test.ts)
- agy-plan r1 F5 Booleans, zero and negatives passed as a linked issue number => fixed (apps/web-server/server/routes/execution.py)
- agy-plan r1 F6 project-routing test fix listed in files without a step => fixed (plan/2026-12-28-1312-wizard-delegate.md)
- agy-diff r1: 5 findings
- agy-diff r1 F1 [blocker] Finished work was parked, and the newest spec folder was taken for the task's own => fixed (apps/web-server/server/services/agent_process_monitor.py)
- agy-diff r1 F2 [blocker] Auto-continuation built a task ticked meanwhile => fixed (apps/web-server/server/services/agent_process_monitor.py)
- agy-diff r1 F3 A failed Start could show another project's tasks on the board => fixed (apps/frontend-web/src/stores/task-store.ts)
- agy-diff r1 F4 The provider was read twice and could change in between => fixed (apps/web-server/server/routes/execution.py)
- agy-diff r1 F5 Plan approval logged the wrong status => fixed (apps/web-server/server/routes/tasks.py)
- agy-diff r2: 2 findings
- agy-diff r2 F1 [blocker] The note why nothing starts left a phase active, so an ended task showed as in progress => fixed (apps/web-server/server/services/agent_process_monitor.py)
- agy-diff r2 F2 The log said auto-starting for a parked task, and two entries stayed in memory => fixed (apps/web-server/server/services/agent_process_monitor.py)
