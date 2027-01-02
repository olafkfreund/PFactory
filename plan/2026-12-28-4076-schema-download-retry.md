---
status: approved
issue: 4076
tiers:
  1: "light - one test function, with an existing check"
reviewers:
  - agy (diff)   # the implementer's blind spots
files:
  - plan/2026-12-28-4076-schema-download-retry.md
  - tests/helm/test_p4_helm.py
dependencies: []
---

# Plan: ask again when a schema download fails (Factory#4076)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

`kubeconform` downloads its schemas from GitHub's file host. A short outage there
fails `test_kubeconform_passes` and blocks a pull request whose chart is fine.

## Proposed outcome

- **O1.** A schema download that fails for a moment is asked again; an invalid chart still fails at once.

## Design

The test runs `kubeconform` up to four times, five seconds apart, and only while
its output says `failed downloading schema` and `Invalid: 0`. A schema cache in
the test's temporary folder means that only the missing ones are fetched again.
Rejected: ignoring missing schemas, which would let an unchecked manifest pass.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a failed download is asked again | `test_kubeconform_passes` with a stand-in `kubeconform` | pre-merge |

## Steps

1. `tests/helm/test_p4_helm.py` `test_kubeconform_passes`: the loop above → verify by
   running it with a stand-in that fails twice, one that always fails, and one
   that reports an invalid manifest.
   Deps: none
   Traps: the job has no other retry; keep the 30 s limit per run.
   Skills: none

## Tests

`pytest tests/helm/test_p4_helm.py::test_kubeconform_passes`

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1: `test_kubeconform_passes` with a stand-in `kubeconform` that fails two downloads → passed after 3 runs (failed after 1 run before the change)
- 1: `test_kubeconform_passes` with a stand-in that never gets its schema → failed after 4 runs
- 1: `test_kubeconform_passes` with a stand-in that reports an invalid manifest → failed after 1 run
- O1: `test_kubeconform_passes` with a stand-in `kubeconform` that fails two downloads → passed

## Review triage
- agy-diff r1: 2 findings
- agy-diff r1 F1 A download that hangs for 30 s is not asked again => rejected: every failure seen was an immediate answer, and a hanging run still ends
- agy-diff r1 F2 No committed test of the loop => rejected: it only repeats a CI check; the stand-in runs are in the evidence
