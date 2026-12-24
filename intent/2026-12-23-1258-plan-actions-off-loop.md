---
status: approved
issue: 1258
author: olafkfreund
---

# Intent: plan actions no longer stop the event loop

## Problem

Approve, reject, discard and re-gate call the synchronous plan service from `async` handlers.
While the plan store is slow, the replica answers nothing, the liveness check included. The same
is true of the session read in `_guard_session`, which every write route runs first, and of
several other routes in `plan_pipeline.py`.

Running on the loop also did one useful thing: it ran these actions one after the other within a
replica. Moving them to threads removes that.

Checked on `dev` at 78afd683: the stall reproduces (a slow store call stops a second coroutine).

## Proposed outcome

- **O1.** While the store is slow during approve, reject, discard or re-gate, the replica still
  answers other requests.
- **O2.** Two actions on one plan in one replica give the same stored result and the same answers
  as before. Approve still writes its audit entry.
- **O3.** The other direct plan store calls in `plan_pipeline.py` that are a one-line change also
  run off the loop. So does the completion callback in `contract_events.py`, which now has to
  wait for a delete.

## Affected users and systems

The portal and API clients of the plan routes. The plan service.

## Constraints

- Error answers (400, 404, 409) stay the same.
- No new dependency, setting, table or service. Keep the change small.
- Behaviour between replicas does not change.

## Open questions

None. Settled in the spec under "Decided by the manager on the owner's pre-approval of
2026-12-23".
