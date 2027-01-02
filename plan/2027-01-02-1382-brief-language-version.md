---
status: approved
issue: 1382
tiers:
  1: "standard — reads a version from the brief into an existing contract field, with regression tests"
files:
  - plan/2027-01-02-1382-brief-language-version.md
  - apps/backend/plan/emit/language_profile.py
  - apps/backend/plan/emit/environment_block.py
  - apps/backend/plan/review/lenses/feasibility.py
  - tests/test_environment_block.py
  - CHANGELOG.md
dependencies: []
reviewers:
  - codex   # diff review, default of agent-team mode
---

# Plan: the language version in a brief reaches the contract of a new app

## Why

"Python 3.12" in a brief is lost when the repository is empty: the contract names no version and the app gets Python 3.13,
also in the `flake.nix` and `Dockerfile` it is delivered with.

## Proposed outcome

- **O1.** A new app is built, tested and delivered with the Python, Node or Go version that its brief names.
- **O2.** A version that cannot be provided is shown in the plan review.

## Design

`language_profile.brief_version` reads "Python 3.12", "Node.js 24", "Go 1.25" for the language of the app and compares it
with the versions that the pinned nixpkgs has (the same list as AIFactory's and TFactory's provisioner).
`environment.toolchain` takes it; build and test already honour that field.

- "3.12 or later", ">= 3.12", "3.12+": the default stays when it meets that, else the lowest version that does.
- A Go version is a minimum by Go's own rule, so an older one than we have keeps the default.
- Two different versions of one language: nothing is filled, as today.
- Not available: nothing is filled and the feasibility review gets a finding with the version used instead and the ones
  that exist. It does not block: the person who approves decides.
- Only for an empty repository; otherwise its own files say the version.

Rejected: refusing such a plan (a brief may name an old version in passing); filling versions from the brief for existing
repositories (their files are the better source).

Risk: a brief that names a version of its input, not of itself ("reads Python 3.11 bytecode"). Then the app runs on that
version, which the plan shows.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the version reaches the contract | cases in `tests/test_environment_block.py`; the brief of the proof run gives 3.12 | pre-merge |
| O2 an unavailable version is a finding | case in `tests/test_environment_block.py` | pre-merge |

## Steps

1. Add `brief_version`, use it in `attach_committed_environment` and in the feasibility lens → verify by the tests above
   and the whole suite.
   Deps: none
   Traps: "go" is a verb, so names keep their case; the version list must match `_COMMITTED_TOOLS` of the provisioner.
   Skills: none

## Tests

`python -m pytest tests/test_environment_block.py`, then the whole suite.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1: `python -m pytest tests/ -n 20 --ignore=tests/docker -m "not slow"` → all passed
- O1: `python -m pytest tests/test_environment_block.py` → passed; the brief of the proof run gives `python: 3.12`
- O2: `python -m pytest tests/test_environment_block.py -k not_available` → passed

## Review triage
