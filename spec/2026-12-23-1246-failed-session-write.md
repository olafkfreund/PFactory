---
status: approved
issue: 1246
intent: intent/2026-12-23-1246-failed-session-write.md
---

# Spec: a failed write to the shared session store is not reported as success (#1246)

## Design

All in `apps/backend/plan/service.py`, plus one exception handler in the web server.

### The error

A new `SessionStoreError(Exception)` with a `client_message`. It is not a `PlanServiceError` and not
a `RuntimeError`: routes map the first to 400, 404 or 409, and stage polling turns the second into
`needs_human`. One app-level handler in `server/main.py` answers 503 with the message.

### The write

`_upsert_session` returns `False` for any store failure other than a lost compare-and-set. `_save`
decides what that means:

- strict (the default): put the last stored copy back in the cache (a never-stored plan is dropped
  from it) and raise. The job row and the disk mirror are not written.
- `strict=False`: log and go on. Only for a write that a later checked write of the same object
  covers, or one made while another error is already propagating.

A failed write does not move the row version, so the next good write of the same object stores all
of it.

### Every `_save` call site, by what a failure must do

| Class | Call sites | On failure |
|---|---|---|
| A person's action, or a record with no outside effect yet | `ingest_text`, `ingest_bytes`, the two checked writes of `ingest_approved`, `update_plan`, `process` (result), `_review_existing_epic`, `record_downstream`, `_refresh_readiness`, `approve`, `waive`, `reject`, `discard`, `approve_access` | raise; nothing is written |
| A record that must exist before an outside effect | first `stage_state` of bootstrap, `record_pending_head`, `record_stage_head`, the `handoff_pending` and `advance_pending` saves, the `needs_human`, closed-PR, moved-head, refused-comment and approved-spec saves of the poller, the `sent` record in `_emit_contract`, emit of a dry run or with no epic, a contract result that created no task | raise; the effect is not started |
| A record of what already exists outside | final save of bootstrap (draft PR), of a stage advance and a head recovery (push), of a live emit (issues), of `_emit_contract` and `_finish_stage_handoff` (task created, or outcome unknown) | `_save_after_effect`: retry twice (0.2 s, 0.5 s), then raise and name what exists |
| Covered by a later write | emit progress per issue (#725), the publication timestamps of bootstrap and advance | `strict=False` |
| Another error is already propagating | `process` failed mark, `ingest_approved` failed mark, `_ending_failed_setup` | `strict=False`; the first error stays |

`_import_sessions_into_store` and the lazy insert in `_emit_lock` call the store directly and stay
as they are (best effort at boot; fail closed before an emit).

### Cases that need more than the flag

- **Ingest.** `_store` no longer saves; its three callers save the finished object. A failed
  `ingest_text` or `ingest_bytes` leaves no row, no job row and no cached plan.
- **Approved ingest** keeps its record from before the review (the trace of a killed worker, held by
  `test_killed_worker_leaves_a_claim_that_blocks_until_it_expires`). If only the write after the
  review is lost, that row stays `ingested` with no review, a retry makes a new plan (`find` skips
  the old one), and `discard_stale_ingested` takes the old one later.
- **Disk copy.** A refused write also drops a cached copy that was only read from the disk mirror
  (no store version). `get` drops such a copy anyway once the store answers and has no row, and the
  file on disk is not rewritten.
- **`record_downstream`** loses its read-back: the strict write raises.
- **A retry that succeeds** puts the saved object back in the cache.
- **Edit** writes the job row first (#1209). The undo that already runs for `StaleSessionError` also
  runs for `SessionStoreError`.
- **`process` and `ingest_approved`** re-raise `SessionStoreError` before their `except` that marks
  the plan `failed`. The stored plan keeps its earlier status. With `process_async` and a job store,
  `_durable_admit` still ends the job row as `failed` with "process() raised: the plan could not be
  saved; retry": the run did fail, and the slot is freed. This is the run's end, not a plan change.
- **Live emit** goes on to the end. The final error names the epic, the child numbers and the repo.
- **Handoff** still syncs the label and comments, then raises with the task id.
- **`discard_stale_ingested`** logs and skips the session, as for its other per-session errors.
- **Stage poller** needs no change: it already catches any `Exception` per session.
- Without a shared session store `_upsert_session` returns `True`, so nothing changes.

## Alternatives rejected

- Raise on every failed write: a live emit would stop half way and lose issue numbers (#1234).
- Keep the numbers in a new table or in the job row for replay: same database, much more code.
  Decided by the manager under the owner's delegation of 2026-12-23.
- Rely on the disk mirror: reads ignore it when a session store exists.
- Read back after each write (as `record_downstream` does): one more round trip everywhere, and the
  write already tells us.

## Risks

- A short database outage can leave an approved ingest's first `ingested` row behind (above).
- A short database outage now shows users a 503 where they saw success. That is the point.
- After a final failure the numbers are only in the error and the error log. Repeating a live emit
  then can create the same issues again. The message says to check first.
- A handoff whose record cannot be written stays `handoff_pending`, so the poller sends it again on
  a later tick. The same happens today. Whether AIFactory drops the repeat was not checked.
- A write that committed although the client saw an error makes the retry answer
  `StaleSessionError`; `_save_after_effect` logs what was made. Rare.
- The retries block their thread for up to 0.7 s.
- How the UI shows the 503 text was not checked.

## Verification

New file `tests/test_plan_session_store_failure.py`, with a `FakeSessionStore` whose writes fail on
demand. It failed on the old code and passes with the design applied to a trial copy. Two existing
tests assert that a store error is swallowed (`test_plan_stale_write.py`, `test_plan_service.py`);
they change to expect `SessionStoreError`.

- O1: the ingest, approve, process and approved-ingest tests, and the 503 handler test.
- O2: the live emit, last-write blip, retried-cache, stage push and handoff tests.
- O3: the live emit, stage setup, stage push, contract emit and handoff tests assert the names in
  the message.
- O4: the refused edit and refused approve tests with a job store.
- O5: the existing suite, which mostly runs without a session store.
