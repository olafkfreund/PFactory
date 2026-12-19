---
status: approved
issue: 1199
author: olafkfreund
---

# Intent: a cancelled caller neither exceeds the admission cap nor leaves a slot held

## Problem

Two cancellation races in the durable admission path (`apps/backend/plan/service.py`), both reproduced with deterministic tests on `origin/dev` `aaf8f01f`:

1. **The cap is exceeded (from #1193).** `ingest_approved_async` deletes its admission ticket when the caller is cancelled and the worker thread has not started (`if not started.is_set()`, about line 1365). The slot is granted, and the detached work task is created, before that thread starts. A caller cancelled in between deletes the ticket while the queued review still runs. With a cap of 1 the test shows a second review admitted and two reviews running together. The window is the thread-start latency, so it matters when the executor is busy.
2. **A slot stays held (from #1191).** `_release_cancelled_grant` waits for the in-flight grant with a plain `await grant` (about line 1866). A second cancellation leaves the function and cancels the wait; the store's `try_start` still commits the grant in its thread, and the release never runs. The row stays `running` with no heartbeat. #1188's review accepted this and left it to the lease. Under anyio cancel scopes (Starlette handlers) cancellation is delivered again at every await, so a second cancellation may be the usual case, not the rare one.

## Proposed outcome

- **O1.** A caller of `ingest_approved_async` cancelled after its slot is granted and before its worker thread starts leaves the ticket `running` until the review ends; with a cap of 1 no second review is admitted meanwhile.
- **O2.** A caller of `_durable_admit` cancelled during the grant, and cancelled again while the release waits for that grant, still has its granted slot released as soon as the grant returns: the row is `failed` and `running_count()` is 0.
- **O3.** A caller of `ingest_approved_async` cancelled twice during the grant leaves no ticket row and no running slot.
- **O4.** The existing cancellation behaviour is unchanged: the tests for #1168, #1188 and #1193 pass as they are.

## Affected users and systems

- PFactory backend: `PlanService.ingest_approved_async`, `_durable_admit` and `_release_cancelled_grant`. Callers are the plan-processing and artifact-review routes and the MCP stdio router.
- Every replica that shares the admission cap through the job store.

## Constraints

- No store change (`apps/web-server/server/jobstore/store.py`) and no schema change.
- The #1168 rule stays: a cancelled caller leaves granted work and its lease renewal running until the thread ends.
- The caller still sees `CancelledError`; cleanup never replaces it with another error.
- Tests are deterministic: events and patching, no sleeps as the trigger.
- No deploy, chart or secret change.

## Open questions

None.
