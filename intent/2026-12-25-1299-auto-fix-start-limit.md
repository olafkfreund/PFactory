---
status: approved
issue: 1299
author: olafkfreund
---

# Intent: Auto-Fix starts a limited number of runs per poll (#1299)

## Problem

Confirmed on `origin/dev` at 11004b82. The copy is in use:

- Sidebar, GitHub Issues (also shown for GitLab and Azure DevOps), `GitHubIssues`, the Auto-Fix
  switch, `useAutoFix`: a 5-minute timer and Refresh call `POST .../auto-fix/check-new`.
- `check_new_and_start_all` calls `start_auto_fix` for every new issue, with no limit.
- The page then calls `POST .../{N}/start` again for each issue the server had just started.
- The server never reads the switch; only the page does, when it loads. A tab left open keeps
  polling, and starting, after Auto-Fix is turned off elsewhere.
- Two polls that overlap (two tabs) list the same issues and start each twice.

What a start costs:

- Delegation on (a spec with `enableDelegation`): `run.py --stop-after-planning` runs the planner
  agent, and the issue is assigned to Copilot or Duo. Both are paid. A spec that a poll creates
  gets the flag only on GitHub (project setting `delegateByDefault`).
- Delegation off (the default): `run.py` exits 1 with "PFactory plans; it does not implement"
  before any agent (#607). No model cost, but still a spec folder and a process per issue. Tried
  with `run.py` itself and a fake token.

## Proposed outcome

- **O1.** One poll starts at most 3 new issues by default, oldest first. The number can be changed.
- **O2.** The rest start on later polls, and the number waiting is reported.
- **O3.** Overlapping polls of one project start no issue twice and share one limit.
- **O4.** The page starts nothing on its own.
- **O5.** With Auto-Fix off, a poll starts no new run, also one already under way.

## Affected users and systems

Operators with Auto-Fix switched on; the model and Copilot/Duo bill.

## Constraints

No new dependency, table or service. CI runs with sign-in on and against PostgreSQL.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23:

- Take over the AIFactory#2538 design, limited to what PFactory needs.
- The default Auto-Fix run failing since #607 is a separate fault. It is reported, not fixed here.
