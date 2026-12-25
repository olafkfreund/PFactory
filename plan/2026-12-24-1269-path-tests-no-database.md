---
status: approved
issue: 1269
tiers:
  1: "light — one test fixture"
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

The `client` fixture gives the route its own SQLite file, through the `get_db`
override that `test_project_authz_routes.py` uses too. It holds the `default` user,
which these tests use because sign-in is off, as owner of the `default`
organisation. Without that row the route answers 403. Rejected: a stub for the role
lookup; it was tried and is not enough, because the permission check before the
route reads the same table.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the file passes alone | `pytest tests/test_workspace_slug_traversal.py` in `apps/web-server`, new HOME | pre-merge |

## Steps

1. `apps/web-server/tests/test_workspace_slug_traversal.py`, fixture `client`: the
   database. → verify by the command for O1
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

- The fixture also turns sign-in off itself. The code review showed that the tests
  relied on `APP_DISABLE_AUTH` from outside.

## Evidence

- 1 red: `pytest tests/test_workspace_slug_traversal.py` in apps/web-server with the code of dev → 2 failed, 11 passed
- 1: 85db60cd
- O1: `pytest tests/test_workspace_slug_traversal.py` in apps/web-server, new HOME, without `APP_DISABLE_AUTH` → 13 passed

## Review triage

- agy-diff r1: 2 findings
- agy-diff r1 F1 [blocker] High apps/web-server/tests/test_workspace_slug_traversal.py:144-167: The `client` fixture relies on `DISABLE_AUTH` being `True` ("because sign-in is off" in the plan), bu => fixed (45927d10)
- agy-diff r1 F2 Medium apps/web-server/tests/test_workspace_slug_traversal.py:148-163: `await engine.dispose()` sits after `async with AsyncSession(engine) as db: ... yield db` with no ` => fixed (45927d10)
