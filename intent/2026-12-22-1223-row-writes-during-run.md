---
status: approved
issue: 1223
author: olafkfreund
---

# Intent: actions during a run must not free the run's row

## Problem

`approve`, `reject`, `discard` and the stage machine write the durable job row
unconditionally. Used during a pipeline run they move the row out of `running`,
so a second pipeline can be granted for the same session (follow-up to #1209).

## Proposed outcome

- **O1.** Approve or reject during a run answers 409 and changes nothing.
- **O2.** Discard during a run answers 409 and changes nothing.
- **O3.** No write except the granted run's own moves a `running` row.
- **O4.** A crashed run can still be cleaned up; a finished plan can still be
  approved, rejected and discarded.

## Affected users and systems

PFactory web API (plan routes), stage poller, stale-ingest sweep, job-state store.

## Constraints

No new cancel mechanism. Never two pipelines; never a stuck row that nothing ends.

## Open questions

None. The decisions were made under the owner's instruction of 2026-12-22.
