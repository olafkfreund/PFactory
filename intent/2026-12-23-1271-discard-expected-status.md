---
status: approved
issue: 1271
author: olafkfreund
---

# Intent: discard a plan session only when its status is the expected one (#1271)

## Problem

CFactory stops a plan by discarding its PFactory session (CFactory#700). It reads the session
first and keeps an `approved` or `emitted` one. An approval that lands between that read and the
discard is lost: discard is valid from any status.

Checked on `origin/dev`: `PlanService.discard` reads the session and writes `discarded` without
looking at the status. A test that reads `processed`, approves, then discards ends with
`discarded`, with and without the shared session store.

## Proposed outcome

- **O1.** A caller can send the status it expects. A session approved after the caller's read
  stays `approved`, and the discard answers 409.
- **O2.** Without the new field, discard behaves as before.
- **O3.** A caller can tell this 409 from the 409 of a session held by a run or an emit.
- **O4.** A value that is not a session status is refused (422).

## Affected users and systems

PFactory's discard route and its stale-ingest sweep. CFactory uses the field in a later change. The portal and other
callers do not send it.

## Constraints

- One optional field. No new setting, table or dependency.
- The check and the write are covered by the same locks that approve and emit use.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23:

1. The field is `expected_status`, one status, not a list.
2. An already discarded session stays a 200 no-op, whatever status is expected. The caller
   wanted it discarded, and a retry must not fail.
3. The new 409 has an object `detail` with `code: status_mismatch`. The existing 409s keep
   their text `detail`.
4. The stale-ingest sweep reads `ingested` and then discards, which is the same race. It sends
   `expected_status: ingested`.
