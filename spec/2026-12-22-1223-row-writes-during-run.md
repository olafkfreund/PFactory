---
status: draft
issue: 1223
intent: intent/2026-12-22-1223-row-writes-during-run.md
---

# Spec: conditional row writes for every writer but the run

## Design

1. One rule, in the store. `JobStateStore.mirror_unless_running` (#1214) also
   takes `result`, `error` and `holder`, stamps `ended_at` for a terminal status
   as `upsert` does, and first reclaims expired leases (`_reclaim_on`), so a dead
   owner's row is not "held". It writes a `running` row only when
   `admission.started_at == holder`, and without a holder it never writes a
   status that maps to `running` (only `try_start` creates a running row, so
   there is no leaseless, ownerless one). `heartbeat` takes the same `holder`, so
   a superseded run cannot keep the newer grant's lease alive.
2. The holder is the grant stamp. `try_start` returns `admission.started_at`
   (already what `release_grant` matches). `_durable_admit` puts
   `(session_id, started_at)` in a `ContextVar` around the run; `to_thread`
   carries it into `process()`. A run whose lease lapsed and was re-granted
   holds a different stamp and cannot move the newer run's row.
3. `PlanService._mirror` uses that conditional write. This covers the stage
   machine and every other `_save` caller (waive, access approval, emit). The
   stage machine never holds a row of its own: it saves before and after the
   run it starts, so its writes never move a `running` row. The fallback
   "failed" write in `_durable_admit` uses the same conditional write.
4. `approve`, `reject`, `discard`: (a) refuse with `EmitInProgressError` when the
   row is `running` (after `reclaim_expired`), or when a configured store cannot
   be read or written (fail closed: nothing shows that no run holds it); (b) do the work on a deep copy, so
   a validation error changes nothing; (c) gate with the conditional write of the
   new status, atomically; (d) only then apply to the session and save
   without writing the row again, and notify only after that save succeeded; a lost session CAS undoes the row write with
   `only_over`, as the edit does. Routes map the error to 409.
5. `approve(_save=False)` (stage poller's in-memory approval) writes nothing and
   keeps its behaviour; its later `_save` is covered by (3).
6. `process()` called by a caller that holds no grant (`plan/agent_api.py`)
   is refused while the row is running. Not atomic against a later grant: that
   path has no production caller (the MCP tools go over HTTP, #694).

## Alternatives rejected

- Cancel then discard: there is no safe cancel. The pipeline runs in a thread
  that outlives a cancelled caller (#1168).
- Gate only the four callers in the issue: leaves waive, access approval and emit
  able to free a running row.
- Refuse stage polls during a run with 409: not needed for the row; the session
  compare-and-set already stops one side overwriting the other.

## Risks

- A non-run writer can no longer end a `running` row. Exit paths: the run ends,
  or its lease expires (both `try_start` and this write reclaim it).
- A `running` row with no lease (not created by `try_start`) is treated as held,
  as #1214 already does for edits.
- With the job store unreachable, approve, reject and discard answer 409; the
  edit and other saves stay best-effort as before.
- A lease that lapses under a live worker (event loop starved past the TTL) lets
  a second grant run beside it, as since #300. This change only stops the old
  run moving or renewing the new grant; it does not stop its thread.

## Verification

- O1, O2: per action, a forced interleaving on the real `JobStateStore`:
  second `process_async` is refused; session unchanged. Red before the fix.
- O3: same shape for a stage-machine save, a superseded run (write and
  heartbeat), a holderless `reviewing` save, a grant landing between the early
  check and the gate, a store failure, and a lost session CAS (no event).
- O4: expired-lease row plus each action succeeds; finished plan plus each action
  succeeds and the row carries the right lifecycle state.
