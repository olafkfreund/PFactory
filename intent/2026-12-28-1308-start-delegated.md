---
status: approved
issue: 1308
author: olafkfreund
---

# Intent: a handed-over task is not started again (#1308)

## Problem

The task Start route does not look at whether the task is already with Copilot or GitLab Duo.
Start or Resume runs the planner again (paid) and assigns the agent again. Nothing on the task
records a hand-over; only an Auto-Fix queue item does, and the route does not read it.

After the planner-only run the process monitor records the task as completed with every step
open, so the card offers Resume.

The same record is missing for the other ways a run starts: Recover with auto-restart, plan
approval, and the Auto-Fix issue button. They would build here what the agent has.

## Proposed outcome

- **O1.** Start on a handed-over task answers 409 with a reason and runs nothing.
- **O2.** When it is unknown whether the agent started, the task counts as handed over.
- **O3.** A refused or failed hand-over can be started again.
- **O4.** A second start while a hand-over is running is refused.
- **O5.** No other start path builds or hands over a handed-over task again.
- **O6.** A planner-only run does not end as completed.
- **O7.** There is a way back from the page: a declined hand-over can be started again, and an
  unconfirmed one is released by Recover, which starts nothing.

## Affected users and systems

Operators who delegate issues to Copilot or GitLab Duo; the model and agent bill.

## Constraints

No exception text in an HTTP answer. No new dependency. No new setting.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23.
