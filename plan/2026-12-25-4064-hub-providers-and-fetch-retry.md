---
status: approved
issue: 4064
tiers:
  1: "standard - mechanical, but in more than two workflow files"
  2: "standard - a copy of reviewed hub files, with a new test"
  3: "standard - new retry logic with tests"
reviewers:
  - agy (plan)   # the copy may meet a caller that relied on the old lists
  - agy (diff)   # the implementer's blind spots
files:
  - .github/workflows/agent-sandbox-drift.yml
  - .github/workflows/cq-ratchet.yml
  - .github/workflows/factory-github-drift.yml
  - .github/workflows/security-cleanup-gates.yml
  - .github/workflows/security-lint.yml
  - .github/workflows/test-collection.yml
  - .github/workflows/workflow-duplication.yml
  - CHANGELOG.md
  - apps/backend/runners/github/providers/azure_devops_provider.py
  - apps/backend/runners/github/providers/gitlab_provider.py
  - scripts/check_schema_drift.py
  - tests/test_schema_drift.py
  - tests/test_hub_provider_lists.py
  - plan/2026-12-25-4064-hub-providers-and-fetch-retry.md
dependencies: []
---

# Plan: take the hub's provider fix and retry its downloads (Factory#4062, Factory#4064)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

- Checks here download files from the hub repository. GitHub's file host
  sometimes answers 503 for a moment, and then a pull request fails although
  nothing is wrong with it.
- The hub fixed how GitLab lists are filtered and paged, and how an Azure DevOps
  work item's state is read (Factory#4062). This repository keeps a copy of those files, pinned to a hub
  commit, so the fix is not here yet.

## Proposed outcome

- **O1.** A short outage of the file host no longer fails a check here; a wrong
  address still fails at once.
- **O2.** The provider files equal the hub's at the pinned commit, which is on
  the hub's `main`.
- **O3.** Through this copy, a labelled GitLab issue behind the first page is
  found, and an Azure DevOps item in a custom finished state counts as closed;
  the callers' tests still pass.

## Design

- Every `curl` that downloads from the hub gets `--retry 5 --retry-delay 5`, as
  in the hub's own workflows. `curl --retry` repeats only on time-outs and on
  408, 429, 500, 502, 503 and 504, so a 404 still fails at once.
- `scripts/check_schema_drift.py` downloads with Python. It asks again up to five
  times on 429, 500, 502, 503 and 504, and raises everything else at once.
- The two provider files are copied unchanged from the hub at
  `12f4814103e24a1490d9aa89bc1a4d77eff2bf62`; `HUB_SHA` moves there from `2b8c9b8446f5`.
  Nothing else under the hub's `shared/factory-github` changed in between.
- Callers here: the plan stages (`stage_machine`), `routes/github.py`, `auto_fix_service` and the delegation tracker.
  GitLab matched every given label before too, so which issues match does not
  change; issues behind the first page are now found.
- A small test shows that this copy has the fix; the hub tests every case.

Rejected: a cache of the hub files (a second copy to keep right); a retry of
whole jobs (hides real failures and is slow).

Risk: a longer outage now takes up to 25 s more per download before the check
fails.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 downloads are repeated | no hub `curl` without the flag; new tests in tests/test_schema_drift.py | pre-merge |
| O2 the copy equals the hub | `cmp` with the hub at the new pin; the pin is an ancestor of the hub's `main`; the drift check in CI | pre-merge |
| O3 the fix works here | `tests/test_hub_provider_lists.py`, red before; the tests of the callers | pre-merge |

## Steps

1. `.github/workflows/*.yml` in `files:`: add `--retry 5 --retry-delay 5` to
   every `curl` of the hub.
   Check: `grep -rnE 'curl ' .github/workflows` shows no hub download without it;
   the files still parse as YAML.
   Deps: none
   Traps: a download written over several lines
   Skills: none
2. Copy `azure_devops_provider.py` and `gitlab_provider.py` from the hub's
   `shared/factory-github/providers`, and set `HUB_SHA` in
   `factory-github-drift.yml`. New test `tests/test_hub_provider_lists.py`.
   `CHANGELOG.md`: one line.
   Check: `tests/test_azure_devops_wiql.py tests/test_git_provider_base_url_guard.py tests/test_schema_drift.py` and
   `tests/test_hub_provider_lists.py` pass; `cmp` with the hub.
   Deps: 1 (same workflow file)
   Traps: never edit the copies; do not format them
   Skills: none
3. `scripts/check_schema_drift.py`: `_read_url` with the retry. Tests in
   `tests/test_schema_drift.py`: 503 then an answer, 503 for ever, and a 404 that
   is not repeated. No real waiting in tests.
   Check: `pytest tests/test_schema_drift.py`.
   Deps: none
   Traps: a fetch that cannot run must still fail the check (Factory#433)
   Skills: none

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1: `grep -rnE 'curl ' .github/workflows` → no hub download without --retry; every file parses as YAML
- 2 red: `pytest tests/test_hub_provider_lists.py` with the old copies → 3 failed
- 2: `pytest` over the 7 test files that use the providers → 107 passed, 3 skipped
- 2: `cmp` of both files with the hub at 12f4814103e2 → equal; `git merge-base --is-ancestor` says the pin is on the hub's main
- 3 red: `pytest tests/test_schema_drift.py` with the old script → 3 failed, 13 passed
- 3: `pytest tests/test_schema_drift.py` → passed within the run above
- O1: `grep -rnE 'curl ' .github/workflows` → no hub download without --retry
- O2: `cmp` with the hub at the pin → equal
- O3: `pytest tests/test_hub_provider_lists.py` → 3 passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] no check exercises the changed behaviour => fixed (tests/test_hub_provider_lists.py)
- agy-plan r1 F2 no step owns the changelog => fixed (plan/2026-12-25-4064-hub-providers-and-fetch-retry.md, step 2)
- agy-plan r1 F3 the tree already holds the changes => rejected: they were uncommitted trials; the code is committed after this approval
- agy-diff r1: 2 findings
- agy-diff r1 F1 the comment says curl uses the same list, but curl also repeats 408 => fixed (scripts/check_schema_drift.py)
- agy-diff r1 F2 the GitLab test does not read a second page => rejected: the hub tests paging; this test only shows that the copy has the fix
