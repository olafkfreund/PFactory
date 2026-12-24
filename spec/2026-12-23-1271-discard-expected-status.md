---
status: approved
issue: 1271
intent: intent/2026-12-23-1271-discard-expected-status.md
---

# Spec: discard a plan session only when its status is the expected one (#1271)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

**Route** (`apps/web-server/server/routes/plan_pipeline.py`). `DiscardBody` gets
`expected_status: KnownStatus | None = None`. `KnownStatus` is a `Literal` of the ten values
`PlanSession.status` takes: ingested, processing, reviewing, processed, failed, needs_human,
approved, rejected, discarded, emitted. Explicit `null` means the same as absent.

**Service** (`apps/backend/plan/service.py`). `discard` gets `expected_status`. With it:

1. It runs inside `_one_action_at_a_time` as today. `approve` takes the same lock.
2. It also takes `_emit_lock(session_id)` (not live: the thread lock only). `emit` and the
   stage paths do not take the action lock. A running emit gives the existing
   `EmitInProgressError` 409.
3. Inside `_holding_row` it reads the session again and compares the status. A mismatch raises
   `StatusMismatchError` and writes nothing. If it reads `discarded`, it returns the session
   unchanged (another replica got there first). No run, and no other replica's action, can take
   the row while it is held.
4. A write from another replica that still slips in is refused by the store's version check
   (`StaleSessionError`, 409), as today.

Without the field none of 2 or 3 happens.

**Sweep** (same file). `discard_stale_ingested` passes `expected_status="ingested"`. Its
existing handler logs the `StatusMismatchError` and skips the session.

**409 shapes.**

| Reason | `detail` |
|---|---|
| status differs | `{"code": "status_mismatch", "message", "status", "expected_status"}` |
| held by a run or an emit, or changed meanwhile | a string (unchanged) |

**What CFactory must send** (later change): `expected_status` set to the `status` it read from
the session, beside `actor` and `reason`. On `status_mismatch`, read again and keep an
`approved` or `emitted` session. On a string 409, retry. A PFactory without this change answers
422 to the unknown field, so PFactory is deployed first.

## Alternatives rejected

- Check in the route before calling the service: the race stays.
- Forbid discard of `approved` sessions: changes behaviour for existing callers.
- A list of accepted statuses, or an `If-Match` version: more than the caller needs.
- Give `emit` the action lock: it would hold up approve and reject for a whole emit.

## Risks

- With the field, a dry-run emit in the same process also gives the text 409. A retry passes.
- Not changed: discard without the field, and a `process` run in a setup with no job store.

## Verification

- O1: tests for an approve before the discard, an approve between the discard's read and its row
  hold, an emit in progress, and an approve after the sweep's check. A discard by another
  replica before the row hold stays a 200 no-op.
- O2: tests that a discard without the field still discards an approved session and does not
  take the emit lock; existing tests.
- O3: tests that the mismatch detail is an object and the held detail a string.
- O4: tests that `DiscardBody` refuses an unknown value as a literal error and names all ten.
