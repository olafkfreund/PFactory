---
status: approved
issue: 1318
intent: intent/2026-12-28-1318-one-handover-per-issue.md
---

# Spec: one hand-over to the coding agent per issue (#1318)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

- **Lock.** Auto-Fix's `.pfactory/issue-N.lock` becomes `issue_claim` in `delegation_runner.py`.
  Start takes it too, when it hands over. Order everywhere: issue, then task. `claimed=True` of
  `run_delegation` now means the caller holds both. Both locks do not block.
- **Check.** `check_hand_over`, which every hand-over passes under those locks, also looks at the
  other tasks: a queue item of another task with the same issue and repository and status
  `delegated` or `in_review`, or another task's `delegation.json` for that issue and repository.
- **Record.** `delegation.json` now holds `issueNumber` and `repo`, because the queue item is one
  per issue and may be overwritten. An older marker takes them from its queue item, else from the
  task's metadata. An unknown repository counts as this one.
- **Auto-Fix.** It checks before it would make a new task that asks for delegation, so a refusal
  leaves no new task folder.
- **Start.** It hands over the issue it locked; if the linked issue changed between its two
  reads, it answers 409 "Press Start again".

## Alternatives rejected

- A second issue lock beside Auto-Fix's: two locks for one thing.
- The queue alone: it has one item per issue, and an unconfirmed hand-over is not in it.
- The check inside the task claim only: two tasks would both pass.

## Risks

- A task whose agent's work is in review or merged keeps its issue: a second task cannot hand the
  same issue over until that task's records are gone. Deliberate, it is what "per issue" says.
- Auto-Fix also refuses to build such an issue here: that is paid for too, and its queue item would
  replace the one the follower reads.

## Verification

`tests/test_one_handover_per_issue_1318.py`, through the real Start route and Auto-Fix start.
