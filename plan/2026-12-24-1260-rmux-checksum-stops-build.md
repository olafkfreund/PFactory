---
status: approved
issue: 1260
spec: spec/2026-12-24-1260-rmux-checksum-stops-build.md
tiers:
  1: "heavy - security: the checksum is the check of a downloaded program"
reviewers:
  - agy (plan)  # independent check of the shell step
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-24-1260-rmux-checksum-stops-build.md
  - spec/2026-12-24-1260-rmux-checksum-stops-build.md
  - plan/2026-12-24-1260-rmux-checksum-stops-build.md
  - Dockerfile
  - tests/test_rmux_install_step.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a wrong rmux checksum stops the image build, and the download is retried (#1260)

The rmux step of the `Dockerfile` goes on after a wrong checksum, because it has no
`set -e`. It gets `set -eu;` at its start and a retry on its `curl`, as in
olafkfreund/AIFactory#2428 and olafkfreund/AIFactory#2429.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A wrong checksum stops the step before the archive is unpacked | test case "wrong checksum" | pre-merge |
| O2 A failed download stops the step before the archive is unpacked | test case "failed download" | pre-merge |
| O3 A failed unpack fails the step and installs nothing | test case "failed unpack" | pre-merge |
| O4 An archive without an `rmux` binary fails the step, a right archive installs `rmux`, and `WITH_RMUX=false` does nothing | test cases "no binary" and the two "good" ones | pre-merge |
| O5 `curl` tries the download again after a temporary refusal | `test_the_rmux_download_is_retried` | pre-merge |

## Steps

1. One commit:
   - `Dockerfile:159`: `RUN set -eu; \` before `if [ "$WITH_RMUX" = "true" ]`, and
     `--retry 5 --retry-max-time 300` after `curl -fsSL` in the same step.
   - `tests/test_rmux_install_step.py` (new): takes the step's text from the
     `Dockerfile`, points `/usr/local/bin` and `/tmp/rmux` into a temporary folder and
     runs it with fake `curl`, `uname` and `tar`. Six cases, and one test of the flags.
     In "failed unpack" the fake `tar` writes the binary and then fails, so the old step passes.
   - `CHANGELOG.md`, `## Unreleased`, `### Bug Fixes`: one line.

   → verify by `pytest tests/test_rmux_install_step.py`
   Deps: none
   Traps: the test must not touch the real `/usr/local/bin` or `/tmp/rmux`; it asserts
   that neither is left in the script.
   Skills: none

## Post-merge

1. At the next release, check that the image build with rmux is green.

## Tests

`pytest tests/test_rmux_install_step.py`: 7 pass; with the old `Dockerfile` 4 fail and
3 pass. No image is built.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_rmux_install_step.py` with the old Dockerfile → 4 failed, 3 passed
- 1: `pytest tests/test_rmux_install_step.py` → 7 passed
- 1: `ruff check tests/test_rmux_install_step.py; ruff format --check tests/test_rmux_install_step.py` → clean
- O1: `pytest tests/test_rmux_install_step.py -k "wrong checksum"` → passed, failed before the fix
- O2: `pytest tests/test_rmux_install_step.py -k "failed download"` → passed, failed before the fix
- O3: `pytest tests/test_rmux_install_step.py -k "failed unpack"` → passed, failed before the fix
- O4: `pytest tests/test_rmux_install_step.py -k rmux_step` → the case without a binary and both good cases passed, before the fix too
- O5: `pytest tests/test_rmux_install_step.py -k retried` → passed, failed before the fix

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 O3 passes on the old Dockerfile unless the fake tar leaves a binary => rejected: the fake tar writes the binary and then fails, and the case fails on the old step; now said in the plan
- agy-plan r1 F2 find also returns 0 when install fails => fixed (d92a3455d3)
- agy-plan r1 F3 The plan writes pytest and CI calls it by its path => rejected: the same program; the plan names the test, not the environment
- agy-diff r1: 0 findings
