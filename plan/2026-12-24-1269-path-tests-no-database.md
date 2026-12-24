---
status: approved
issue: 1269
tiers:
  1: "light — one stub in one test fixture"
reviewers:
  - agy (diff)
files:
  - plan/2026-12-24-1269-path-tests-no-database.md
  - apps/web-server/tests/test_workspace_slug_traversal.py
dependencies: []
---

# Plan: the workspace path tests need no database (#1269)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

Two tests post to `/api/projects`. The route now looks up the caller's roles in the
database. The tests do not create one, so they fail when the file runs alone.

## Proposed outcome

- **O1.** The file passes alone, with an empty HOME.

## Design

The `client` fixture replaces `_member_roles` with a stub that gives no roles. With
sign-in off, which these tests use, the route allows that. Rejected: a real test
database in the fixture; these tests are about paths, and the role rules have their
own tests in `test_project_authz_routes.py`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the file passes alone | `pytest tests/test_workspace_slug_traversal.py` in `apps/web-server`, new HOME | pre-merge |

## Steps

1. `apps/web-server/tests/test_workspace_slug_traversal.py`, fixture `client`: the
   stub. → verify by the command for O1
   Deps: none
   Traps: product code does not change.
   Skills: none

## Post-merge

1. Nothing.

## Tests

The command for O1.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

## Review triage
