---
status: approved
issue: 1188
author: olafkfreund
---

# Intent: a caller cancelled during the slot grant does not hold the slot

## Problem

`PlanService._durable_admit` (`apps/backend/plan/service.py`) grants a concurrency slot with `await asyncio.to_thread(store.try_start, session_id)`. If the caller is cancelled while it waits for that thread, the `await` raises `CancelledError`, but the thread keeps running and the grant can still succeed. No work and no lease renewal follow, so the row stays `running` until its lease lapses (the #300 TTL) and one slot of the cap is lost for that long. Found in the diff review of #1168.

## Proposed outcome

- **O1.** When the caller is cancelled while the grant thread runs and the grant succeeds, the row leaves `running` at once (marked `failed` with a reason), and the caller still sees `CancelledError`.
- **O2.** When the grant fails (`SlotDenied`), when the grant only returned a job that was already running, or when the caller is not cancelled, nothing is released and behaviour is unchanged.

## Affected users and systems

PFactory backend: `process_async` and `ingest_approved_async` callers in durable (Postgres job store) mode.

## Constraints

- No change to the lease reclaim. The store's `try_start` may say whether this call made the grant (an additive key in its returned dict), because a second caller of the same running job gets the existing row back and must never release it.
- The release is best-effort and must never mask the `CancelledError`.

## Open questions

None.
