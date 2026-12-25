---
status: approved
issue: 1246
author: claude
---

# Intent: a failed write to the shared session store is not reported as success (#1246)

## Problem

`PlanService._upsert_session` catches every error from the shared session store, logs a warning
and carries on. The request answers success.

A change to a stored plan is then lost on every replica. `get` reads through the shared store, so
the next read returns the old row, also on the replica that made the change. A new plan (ingest)
exists only in the cache of the replica that took it. Reproduced: with the store write
failing, `approve` returned `approved=True`, and the next read on the same and on another service
said `approved=False`. The job row is still written, so it can show a status the plan does not have.

Raising on every failed write is not safe either. Some writes record something that already
happened outside PFactory: GitHub issues, a pushed branch and draft PR, a handoff. A live emit
saves each issue number as the issue appears (#725, #1234). Stopping there loses the numbers, and
a retry can create the same issues again.

One write already does this right: outcome feedback reads the row back and raises if it did not
land (`record_downstream`).

## Proposed outcome

- **O1.** A person's action (ingest, edit, process, approve, reject, discard, waive) whose write
  fails answers an error, not success, and can be retried.
- **O2.** A failed write does not stop an emit, stage setup or handoff half way through its
  outside effects.
- **O3.** When such an operation cannot store what it did, the answer says so and names what was
  created (issue numbers, PR), so nobody repeats it blindly.
- **O4.** The job row does not show a change that the session store did not take.
- **O5.** Without the shared session store, nothing changes.

## Affected users and systems

People using the plan actions in the UI, the API and MCP. Replicas that share the PostgreSQL
session store. `apps/backend/plan/service.py` and the plan routes in `apps/web-server`.

## Constraints

- No new table and no new setting.
- A stale copy still answers `StaleSessionError` as today.
- An edit writes the job row before the session store (#1209). A failed store write must undo that
  row too, or O4 does not hold.
- A store outage during a pipeline run must not record the plan as `failed`.
- Emit resume (#119, #725) keeps working.

## Open questions

None.

Settled: when issues were created and the final write still fails, an error that names them is
enough, and there is no replay store. Decided by the manager under the owner's delegation of
2026-12-23.
