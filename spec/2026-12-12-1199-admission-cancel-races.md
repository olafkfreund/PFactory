---
status: approved
issue: 1199
intent: intent/2026-12-12-1199-admission-cancel-races.md
---

# Spec: a cancelled caller neither exceeds the admission cap nor leaves a slot held

All changes are in `apps/backend/plan/service.py`. The store is not changed.

## Design

### Race 1: decide on "slot granted", not "thread started"

- `_durable_admit` gains a keyword `on_granted: Callable[[], None] | None = None`. It is called once, synchronously, directly after the grant loop ends and before the renewal task and the work task are created. There is no `await` between the grant returning and the call, so a cancellation cannot land in between.
- `ingest_approved_async` passes `on_granted=granted.set`, where `granted` is a new `threading.Event` next to the existing `started`.
- The `except BaseException` block in `ingest_approved_async` becomes two blocks:
  - `except asyncio.CancelledError`: drop the ticket only when `granted` is not set. Once the slot is granted the work task exists and the ticket ends with the worker (`_review`'s `finally`), whether or not its thread has started.
  - `except BaseException`: today's rule, unchanged: drop the ticket when `started` is not set. This still covers a failed insert, a failed grant, and a worker thread that could not be started after the grant.
- A cancellation that lands on the grant wait itself never reaches `on_granted`, so the flag stays unset and the ticket is dropped as today.

### Race 2: the release cannot be interrupted

- In `_durable_admit`'s `except asyncio.CancelledError` branch, the release runs as its own task:
  `release = asyncio.create_task(self._release_cancelled_grant(store, session_id, grant), name=f"release-grant:{session_id}")`. The task is added to `self._detached_runs` (the set that already keeps detached work tasks referenced) and removed by a done callback. The branch then does `await asyncio.shield(release)` and `raise`.
- A second cancellation now interrupts only the caller's wait on the shield. The release task is not the caller's task, so it keeps waiting for the grant and writes the `failed` row when the grant was granted. The grant task is no longer cancelled by the second cancellation either.
- `_release_cancelled_grant` itself is unchanged.

### Ticket drop waits for a pending release

With the release detached, a twice-cancelled `ingest_approved_async` could delete its ticket before the release writes `failed`, and the late `upsert` would create the ticket row again as a stray terminal row. To keep the order "release, then delete":

- `_drop_after_insert` in `ingest_approved_async`, after waiting for the insert, waits for any task in `self._detached_runs` named `release-grant:<job_id>` with `asyncio.wait`, then deletes the ticket.
- `asyncio.wait` does not raise the awaited task's result and passes on a cancellation of the waiter, so this adds no new error path.

### Fallback when a release is still lost: the lease

Checked on `origin/dev` `aaf8f01f` with the store's own SQLite fixture: a granted row left `running` by race 2 holds its slot (a second `try_start` raises `SlotDenied`). `try_start` stamps a lease on the grant and no renewal task exists for it, so the lease lapses after `PFACTORY_PLAN_LEASE_TTL_SECONDS` (default 600 s). The next `try_start` on any replica then reclaims the row as `failed` ("lease expired...") inside its admission transaction and takes the slot. This remains the fallback for what this change cannot cover: a process killed between the grant and the release, and an event loop closed while the detached release is pending. It does not help race 1: there the ticket row is gone, nothing is stuck, and the cap is exceeded for as long as the orphaned review runs.

## Alternatives rejected

- **Set the flag at the start of the work coroutine.** A cancellation requested earlier is delivered at the caller's first suspension, before the work task's first step runs, so the flag would still be unset.
- **Keep only `granted` and drop `started`.** A worker thread that cannot start after the grant (executor shut down) would leave the ticket `running` until the lease lapses; today it is dropped at once.
- **Shield the grant wait inside `_release_cancelled_grant` and loop on `CancelledError`.** The function would have to swallow cancellations of its own task, and the caller would still be held until the grant returns.
- **Skip the release for operation callers and rely on the ticket delete.** Changes #1188's behaviour for every operation caller to fix an ordering that a five-line wait fixes.
- **A dictionary of pending releases keyed by job id.** A second piece of state to keep in step with `_detached_runs`; the task name carries the same information.
- **Leave race 2 to the lease** (the decision in #1188's review). One slot of the cap is lost for up to ten minutes per occurrence, and under Starlette cancellation may be the usual case.

## Risks

- **A raising `on_granted`.** It would fail the admit after the slot is granted. The only caller passes `threading.Event.set`, which does not raise.
- **A release outliving its caller.** The release task can still be pending when the caller has returned. It is referenced by `_detached_runs`, and its only work is one bounded wait and one `upsert`. If the loop closes first, the lease is the fallback.
- **Task-name coupling.** `_drop_after_insert` finds the release by name. Both sides are in one file and O3's test fails if they drift apart.
- **Cap accounting during the wait.** A ticket now stays `running` from the grant to the end of the review even when the caller left before the thread started. That is the intended count: the review does run.
- **Hosts.** No host-specific risk: no deploy, schema or configuration change.

## Verification

- O1: new test `test_cancel_after_grant_before_worker_start_keeps_the_ticket` in `tests/test_admission_cancel_races.py`. It patches `asyncio.to_thread` so the first `_review` waits at an asyncio event (a requested but not yet started thread), cancels the caller, and asserts the ticket is `running`, `running_count()` is 1 and a direct `try_start` for another job raises `SlotDenied`. After the gate opens the ticket is gone and the count is 0. Fails on `origin/dev` (ticket deleted).
- O2: new test `test_second_cancel_while_releasing_the_grant_frees_the_slot`: `try_start` blocks after granting; the caller of `_durable_admit` is cancelled, then cancelled again once it is inside the release; after the grant returns and the detached tasks finish, the row is `failed` and `running_count()` is 0. Fails on `origin/dev` (count 1).
- O3: new test `test_twice_cancelled_artifact_review_leaves_no_ticket`: the same double cancellation through `ingest_approved_async`; afterwards the ticket row is absent and `running_count()` is 0. This one passes on `origin/dev` (the ticket is deleted and nothing writes after it); it guards the new ordering, and the plan records its failure with the ordering lines removed.
- O4: `tests/test_ingest_approved.py`, `tests/test_plan_service_durable_state.py` and `tests/test_jobstore_state.py` pass unchanged; `scripts/ratchet_lint.py` against `origin/dev` says PASSED.
