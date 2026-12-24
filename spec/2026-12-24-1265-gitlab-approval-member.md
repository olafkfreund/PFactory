---
status: approved
issue: 1265
intent: intent/2026-12-24-1265-gitlab-approval-member.md
---

# Spec: a GitLab approval counts only from a current member

## Design

`GitLabProvider.check_permissions` (Factory#4056, taken over in #1264) already
answers `none` for an inactive account, an unconfirmed or expired membership and
any failed request. `verify_bound_approval` uses it instead of its own reading of
`access_level`:

- The lookup of the commenter by id stays. It ties the comment to a person.
- No named approvers: the role must be `write` or `admin`, for both providers.
- Named approvers on GitLab: the person must be named and the role must be
  `read`, `write` or `admin`. Any other answer rejects.
- Named approvers on GitHub: unchanged, no role lookup.
- An exception from the lookup rejects the comment, as for GitHub today.

The constant `_GITLAB_WRITE_ACCESS` goes away.

## Alternatives rejected

- Reading `state` and `expires_at` here as well: a second copy of rules the
  provider holds.
- Asking for a role on GitHub too when approvers are named: a change nobody
  asked for.

## Risks

- A GitLab token that may not read `/api/v4/users` gets `none`, so no GitLab
  approval counts until the token is changed. That is the safe side, and the log
  says "GitLab user lookup".
- Two more requests per approval comment.

## Verification

- O1, O2: `test_gitlab_approval_needs_a_current_member`
- O3: `test_a_failed_gitlab_role_lookup_accepts_nothing`
- O4: `test_a_named_github_approver_needs_no_role_lookup` and the existing GitHub
  tests in `tests/test_issue_stage_machine.py`
