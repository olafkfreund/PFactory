---
status: approved
issue: 1265
author: olafkfreund
---

# Intent: a GitLab approval counts only from a current member

## Problem

`verify_bound_approval` in `apps/backend/plan/stage_policy.py` decides whether an
`/approve` comment counts. For GitLab it reads the commenter's membership by id
and looks only at `access_level`. GitLab still lists a member whose account is
blocked, whose membership waits for confirmation, or whose membership expired
earlier that day. Such an approval is accepted. With a named approver in
`.factory.yml` or CODEOWNERS, not even the level is read.

Shown with a fake provider, not against a live GitLab.

## Proposed outcome

- **O1.** Without named approvers, a GitLab approval counts only from a current member who may write.
- **O2.** With named approvers, a GitLab approval counts only from a named person who is a current member.
- **O3.** A failed role lookup accepts nothing.
- **O4.** GitHub approvals are decided as before.

## Affected users and systems

People who approve plan stages with a comment on a GitLab merge request.

## Constraints

- Nothing becomes easier to approve.
- No live GitLab is contacted.
- Needs #1264: that copy of `check_permissions` is the one that answers exactly.

## Open questions

None open. Decided by the manager on the owner's pre-approval of 2026-12-23:

- A named approver with read access keeps the right to approve. The policy file names them on purpose.
