---
status: approved
issue: 1308
spec: spec/2026-12-28-1308-start-delegated.md
author: olafkfreund
tiers:
  1: "heavy - money and concurrency: decides whether a second paid run may start"
  2: "standard - monitor end state, with a regression test"
  3: "light - changelog"
reviewers:
  - agy (plan)  # what counts as handed over when the answer is unknown
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-28-1308-start-delegated.md
  - spec/2026-12-28-1308-start-delegated.md
  - plan/2026-12-28-1308-start-delegated.md
  - apps/web-server/server/services/delegation_runner.py
  - apps/web-server/server/services/delegation_tracker.py
  - apps/web-server/server/services/agent_service.py
  - apps/web-server/server/services/agent_process_monitor.py
  - apps/web-server/server/services/auto_fix_service.py
  - apps/web-server/server/routes/execution.py
  - apps/web-server/server/routes/auto_fix.py
  - apps/web-server/server/routes/tasks.py
  - tests/test_start_delegated_1308.py
  - tests/test_delegation_v1_gaps.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a handed-over task is not started again (#1308)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

Start on a handed-over task pays for the planner again and assigns the agent again, and the
planner-only run leaves the task "completed" with open steps.

## Proposed outcome

As O1 to O7 in the intent.

## Design

As in the spec.

## Done when

| Outcome | Proven by (`tests/test_start_delegated_1308.py`) | When |
|---|---|---|
| O1 Start is refused and runs nothing | `test_start_refuses_a_handed_over_task`, `test_an_earlier_queue_entry_counts` | pre-merge |
| O2 unknown counts as handed over | `test_start_refuses_a_handed_over_task`, `test_an_assignment_that_raises_is_not_repeated`, `test_the_marker_is_replaced_whole`, `test_an_unreadable_marker_blocks_and_is_not_released` | pre-merge |
| O3 a refused or failed hand-over starts again | `test_a_refused_hand_over_can_be_started_again`, `test_a_failed_planner_still_ends_failed`, and `test_start_hands_over_again` of #1305, `test_start_marks_the_queue_item_while_it_plans` | pre-merge |
| O4 one hand-over at a time | `test_two_start_clicks_at_once`, `test_two_auto_fix_clicks_at_once_make_one_spec`, `test_a_second_start_during_the_hand_over_is_refused`, `test_a_claim_of_a_dead_process_is_free`, `test_a_hand_over_never_joins_another_run`, `test_auto_fix_writes_the_queue_item_only_under_the_claim`, `test_the_tracker_leaves_a_claimed_task_for_the_next_round` | pre-merge |
| O5 no other path starts or writes | `test_auto_fix_start_refuses_and_keeps_the_queue_item`, `test_no_other_path_builds_a_handed_over_task`, `test_no_path_writes_on_a_handed_over_task` | pre-merge |
| O6 a planner run is not completed | `test_a_planner_run_does_not_end_as_completed`, `test_a_build_still_ends_as_completed` | pre-merge |
| O7 way back | `test_a_declined_hand_over_can_be_started_again`, `test_auto_fix_starts_a_declined_task_again`, `test_recover_releases_an_unconfirmed_hand_over`, `test_recover_holds_the_claim_while_it_checks_and_releases` | pre-merge |

## Steps

1. Add the tests, then the record, the claim and the refusals (runner, tracker, agent service, Auto-Fix,
   the Start, Recover, approve and Auto-Fix routes) → verify by the new file and the delegation
   and Auto-Fix tests.
   Deps: none
   Traps: red line: only a refusal, Recover (unconfirmed only) or the tracker's decline
   removes the record, each under the claim; an exception must leave it. The record is written before the assignment call. The claim is
   taken before the queue write. The hand-over's own planner must still start under it.
   Skills: none
2. The monitor's end state for a planner-only run → verify by
   `test_a_planner_run_does_not_end_as_completed` and the monitor tests.
   Deps: 1
   Traps: a retry's monitor gets no command. A failed planner must still end failed.
   Skills: none
3. `CHANGELOG.md` (Unreleased, Bug Fixes) → verify by `git diff`.
   Deps: 2
   Traps: the file has older "Unreleased" headings; use the first.
   Skills: none

## Risks

As in the spec.

## Tests

`tests/test_start_delegated_1308.py`, every `tests/` file that names a changed module, and the
`apps/web-server/tests` files that do.

## Rollback

Revert the PR. No data migration; `delegation.json` and `*.lock` files left behind are ignored.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_start_delegated_1308.py` with the new tests on dev's code → 37 failed, 3 passed
- 1: `pytest tests/test_start_delegated_1308.py` → 40 passed
- 1: `pytest` on the tests/ files that name delegation, auto_fix, agent_service, execution or process_monitor → 847 passed, 32 skipped
- 1: `pytest` on apps/web-server/tests → 468 passed
- 2: `pytest tests/test_start_delegated_1308.py` → 40 passed
- 3: CHANGELOG.md
- O1: `pytest tests/test_start_delegated_1308.py` → 40 passed
- O2: `pytest tests/test_start_delegated_1308.py` → 40 passed
- O3: `pytest tests/test_start_delegated_1308.py` → 40 passed
- O4: `pytest tests/test_start_delegated_1308.py` → 40 passed
- O5: `pytest tests/test_start_delegated_1308.py` → 40 passed
- O6: `pytest tests/test_start_delegated_1308.py` → 40 passed
- O7: `pytest tests/test_start_delegated_1308.py` → 40 passed

## Review triage

- agy-plan r1: 5 findings
- agy-plan r1 F1 [blocker] No way back after a declined or unanswered hand-over => fixed (apps/web-server/server/services/delegation_runner.py)
- agy-plan r1 F2 [blocker] Two simultaneous Auto-Fix clicks could make two specs and two runs => fixed (apps/web-server/server/services/auto_fix_service.py)
- agy-plan r1 F3 [blocker] A hand-over could join a full build and still assign => fixed (apps/web-server/server/services/delegation_runner.py)
- agy-plan r1 F4 Spec creation, Recover and approval wrote or killed before refusing => fixed (apps/web-server/server/routes/execution.py)
- agy-plan r1 F5 Tests missed simultaneous clicks, other paths, failed planner, declined => fixed (tests/test_start_delegated_1308.py)
- agy-diff r1: 0 findings
