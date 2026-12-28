---
status: approved
issue: 1318
spec: spec/2026-12-28-1318-one-handover-per-issue.md
author: olafkfreund
tiers:
  1: "heavy - money and concurrency: a wrong lock or check pays for the work twice"
  2: "light - changelog"
reviewers:
  - agy (plan)  # what the lock order and the check can let through
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-28-1318-one-handover-per-issue.md
  - spec/2026-12-28-1318-one-handover-per-issue.md
  - plan/2026-12-28-1318-one-handover-per-issue.md
  - apps/web-server/server/services/delegation_runner.py
  - apps/web-server/server/services/auto_fix_service.py
  - apps/web-server/server/routes/execution.py
  - tests/test_one_handover_per_issue_1318.py
  - CHANGELOG.md
dependencies: []
---

# Plan: one hand-over to the coding agent per issue (#1318)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

Two tasks on one issue can both be handed over, so the work may be paid for twice.

## Proposed outcome

As in the intent, O1 to O5.

## Design

As in the spec: one issue lock (Auto-Fix's) for Start and Auto-Fix, taken before the task claim;
`check_hand_over` refuses an issue another task handed over, or may have; the marker records
issue and repository.

## Done when

| Outcome | Proven by (`tests/test_one_handover_per_issue_1318.py`) | When |
|---|---|---|
| O1 second task refused | `test_start_refuses_an_issue_another_task_handed_over`, `test_auto_fix_refuses_it_and_makes_no_task` | pre-merge |
| O2 same moment | `test_two_starts_at_once_hand_over_once`, `test_start_and_auto_fix_share_the_issue_lock` | pre-merge |
| O3 unconfirmed counts | the `unknown-answer` and `lost-answer` cases of the first test | pre-merge |
| O4 other repository | `test_the_same_number_in_another_repository_does_not_count` | pre-merge |
| O5 409, nothing changed | `_assert_refused` in the tests above | pre-merge |

## Steps

1. Tests first, then `issue_claim`, the check over other tasks, the marker fields, Start and
   Auto-Fix -> verify by the new tests, red on HEAD.
   Deps: none
   Traps: red line: no `assign_to_user` for an issue that another task handed over or may have;
   issue lock before task claim; `start_auto_fix` already holds the issue lock when it calls
   `run_delegation`, and flock does not re-enter; a refusal writes nothing; a refused or released
   hand-over frees the issue.
   Skills: none
2. `CHANGELOG.md` -> verify by `git diff`.
   Deps: 1
   Traps: first "Unreleased" heading.
   Skills: none

## Tests

The new file, then every `tests/` and `apps/web-server/tests` file that names a changed module.
`ruff format` and `ruff check`.

## Rollback

Revert the PR. The two new marker fields are ignored by the old code.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_one_handover_per_issue_1318.py` with the new tests on dev's code → 18 failed, 3 passed
- 1: `pytest tests/test_one_handover_per_issue_1318.py` → 21 passed
- 1: `pytest` on the tests/ files that name delegation, auto_fix, the providers or the settings → 958 passed, 26 skipped
- 1: `pytest` on apps/web-server/tests → 468 passed
- 2: CHANGELOG.md
- O1: `pytest tests/test_one_handover_per_issue_1318.py` → 21 passed
- O2: `pytest tests/test_one_handover_per_issue_1318.py` → 21 passed
- O3: `pytest tests/test_one_handover_per_issue_1318.py` → 21 passed
- O4: `pytest tests/test_one_handover_per_issue_1318.py` → 21 passed
- O5: `pytest tests/test_one_handover_per_issue_1318.py` → 21 passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] Auto-Fix without delegation built the issue here and replaced the other task's queue item => fixed (apps/web-server/server/services/auto_fix_service.py)
- agy-plan r1 F2 An older marker of an Auto-Fix task did not say which issue => fixed (apps/web-server/server/services/delegation_runner.py)
- agy-plan r1 F3 No test that Recover or a decline frees the issue, nor of the 409 => fixed (tests/test_one_handover_per_issue_1318.py)
- agy-diff r1: 0 findings
