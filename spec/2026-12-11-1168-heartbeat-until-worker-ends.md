---
status: approved
issue: 1168
intent: intent/2026-12-11-1168-heartbeat-until-worker-ends.md
---

# Spec: the lease heartbeat lives until the worker thread ends

## Design

In `_durable_admit` (`apps/backend/plan/service.py`, about lines 1798-1880), move everything after the slot grant (the `to_thread` work, the `emitted` upsert for an `operation`, and the `except Exception` block that marks the row `failed`) into one inner coroutine `_run()`. Start it as a task (`work = asyncio.ensure_future(_run())`) and stop the renewal from the task's done-callback (`work.add_done_callback(lambda _t: renew.cancel())`). The caller awaits `asyncio.shield(work)`, so cancelling the caller does not cancel `work`; the work task runs to its end, writes its terminal bookkeeping, then the callback stops the renewal. Keep a strong reference to the running task in a set on the service (`self._detached_runs`, discarded in a done-callback), so a task left behind by a cancelled caller is not garbage-collected. If `work` finishes with an exception after its caller is gone, retrieve it in the done-callback so asyncio does not log "exception was never retrieved".

The `finally: renew.cancel()` is removed; renewal ends only through the done-callback.

## Alternatives rejected

- Cancel the worker thread: Python threads cannot be cancelled, and the pipeline has no cooperative stop.
- Release the lease on cancel: the thread is still writing; releasing would let a second run start, which is the bug.
- Move renewal into the worker thread: the store's sync API drives its own loop, and the thread is busy running the pipeline.

## Risks

- A cancelled request now leaves a task running until the thread ends. That was already true of the thread; the task only adds renewal and bookkeeping.
- On event-loop shutdown, the pending task is cancelled by the loop; the lease then lapses by TTL, as for a killed pod (#300). Acceptable.

## Verification

- O1: async test: a blocking operation (threading.Event) under a fake store, cancel the caller, check `store.heartbeats` keeps growing while the thread runs and stops after it is released.
- O2: the same test asserts `CancelledError` reaches the caller before the thread ends; existing `tests/test_plan_service_durable_state.py` and `tests/test_ingest_approved.py` pass unchanged.
- O3: after release, the fake store holds `service_status="emitted"` for an operation; a variant where the operation raises holds `failed`.
