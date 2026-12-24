---
status: draft
issue: 1264
tiers:
  1: "standard: a byte copy of hub code that was designed, reviewed and tested as heavy work in Factory#4056; over 40 lines, the drift gate checks it"
  2: "light: one documentation line"
reviewers:
  - agy (plan)   # is a copy enough, or does this repo use the old behaviour somewhere
  - agy (diff)   # the callers in this repo
files:
  - plan/2026-12-24-1264-gitlab-exact-member-copy.md
  - apps/backend/runners/github/providers/gitlab_provider.py
  - .github/workflows/factory-github-drift.yml
  - CHANGELOG.md
dependencies: []
---

# Plan: take over the exact GitLab member check from the hub

## Why

`check_permissions` in this repo's copy of the GitLab provider asks GitLab for
members that match a search text and trusts the first hit. That hit can be
another person with a similar name. The hub fixed this in Factory#4056: it looks
up the exact user name, then that user's membership by id, and answers `none`
for anything unclear, inactive or expired.

## Proposed outcome

- **O1.** The copy is byte-identical to the hub's file at the pinned commit.
- **O2.** The existing provider tests of this repo pass with it.

## Design

Copy the hub file at `2b8c9b8446f5bedc74081f08b4c3bd145d8891ac` and move
`HUB_SHA` to that commit. No line is written here by hand: the drift gate
refuses a changed copy. The behaviour is tested in the hub
(`tests/test_gitlab_check_permissions.py`), so no test is
copied.

Rejected: a local fix. The drift gate would fail, and four repos would differ.

Risk: a GitLab token that may not read `/api/v4/users` now gets `none` where it
got a role before. That is the safe side; the log says "GitLab user lookup".

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 The copy is byte-identical to the hub's file | `check_factory_github_drift.py` against the pinned commit | pre-merge |
| O2 The provider tests pass | the tests that name GitLab or the providers | pre-merge |

## Steps

1. `apps/backend/runners/github/providers/gitlab_provider.py`: replace with the
   hub's file. `.github/workflows/factory-github-drift.yml`: `HUB_SHA` to
   `2b8c9b8446f5bedc74081f08b4c3bd145d8891ac`. Check: the drift checker.
   Deps: none
   Traps: never edit the copy; fix the hub first.
   Skills: none
2. `CHANGELOG.md`: one line under the unreleased fixes.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

1. Nothing beyond the next normal release.

## Tests

The hub's drift checker, and the tests that name GitLab or the providers. On plain dev four tests of this selection already fail: two in tests/test_agent_env_sites.py (test order) and two in apps/web-server/tests/test_workspace_slug_traversal.py.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

## Review triage
