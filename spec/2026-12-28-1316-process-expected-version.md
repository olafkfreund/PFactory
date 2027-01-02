---
status: approved
issue: 1316
intent: intent/2026-12-28-1316-process-expected-version.md
---

# Spec: re-process a plan with new text only in the version the caller read

Revised on 2026-12-28 after the plan review; it replaces the PFactory section of the
CFactory#723 spec that was approved earlier that day.

## Design

- The session answer (`_session_dict`) gains `plan_version`: a SHA-256 over the status,
  the plan's canonical content, its `raw_text` and the stored review with its approval.
  Any edit, approval, waiver or new review changes it.
- `PlanUpdateBody` gains `text` and `expected_version`. They are only valid together and
  without `title`, `description` or `criteria`; anything else is a 422.
- **The edit happens inside the run.** `process_async` admits the run first. `process()`
  then, holding the run's grant, the action lock and the emit lock, reads the session
  again, compares the version, puts the new text in, clears the review and goes on
  planning. There is no saved edit that waits for a run, so nobody can get in between.
- `text` is parsed with the intake parser. It replaces `description`, `criteria` and
  `raw_text` together. Title, channel, trust mark and repository stay.
- Another version answers 409 with `{code: "plan_mismatch", message, status, plan_version}`.
  Nothing is changed, and the granted row goes back to the session's status.
- Without the new fields the code path is the one of today.

## Alternatives rejected

- The approval's `plan_hash` plus the status (the first version of this spec). The hash
  leaves out `raw_text`, which the review rules read, and says nothing of a new review.
- Save the edit, then start the run, as an edit does today. Another caller can edit and
  approve before the run starts, and the run would then replace that approval.
- Only `description`: the old `raw_text` and criteria would still judge the new plan.

## Risks

- A version must be the same after a reload and on another replica. A test covers it.
- A run that fails leaves the session `failed` with the new text, as a failed run does today.

## Verification

- O1: the version is stable over a reload and between replicas, and changes with a comment
  that is only in `raw_text`, an edit, an approval, a waiver and a new review.
- O2: the saved description, criteria and `raw_text` equal the intake parser's output.
- O3: approve, emit, edit and a second revise, each before admission and right after the
  check, in memory and with two replicas on a shared store.
- O4: the existing process and edit tests pass unchanged.
