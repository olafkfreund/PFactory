---
status: approved
issue: 1305
spec: spec/2026-12-28-1305-refused-assignment.md
author: olafkfreund
tiers:
  1: "heavy - money: decides whether a paid run counts as started"
  2: "light - changelog"
reviewers:
  - agy (plan)  # which answers count as refused
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-28-1305-refused-assignment.md
  - spec/2026-12-28-1305-refused-assignment.md
  - plan/2026-12-28-1305-refused-assignment.md
  - apps/web-server/server/services/delegation_runner.py
  - apps/web-server/server/services/agent_process_monitor.py
  - apps/web-server/server/routes/execution.py
  - apps/web-server/server/routes/auto_fix.py
  - tests/test_refused_assignment_1305.py
  - tests/test_delegation_v1_gaps.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a refused assignment is not a delegation (#1305)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

A refused assignment is ignored, so the issue shows as delegated and nobody works on it. A
planner-only run with pending subtasks is also continued as a full paid build.

## Proposed outcome

As O1 to O5 in the intent.

## Design

As in the spec.

## Done when

| Outcome | Proven by (`tests/test_refused_assignment_1305.py`) | When |
|---|---|---|
| O1 only a refusal stops the hand-over | `test_a_refusal_is_not_a_delegation`, `test_any_other_answer_counts` | pre-merge |
| O2 task and queue item say why, also after a reload | `test_a_refusal_is_not_a_delegation`, `test_a_failure_survives_a_reload` | pre-merge |
| O3 Start works again, one comment | `test_auto_fix_can_start_again_after_a_refusal`, `test_start_hands_over_again`, `test_a_success_clears_the_old_error`, `test_start_still_creates_a_missing_spec` | pre-merge |
| O4 no plan is no delegation | `test_no_plan_is_not_a_delegation`, `test_a_timed_out_planner_is_killed_and_not_retried`, `test_the_monitors_retry_is_the_run_that_counts` | pre-merge |
| O5 a planner run is not continued | `test_the_real_monitor_does_not_continue_a_planner_run` | pre-merge |

## Steps

1. Add the tests, then the runner, the monitor guard and the two start routes, as in the spec; update the two old
   gap tests that expected a degraded hand-over → verify by the new file and the delegation,
   Auto-Fix and agent service tests.
   Deps: none
   Traps: `answer is False`, not a falsy test. No exception text to the caller. The plan is in
   the worktree until the monitor is done.
   Skills: none
2. `CHANGELOG.md` (Unreleased, Bug Fixes) → verify by `git diff`.
   Deps: 1
   Traps: the file has older "Unreleased" headings; use the first.
   Skills: none

## Tests

`pytest tests/test_refused_assignment_1305.py`, every `tests/` file that names delegation,
`auto_fix` or `agent_service`, and `apps/web-server/tests`.

## Rollback

Revert the PR. No data migration. Reverting also brings back the paid continuation.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_refused_assignment_1305.py` with the new tests on dev's code → 19 failed, 3 passed
- 1: `pytest tests/test_refused_assignment_1305.py` → 22 passed
- 1: `pytest` on the tests/ files that name delegation, auto_fix, agent_service or process_monitor → 345 passed
- 1: `pytest` on apps/web-server/tests → 468 passed
- 2: CHANGELOG.md
- O1: `pytest tests/test_refused_assignment_1305.py` → 22 passed
- O2: `pytest tests/test_refused_assignment_1305.py` → 22 passed
- O3: `pytest tests/test_refused_assignment_1305.py` → 22 passed
- O4: `pytest tests/test_refused_assignment_1305.py` → 22 passed
- O5: `pytest tests/test_refused_assignment_1305.py` → 22 passed

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 [blocker] Planner-only run auto-continued by the monitor as a full build => fixed (apps/web-server/server/services/agent_process_monitor.py)
- agy-plan r1 F2 Failure not persisted without plan phases; log writer lacked task_id => fixed (apps/web-server/server/services/delegation_runner.py)
- agy-plan r1 F3 Old error stays on the queue item after a successful retry => fixed (apps/web-server/server/services/delegation_runner.py)
- agy-plan r1 F4 No negative test that ordinary or spec-less tasks still create a spec => fixed (tests/test_refused_assignment_1305.py)
- agy-diff r1: 1 finding
- agy-diff r1 F1 The stand-in process sets its return code twice => fixed (tests/test_delegation_v1_gaps.py)
