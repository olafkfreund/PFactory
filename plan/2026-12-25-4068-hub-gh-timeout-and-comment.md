---
status: approved
issue: 4068
tiers:
  1: "standard - a copy of reviewed hub files, with a new test"
reviewers:
  - agy (plan)   # the copy may meet a caller that relied on the old behaviour
  - agy (diff)   # the implementer's blind spots
files:
  - .github/workflows/factory-github-drift.yml
  - CHANGELOG.md
  - apps/backend/runners/github/gh_client.py
  - apps/backend/runners/github/providers/gitlab_provider.py
  - tests/test_hub_client_copy.py
  - plan/2026-12-25-4068-hub-gh-timeout-and-comment.md
dependencies: []
---

# Plan: take the hub's fixes for gh time-outs and GitLab comments (Factory#4068, Factory#4070)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

- A `gh` call that runs out of time was killed alone. A child it had started kept
  the output open, so the caller could wait for ever. The hub fixed that
  (Factory#4068).
- The hub's GitLab provider can now change a comment on a merge request
  (Factory#4070, `GitLabProvider.update_pr_comment`).
- This repository keeps a copy of both files, pinned to a hub commit, so neither
  is here yet.

## Proposed outcome

- **O1.** A `gh` call that runs out of time ends in time here, also when a child
  still holds its output.
- **O2.** The GitLab provider here can change a merge request comment.
- **O3.** The copied files equal the hub's at the pinned commit, which is on the
  hub's `main`.

## Design

- `gh_client.py` and `providers/gitlab_provider.py` are copied unchanged from the
  hub at `2c2ca201c309f400fd5acd18e59e9713c56dee7b`; `HUB_SHA` moves there from
  `12f4814103e24a1490d9aa89bc1a4d77eff2bf62`. Nothing else that is copied changed
  between the two commits.
- `gh` now starts in its own session, so the time-out can end it with everything
  it started. Ctrl-C in a terminal no longer reaches `gh` by itself; the client
  ends it when its call is cancelled.
- Users of the client here: `plan/service.py` and `plan/stage_machine.py`, through `GitHubProvider`.
- A small test shows that this copy has both fixes; the hub tests every case.

Rejected: a change in this copy only (the next copy would undo it).

Risk: a write that timed out is still tried again, as before (Factory#4072).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a call ends in time | `tests/test_hub_client_copy.py`, red before | pre-merge |
| O2 a comment can be changed | `tests/test_hub_client_copy.py`, red before | pre-merge |
| O3 the copy equals the hub | `cmp` with the hub at the new pin; the pin is an ancestor of the hub's `main`; the drift check in CI | pre-merge |

## Steps

1. Copy the two files, set `HUB_SHA` in `factory-github-drift.yml`, add
   `tests/test_hub_client_copy.py` and one line in `CHANGELOG.md`.
   Check: `pytest tests/test_hub_client_copy.py tests/test_hub_provider_lists.py tests/test_issue_stage_machine.py tests/test_service_emit_contract.py`; `cmp` with the hub, and
   `git merge-base --is-ancestor` of the pin and the hub's `main`.
   Deps: none
   Traps: never edit or format the copies
   Skills: none

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_hub_client_copy.py` with the old copies → 2 failed
- 1: `pytest` over the step's files and the plan and stage tests → 339 passed
- 1: `cmp` of both files with the hub at 2c2ca201 → equal
- O1: `pytest tests/test_hub_client_copy.py` → passed
- O2: `pytest tests/test_hub_client_copy.py` → passed
- O3: `git merge-base --is-ancestor 2c2ca201 origin/main` in the hub → yes; both files equal

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 the time-out test may pass before the copy => rejected: tests/test_hub_client_copy.py fails on the old copies (2 failed), seen before the drafts
- agy-plan r1 F2 only one GitHub provider uses the client => fixed (plan/2026-12-25-4068-hub-gh-timeout-and-comment.md)
- agy-plan r1 F3 the pin's place on the hub's main has no local check => fixed (plan/2026-12-25-4068-hub-gh-timeout-and-comment.md)
- agy-diff r1: 1 finding
- agy-diff r1 F1 the time limit of the test is above the 5 s of a failed kill => fixed (tests/test_hub_client_copy.py)
