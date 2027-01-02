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
- Two different versions of one language, a list, a range, or a sentence that replaces, excludes or only bounds a
  version: nothing is filled, as today.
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
- codex-diff r1: 7 findings
- codex-diff r1 F1 [blocker] "a Go 1.25 CLI" was read as a Python app => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r1 F2 [blocker] an exact version below a stated minimum won => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r1 F3 only the first number of a list or range was read => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r1 F4 lowercase "python 3.12" was missed => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r1 F5 a repository with only build output counts as empty => rejected: the check is older than this change, and such a repository has no source that could name a version
- codex-diff r1 F6 "Python 2" gave no finding => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r1 F7 "3.14rc1" became 3.14 => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r2: 5 findings
- codex-diff r2 F1 [blocker] "Replace the Python 3.12 CLI with a Rust CLI" gave Python => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r2 F2 an excluded version was pinned => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r2 F3 "24 or 22 LTS" was not seen as a list => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r2 F4 "the minimum is Python 3.11" was pinned => fixed (apps/backend/plan/emit/language_profile.py)
- codex-diff r2 F5 "24.0.0-rc.1" became 24 => fixed (apps/backend/plan/emit/language_profile.py)
