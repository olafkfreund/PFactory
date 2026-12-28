---
status: approved
issue: 1305
intent: intent/2026-12-28-1305-refused-assignment.md
---

# Spec: a refused assignment is not a delegation (#1305)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

- `run_delegation`: `answer is False` or `NotImplementedError` is a refusal. Anything else counts.
- Before the comment: the planner must have finished in time, exited 0 and left a subtask in
  `test_plan.json` (`run.py` exits 0 when planning fails). The runner waits for the process
  monitor, which copies the plan out of the worktree, follows its retry, and stops it from
  retrying a run the runner killed.
- The monitor does not auto-continue a `--stop-after-planning` run: every subtask of a planner
  run is pending, so it would start a full paid build. The profile and model retries reuse the
  command, flag included, and their monitors get no command, so they cannot continue either.
- A failure writes the reason to the task log (file and, with DB logs, the store) and the queue
  item, sets the task to `human_review` / `errors` and raises `NotDelegatedError`. Both start
  routes answer 502 with a fixed text.
- With no `test_plan.json`, or one without phases, the plan status writer writes nothing. A
  reload reads `human_review` / `errors` from the failed phase in the task log; the board row
  for other replicas is saved from that.
- A success updates an existing queue item too, so a retry from the task's Start button is tracked,
  and clears its old error.
- The task Start route reads the delegation flags from `requirements.json` as well (an Auto-Fix
  task has them only there) and does not run spec creation before a hand-over.

## Alternatives rejected

- Judge the planner by `status.json`, as TFactory does: here the monitor does not copy that file
  out of the worktree. The subtasks in the plan answer the same question.
- Catch the failure in `start_auto_fix` to mark the queue: misses the task Start route.

## Risks

- A plan left by an earlier run counts for a later run that exits 0 without writing one.
- An exception from the assignment call itself is handled as before (error, not "refused").
- After a planner-only run the monitor records the run as completed; "delegated" is only the
  event and the queue item, as before.

## Verification

`tests/test_refused_assignment_1305.py`, plus the delegation, Auto-Fix and agent service tests.
