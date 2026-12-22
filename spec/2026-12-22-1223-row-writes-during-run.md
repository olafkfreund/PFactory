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
   `admission.started_at == holder`.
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
   row is `running` (after `reclaim_expired`); (b) do the work on a deep copy, so
   a validation error changes nothing; (c) gate with the conditional write of the
   new status, atomically; (d) only then apply to the session, notify and save
   without writing the row again; a lost session CAS undoes the row write with
   `only_over`, as the edit does. Routes map the error to 409.
5. `approve(_save=False)` (stage poller's in-memory approval) writes nothing and
   keeps its behaviour; its later `_save` is covered by (3).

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
- `process()` called without admission (`plan/agent_api.py`) no longer moves a
  row another run holds. That is the intended rule.
- The job store being unreachable stays best-effort: the action is saved to the
  session and the row is left as it was (no second grant).

## Verification

- O1, O2: per action, a forced interleaving on the real `JobStateStore`:
  second `process_async` is refused; session unchanged. Red before the fix.
- O3: same shape for a stage-machine style save and a superseded run.
- O4: expired-lease row plus each action succeeds; finished plan plus each action
  succeeds and the row carries the right lifecycle state.
