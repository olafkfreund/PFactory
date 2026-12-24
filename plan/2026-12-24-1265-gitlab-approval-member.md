---
status: approved
issue: 1265
spec: spec/2026-12-24-1265-gitlab-approval-member.md
tiers:
  1: "heavy: decides whose approval counts"
  2: "light: one documentation line"
reviewers:
  - agy (plan)   # a person who can still approve, or a valid approver who no longer can
  - agy (diff)   # the implementer's blind spots
files:
  - intent/2026-12-24-1265-gitlab-approval-member.md
  - spec/2026-12-24-1265-gitlab-approval-member.md
  - plan/2026-12-24-1265-gitlab-approval-member.md
  - apps/backend/plan/stage_policy.py
  - tests/test_issue_stage_machine.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a GitLab approval counts only from a current member

`verify_bound_approval` asks the provider for the commenter's role instead of
reading `access_level` itself. `check_permissions` answers `none` for inactive,
unconfirmed and expired members (Factory#4056, here since #1264, which must be
in the branch before step 1). Without named approvers the role must be `write`
or `admin`. A named GitLab approver needs `read`, `write` or `admin`. A failed lookup
rejects the comment. GitHub is unchanged.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Without named approvers, only a current member who may write | `test_gitlab_approval_needs_a_current_member` | pre-merge |
| O2 With named approvers, only a named current member | `test_gitlab_approval_needs_a_current_member` | pre-merge |
| O3 A failed role lookup accepts nothing | `test_a_failed_gitlab_role_lookup_accepts_nothing` | pre-merge |
| O4 GitHub as before | `test_a_named_github_approver_needs_no_role_lookup` and the existing tests in `tests/test_issue_stage_machine.py` | pre-merge |

## Steps

1. `apps/backend/plan/stage_policy.py`, end of `verify_bound_approval`: one role
   lookup with `check_permissions` when no approver is named or the provider is
   GitLab; an exception returns None. Then decide as described above. Remove
   `_GITLAB_WRITE_ACCESS`. Tests in `tests/test_issue_stage_machine.py`. The fake
   keeps listing access level 30, as GitLab does for an expired member:
   - GitLab, nobody named: `write` and `admin` count, `read` and `none` do not.
   - GitLab, alice named: `read` counts, `none` does not.
   - GitLab, only bob named: alice as `admin` does not count.
   - GitLab, the lookup raises, with and without a named approver: rejected, and
     the comment id is recorded as consumed.
   - GitHub, alice named: counts without a role lookup.
   Check: `pytest tests/test_issue_stage_machine.py`; on the old code 5 of the 10
   cases fail.
   Deps: #1264 merged into this branch first. `check_permissions` there is the
   exact lookup; with the older copy this step would make things worse.
   Traps: `gitlab_provider.py` is a vendored copy; never edit it here.
   Skills: none
2. `CHANGELOG.md`: one line under the unreleased bug fixes.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

1. Nothing beyond the next normal release.

## Tests

`pytest tests/test_issue_stage_machine.py` gives 47 passed. The five test files
that use the stage code (`test_git_no_askpass`, `test_plan_row_writes_during_run`,
`test_stage_large_repo`, `test_issue_stage_machine`,
`test_plan_session_store_failure`) give 283 passed on the tried copy.

## Rollback

Revert the commit. The old rule returns.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_issue_stage_machine.py` with the code of dev → 5 failed, 42 passed
- 1: 25497458b5
- 1: `pytest tests/test_issue_stage_machine.py` → 47 passed
- 1: `pytest` on the five test files that use the stage code → 283 passed
- 2: CHANGELOG.md
- O1: `pytest tests/test_issue_stage_machine.py` → 47 passed
- O2: `pytest tests/test_issue_stage_machine.py` → 47 passed
- O3: `pytest tests/test_issue_stage_machine.py` → 47 passed
- O4: `pytest tests/test_issue_stage_machine.py` → 47 passed

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 [blocker] high [plan/2026-12-24-1265-gitlab-approval-member.md:18]: Frontmatter sets `dependencies: []` (and Step 1 sets `Deps: none` at line 45), contradicting both [intent/2026-1 => fixed (d5b1ca28ec)
- agy-plan r1 F2 medium [plan/2026-12-24-1265-gitlab-approval-member.md:34]: O4 ("GitHub as before", which [spec/2026-12-24-1265-gitlab-approval-member.md:20] defines as "Named approvers  => fixed (d5b1ca28ec)
- agy-plan r1 F3 medium [plan/2026-12-24-1265-gitlab-approval-member.md:40-44]: Step 1 specifies two test names and "nine cases" ("on the old code 5 of the 9 cases fail") without listing  => fixed (d5b1ca28ec)
- agy-plan r1 F4 low [plan/2026-12-24-1265-gitlab-approval-member.md:23] and [spec/2026-12-24-1265-gitlab-approval-member.md:19]: Specifying "any role but `none`" invites a denylist check => fixed (d5b1ca28ec)
- agy-diff r1: 1 finding
- agy-diff r1 F1 low [plan/2026-12-24-1265-gitlab-approval-member.md:18]: Frontmatter still declares `dependencies: []` even though Step 1 ([plan/2026-12-24-1265-gitlab-approval-member.md => rejected: that field lists lockfiles and the like; step 1 names #1264
