---
status: approved
issue: 1305
author: olafkfreund
---

# Intent: a refused assignment is not a delegation (#1305)

## Problem

GitHub and GitLab can refuse to assign the agent without an error. The runner ignores the answer
and shows the issue as delegated, so nobody works on it.

The code is in use: the project setting "delegate by default" (`GeneralSettings.tsx`) on a GitHub
project, then Auto-Fix (the issue button or a poll) reaches `run_delegation`.

The same place also hands over without a plan: a failed or timed-out planner still ends in an
assignment and "delegated".

## Proposed outcome

- **O1.** Only a refusal (`False`, or no agent at the provider) stops the hand-over. An unknown
  answer counts as handed over.
- **O2.** After a refusal the task is not shown as delegated, and the task and the queue item say why.
- **O3.** Start works again, and the plan comment is not posted twice.
- **O4.** A planner that failed, timed out or made no plan is not reported as delegated.
- **O5.** A planner-only run is never continued as a full paid build.

## Affected users and systems

Operators who delegate issues to Copilot or GitLab Duo; the model and agent bill.

## Constraints

The shared provider copy is not edited. No exception text in an HTTP answer. No new dependency.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23.
