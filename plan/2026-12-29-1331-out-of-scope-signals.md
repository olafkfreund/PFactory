---
status: approved
issue: 1331
tiers:
  1: "standard — a text rule in one lens, with a regression test"
reviewers:
  - codex   # diff review: a rule that hides a privacy finding must not hide a real one
files:
  - plan/2026-12-29-1331-out-of-scope-signals.md
  - apps/backend/plan/review/lenses/compliance.py
  - apps/backend/plan/emit/compliance_block.py   # the contract names the same data classes
  - tests/test_compliance_lens.py
dependencies: []
---

# Plan: what is out of scope is not a privacy signal

## Why

A brief said "Login, user accounts and authorization are out of scope." The privacy lens read
"accounts", blocked the plan for a missing jurisdiction and added three more findings. The
security lens asks for exactly that sentence, so a person could not satisfy both.

## Proposed outcome

- **O1.** A statement that something is out of scope, or that the app has none, is no signal.
- **O2.** A real use of personal data still counts, also in the same text or the same sentence.

## Design

`signal_text()` leaves statements out of the text that the signals are searched in, and only:

- a sentence that is nothing but a list and "is/are out of scope", or "Out of scope: ...";
- a sentence that is nothing but "there are no ..." or "the app has no ...";
- a line under a heading "Out of scope", "Not in scope" or "Non-goals", up to the next heading of
  the same or a higher level.

In each of these, every privacy word must be an item of its own ("user accounts"). In "retains
photos" or "photo upload limits" it is part of something else, and the sentence stays. So does one
with a condition (on, for, without, but). Each field of the plan is read on its own. The rule errs
towards one finding too many. The texts that satisfy an obligation are still searched in full.

Rejected: dropping the word `accounts` from the pattern, because accounts are personal data. A model
call, because every lens is deterministic.

Risk: an odd sentence hides a signal. The same data named anywhere else in the plan still counts.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no signal from what is out of scope | `tests/test_compliance_lens.py` | pre-merge |
| O2 a real use still counts | `tests/test_compliance_lens.py` | pre-merge |

## Steps

1. `apps/backend/plan/review/lenses/compliance.py`: add `signal_text()` and `signal_scan_text()` and search the signals in it (the rules, `is_social`, `detect_data_classes`, `processes_personal_data`) → verify by `pytest tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_jurisdictions.py`
   Deps: none
   Traps: the "already addressed" patterns keep the full text.
   Skills: none

## Tests

The command of step 1; all pass, and the new cases fail on the old code.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

## Review triage
