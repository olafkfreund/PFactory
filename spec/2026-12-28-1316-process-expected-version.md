---
status: approved
issue: 1316
intent: intent/2026-12-28-1316-process-expected-version.md
---

# Spec: re-process a plan with new text only in the version the caller read

The PFactory section of the approved CFactory#723 spec. The owner agreed on
2026-12-28 that approving that spec approves this file.

## Design

- The session answer (`_session_dict`) gains `plan_hash`: `plan.compute_hash()` of
  the current content, the same hash an approval stores.
- `PlanUpdateBody` gains three optional fields:
  - `text`: parsed with the intake parser. It replaces `description`, `criteria` and
    `raw_text` together. Title, channel, trust mark and repository stay. With
    `description` or `criteria` it is a 422.
  - `expected_plan_hash` and `expected_status`. Given without an edit: 422.
- `update_plan` checks both right after it reads the session, before it writes, under
  the lock approve uses. For another replica the conditional save refuses (#758, 409).
- A mismatch answers 409 with `{code: "plan_mismatch", message, status, plan_hash}`.

## Alternatives rejected

- Only the hash: an approval does not change it.
- Only `description`: the old `raw_text` and criteria would still judge the new plan.

## Risks

Reconnaissance may change `plan_hash` when the repository moved. The caller reads again.

## Verification

- O1: a route test compares `plan_hash` before and after an edit.
- O2: a test with a phrase and a criterion that are only in the old text.
- O3: tests for approve, emit and edit after the read, in one service and two replicas.
- O4: the existing process and edit tests pass unchanged.
