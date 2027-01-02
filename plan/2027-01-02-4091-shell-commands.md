---
status: approved
issue: olafkfreund/Factory#4091
tiers:
  1: "light, two commands of the developer shell, with a check by hand in the shell"
files:
  - flake.nix
  - README.md
  - docs/**
  - guides/**
  - tests/test_requirements_lock.py
  - plan/2027-01-02-4091-shell-commands.md
dependencies: []
---

# The test command of the developer shell works again

## Why
`pfactory-test` names `tests/test_planner_stub.py`, which does not exist, so pytest stops before the first test.
`pfactory-minimal-venv` makes an environment in which a part of these tests fails for missing packages.

## Proposed outcome
- **O1.** After `bootstrap-venv`, `pfactory-test` runs its tests and they pass.

## Design
Take the missing file out of the list. Remove `pfactory-minimal-venv`: `bootstrap-venv` takes seconds since the package
lock. The same change as in TFactory. A test checks that every test file the shell names exists.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the command works | `pfactory-test` in a fresh copy; a test on the file names | pre-merge |

## Steps
1. Both commands, the documents, the test. Check: `tests/test_requirements_lock.py`, the shell by hand.
   Deps: none

## Tests
The test above.

## Rollback
Revert the commit.

## Deviations

## Evidence

- 1 red: `pytest tests/test_requirements_lock.py` → 1 failed, 4 passed
- 1: `pytest tests/test_requirements_lock.py` → 5 passed
- O1: `bootstrap-venv`, then `pfactory-test` in a fresh copy → 203 passed
