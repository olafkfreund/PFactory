---
status: approved
issue: 1188
intent: intent/2026-12-12-1188-cancelled-grant-releases-slot.md
---

# Spec: a caller cancelled during the slot grant does not hold the slot

## Design

In `_durable_admit`, run each grant attempt as a task and shield it:

```python
grant = asyncio.ensure_future(asyncio.to_thread(store.try_start, session_id))
try:
    await asyncio.shield(grant)
    break
except SlotDenied:
    ...backoff as today...
except asyncio.CancelledError:
    await self._release_cancelled_grant(store, session_id, grant)
    raise
```

`_release_cancelled_grant` waits for the grant (it cannot be cancelled: the thread runs on), and if it returned without raising, upserts the row `service_status="failed"`, `error="caller cancelled before work started (#1188)"` through `asyncio.to_thread(store.upsert, ...)`. `failed` is the status the lease reclaim already writes, so the row is terminal and the slot frees. Any exception from the grant or the upsert is logged at warning and swallowed, so the caller always gets its `CancelledError`. A second cancel while waiting is allowed to propagate (the lease TTL still bounds it).

## Alternatives rejected

- Releasing via a new store method: the store has none, and `upsert` to a terminal status is already how `process()` failures free the slot.
- Continuing with the work after a cancel: the caller is gone and no one reads the result; #1168 keeps work that already started, but here none has.

## Risks

- A grant that fails after the cancel: nothing to release; logged only if it is not `SlotDenied`.
- The row is marked `failed`, not a new status: a retry by the client creates a fresh admission as today.

## Verification

- O1: a test whose fake store's `try_start` blocks on an event; cancel the caller, release the event, assert `CancelledError` and that the row is `failed` with the reason.
- O2: the same test with `try_start` raising `SlotDenied` after the cancel leaves no upsert; the existing durable-state and ingest-approved tests stay green.
