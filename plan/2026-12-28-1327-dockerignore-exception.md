---
status: approved
issue: 1327
tiers:
  1: "light - one line removed and one test, with an existing check"
reviewers:
  - agy (diff)   # the implementer's blind spots
files:
  - plan/2026-12-28-1327-dockerignore-exception.md
  - .dockerignore
  - tests/test_compose_file.py
  - CHANGELOG.md
dependencies: []
---

# Plan: an existing installation can be rebuilt

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

`docker compose up -d --build` over an installation that has run can stop with `permission denied` on
`data/gh`. `data/` is excluded from the build, but the exception `!apps/**/*.md` has a wildcard in the
middle, and then Docker walks through excluded folders too.

## Proposed outcome

- **O1.** The build works when `data/` holds a folder that only the container user may open.
- **O2.** The image gets the same files as before.

## Design

Remove the exception. It has no effect: `*.md` in `.dockerignore` covers only the top folder, so nothing
under `apps/` was excluded by it. A test keeps out exceptions with a wildcard anywhere but in a closing `/**`.

Rejected: writing the exception in another form, because nothing needs it; making the folder readable,
because it holds a login.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 rebuild with a private folder | a real `docker build` with an unreadable `data/gh` | pre-merge |
| O2 same files | file lists of the build with and without the line | pre-merge |

## Steps

1. `.dockerignore`, `tests/test_compose_file.py`, CHANGELOG → verify by `pytest tests/test_compose_file.py`
   Deps: none
   Traps: tests that read `.dockerignore`.
   Skills: none

## Tests

Every root test that names `.dockerignore`, and the two real builds.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_compose_file.py` with the exception → 1 failed, 11 passed
- 1: `pytest tests/test_compose_file.py` → 12 passed
- 1: `pytest` over every root test that names .dockerignore → 27 passed
- O1: `docker build` with an unreadable `data/gh` → works; with the exception it stops with permission denied
- O2: `docker build` with and without the exception → the same 2178 files

## Review triage
- agy-diff r1: 0 findings
