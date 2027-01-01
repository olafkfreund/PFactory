---
status: approved
issue: 1366
tiers:
  1: "standard — local change of a cleanup path, with a regression test"

reviewers:
  - codex (diff)
files:
  - apps/web-server/server/rmux/session.py
  - tests/rmux/test_session.py

  - CHANGELOG.md
  - plan/2027-01-01-1366-session-cleanup.md
dependencies: []
---

# Plan: a closed terminal session leaves no process behind

## Why

A session's output goes through a named pipe. When nobody watched the session, its writer still waits for a reader
when the pipe is deleted, and waits for ever. TFactory#2073 fixed the same code.

## Proposed outcome

- **O1.** After `reap_for_task`, no writer of the session's pipe is left.

## Design

Open the pipe for reading without blocking before the unlink and close it after it: a waiting writer gets through, finds
its input closed and ends. A missing pipe is ignored. Rejected: killing the writer by process id, which can hit another process.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no writer is left | `tests/rmux/test_session.py` | pre-merge |

## Steps

1. `apps/web-server/server/rmux/session.py` (`reap_for_task`): reader around the unlink → test with a waiting writer.
   Deps: none. Traps: cleanup never raises. Skills: none

## Tests

`pytest tests/rmux tests/helm`, then the full suite.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1: `pytest tests/rmux/test_session.py` → 13 passed
- 1 red: same command before the fix → 1 failed, the writer was still there
- O1: same test

## Review triage

- codex-diff r1: 1 finding
- codex-diff r1 F1 [blocker] a writer that starts after the unlink makes a regular file => rejected: it does so today as well; it ends by itself and leaves an empty file. Reviewed on the same change in AIFactory#2668.
