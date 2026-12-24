---
status: approved
issue: 1250
author: olafkfreund
---

# Intent: issue staging does not stay blocked for a large repository

## Problem

Issue staging reads three small things through a checkout of the whole repository: the policy on the
base branch (`.factory.yml`, `CODEOWNERS`) the intent file on its own pushed branch, and
the spec file when the spec is approved. That
checkout is refused above 500 MB or 50,000 files.

- A repository over the limits never gets past the policy read. It fails on every retry with
  "base branch policy could not be read", and the poller logs only `ValueError`.
- The case the issue describes is also real, but narrow: the pushed branch is over the limits and
  the base branch is not (for example a base at exactly 50,000 files, plus our intent file). The
  lookup then fails, setup pushes again, and git rejects the push on every retry.

Both were reproduced on `dev` at 7207649c with a local git remote and lowered limits.

## Proposed outcome

- **O1.** Setup reads the base-branch policy of a repository that is over the limits.
- **O2.** A retry finds its own pushed branch over the limits and opens its PR without a new push.
- **O3.** A branch holding a commit that is not ours is still refused and left as it was.
- **O4.** A setup that cannot go on logs a reason that says what a person can do.
- **O5.** `/approve spec` reads the reviewed spec of a repository that is over the limits.

## Affected users and systems

People who use issue staging (`ISSUE_STAGES_ENABLED`) on large repositories. PFactory web server
and its stage poller.

## Constraints

- The limits are not raised. Git hardening and token handling stay as they are.
- Nothing is force-pushed. No token or remote-controlled text goes into a reason.
- `plan/service.py` changes only at the spec read (#1246 and #1224 change it now).

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23:

- The policy read is fixed too, not only the branch lookup. Without it a large repository stays
  blocked before the lookup is ever reached.
- The reason goes to the server log, the channel a failed setup already uses. No new session field
  or UI.
