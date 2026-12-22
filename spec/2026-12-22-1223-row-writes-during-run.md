---
status: approved
issue: 1223
intent: intent/2026-12-22-1223-row-writes-during-run.md
---

# Spec: conditional row writes for every writer but the run

## Design

1. `JobStateStore.mirror_unless_running` (#1214) also takes `result`, `error`
   and `holder`, stamps `ended_at` and a failed reason as `upsert` does, and
   first reclaims expired leases (`_reclaim_on`). It writes a `running` row only
   when `admission.started_at == holder`. A status that maps to `running` is
   written ONLY over an existing running row with that stamp: never inserted,
   never over a row that was reclaimed. `heartbeat` takes the same `holder`.
2. The holder is the grant stamp `try_start` returns (already what
   `release_grant` matches). `_durable_admit` puts `(session_id, started_at)` in
   a `ContextVar` around the run; `to_thread` carries it into `process()`.
3. `PlanService._mirror` uses that conditional write, which covers the stage
   machine and every other `_save` caller. The stage machine never holds a row:
   it saves before and after the run it starts. The fallback "failed" write in
   `_durable_admit` uses it too.
4. `approve`, `reject`, `discard` hold the row while they act. They write the
   current status (creates a missing row; refused if running), then call
   `try_start(job_id, capped=False)` and set the `ContextVar` to that stamp, so
   the gate is admission's own lock. While held, `_save` writes the session but
   not the row; leaving the hold reloads the session and writes its status once,
   which releases the row. No run can be granted before that, and an action
   during a run is refused with `EmitInProgressError` (routes: 409). If the body
   raises, the reloaded session (prior, or the other writer's) is what gets
   written back. `notify_completion` runs after the save succeeded. A process
   that dies in between leaves a leased row that expires like any run's.
5. Fail closed for those three: a store error, or `DATABASE_URL` set with a
   shared session store but no job store attached (boot readiness failed),
   answers 409.
6. `approve(_save=False)` holds nothing itself; its caller does. The stage
   poller takes the same hold at both places it approves a plan (the comment
   path and the pending-handoff recovery) and keeps it through the handoff, so
   during a run a poll approves and emits nothing.
7. `process()` called with no grant (`plan/agent_api.py`, no production caller,
   #694) is refused while the row is running; not atomic against a later grant.

## Alternatives rejected

- Cancel then discard: no safe cancel. The pipeline runs in a thread that
  outlives a cancelled caller (#1168).
- A single conditional write as the gate (#1214's shape): a grant can land
  between it and the session save, so a discard completes while a run starts.
- Gate only the four callers in the issue: waive, access approval and emit would
  still free a running row.

## Risks

- A non-holder can no longer end a `running` row. It ends with its run or action,
  or when its lease expires.
- A `running` row with no lease (not created by `try_start`) is treated as held,
  as #1214 does for edits.
- A lease that lapses under a live thread lets a second grant run beside it, as
  since #300. The old thread can no longer move or renew the new grant.
- The action's claim overwrites `admission.started_at` of the last run.
- A handoff is held without heartbeat; it has the 600 s default lease.
- With the job store down, approve, reject and discard answer 409.
- The edit keeps #1214's single-write gate and its narrow window (not in scope).

## Verification

- O1, O2: per action, on the real `JobStateStore`: an action while a run is
  parked, and a `process_async` attempted while an action is parked mid-save.
  One grant, session unchanged. Red before the fix.
- O1 (stage): a poll approving a plan while a run is parked persists no
  approval and emits nothing.
- O3: stage-machine save during a run, superseded run (write and heartbeat),
  holderless and after-reclaim `reviewing` writes, unattached job store, store
  error, lost session CAS (row restored, no event).
- O4: expired-lease row plus each action succeeds; finished plan plus each action
  succeeds and the row carries the right lifecycle state.
