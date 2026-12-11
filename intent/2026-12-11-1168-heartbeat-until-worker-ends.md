---
status: approved
issue: 1168
author: olafkfreund
---

# Intent: the lease heartbeat lives until the worker thread ends

## Problem

`PlanService._durable_admit` (`apps/backend/plan/service.py`) runs the plan pipeline in a worker thread (`asyncio.to_thread`) and renews the job lease from an event-loop task. If the caller is cancelled (client disconnect, request timeout), the `finally` cancels the renewal task at once, but the worker thread keeps running. After the lease TTL another grant can reclaim the slot while the first review is still running, so the cap is exceeded and two runs can work on one job. The same path serves `process_async` and `ingest_approved_async`.

## Proposed outcome

- **O1.** When the caller of `_durable_admit` is cancelled, the lease keeps being renewed until the worker thread finishes, and renewal stops after it finishes.
- **O2.** The caller still sees `CancelledError` straight away; return values and exceptions on the normal path are unchanged.
- **O3.** The bookkeeping after the work (`emitted` for an operation, `failed` with a reason on an exception) still happens when the caller was cancelled.

## Affected users and systems

PFactory backend: plan processing and artifact review under the durable admission cap (multi-replica Postgres deployments).

## Constraints

No change to the job store or its schema. No new dependency. Must not keep the event loop from shutting down beyond the worker's own run.

## Open questions

None.
