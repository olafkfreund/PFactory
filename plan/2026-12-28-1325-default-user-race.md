---
status: approved
issue: 1325
tiers:
  1: "standard - one retry around an existing insert, with a regression test"
reviewers:
  - agy (plan)   # a second view on the order of events
  - agy (diff)   # the implementer's blind spots
files:
  - plan/2026-12-28-1325-default-user-race.md
  - apps/web-server/server/database/engine.py
  - tests/test_default_user_race.py
  - CHANGELOG.md
dependencies: []
---

# Plan: two servers that start at once both come up

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

With login switched off, `init_db` looks for the default user, organisation and membership and
inserts what is missing, in one transaction. Two servers that start on an empty database can both
find nothing. The second insert then fails on `users_pkey`, and that server does not start.

## Proposed outcome

- **O1.** The server that comes second takes the rows of the first and starts; there is one user, one organisation and one membership.
- **O2.** A start with rows already there works as before.
- **O3.** A clash that stays, such as another account with the same address, still stops the start.

## Design

The insert moves into `_seed_default_user()`, which logs the new user only after the commit. On an `IntegrityError` `init_db` runs it
once more: the first server commits its three rows together, so the second look finds them. A second
error is not caught, so a real fault still stops the start.

Rejected: holding the migration lock for the insert as well (it exists for Postgres only and not when
migrations run in a separate Job); `ON CONFLICT` (three statements per database dialect).

Not heavy: it changes no lock and no schema, and the clash is reproduced by a test.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the second server starts | `test_the_second_server_takes_the_rows_of_the_first` | pre-merge |
| O2 rows already there | `test_a_second_start_adds_nothing` | pre-merge |
| O3 a lasting clash is not hidden | `test_a_clash_that_stays_still_stops_the_start` | pre-merge |

## Steps

1. `apps/web-server/server/database/engine.py`: the function and the retry; test first; CHANGELOG →
   verify by `pytest tests/test_default_user_race.py`
   Deps: none
   Traps: the failed session must be closed before the retry; `init_db` runs before any request.
   Skills: none

## Tests

The new test and every test file that names `init_db` or the engine module.

## Rollback

Revert the commit. No data changes.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_default_user_race.py` without the retry → 1 failed, 2 passed (IntegrityError on the users table)
- 1: `pytest tests/test_default_user_race.py` → 3 passed
- 1: `pytest` over every test file that names init_db or the engine module → root 336 passed, 6 skipped, web 63 passed
- O1: `pytest tests/test_default_user_race.py` → 3 passed
- O2: `pytest tests/test_default_user_race.py` → 3 passed
- O3: `pytest tests/test_default_user_race.py` → 3 passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] No test that a lasting clash still stops the start => fixed (tests/test_default_user_race.py)
- agy-plan r1 F2 The test of a seeded start is not a plain one => fixed (tests/test_default_user_race.py)
- agy-plan r1 F3 The losing server logs that it created the user => fixed (apps/web-server/server/database/engine.py)
- agy-diff r1: 1 finding
- agy-diff r1 F1 Two tests leave the engine open when they fail => rejected: only after a failure, and the test process ends right after
