---
status: draft
issue: 1274
intent: intent/2026-12-25-1274-final-sessions.md
---

# Spec: an emitted or discarded plan session is final (#1274)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

One guard in `apps/backend/plan/service.py`:

- `SessionFinalError(PlanServiceError)` and `_refuse_final(session, what, statuses)`. The message is
  the one edits use today: `session '<id>' is <status>; <what> no longer apply`.
- REST routes and MCP proxies already map `PlanServiceError`, so no REST route changes: process and
  apply-suggestions answer 404, approve, reject and the others 400, as they do for any other
  `PlanServiceError`.

| Action | emitted | discarded |
|---|---|---|
| edit, approve, reject, process | refused | refused |
| waive, re-gate, approve access, emit, emit contract | allowed | refused |
| discard | refused | no-op (unchanged) |
| poll stage | unchanged | returns the session, does nothing |

Concurrency:

- approve, reject, waive, re-gate, access approval and discard check, under the job row hold, the
  session they loaded just before it. emit and emit_contract load it again. A run or an emit that
  holds the row already refuses them. If another replica saved in between, the version check on
  save refuses (#758), so that caller gets the stale-session error, not the final-status one.
- poll stage checks at its start and again after it takes the row, before it changes the status.
- The MCP task-contract tool catches the new error by name, so the caller sees the reason.
- `process_async` checks before it takes a slot, except in a stage setup run, which drops its
  plan quietly as today. `process` checks again after the grant, because an
  emit or a discard may finish while the caller waits. It then writes the session's own status
  back to the row, and `_durable_admit` does not mark that row `failed`.
- The "keep the status of a failed re-run" branch (#862) becomes unreachable and is removed.

Portal: `ApprovalPanel` hides the form, `PlanEditor` disables Re-process and the edit fields, `AnnotationPanel`
disables Apply, `ReadinessPanel` hides Waive for a discarded plan. A line in each panel says why.
`PlanBoard` gives an emitted card no Re-run or Dismiss, also when its gates have failed since.

No automatic caller relies on re-processing a final session: the stage poller skips `discarded` and
`rejected`, the first stage setup drops them (`_dropped`), `github.py` and intake process a session
they just created, and `ingest_approved` returns an existing session without processing it.
CFactory and copilot use the same REST and MCP calls and now get the refusal. There is no retry
or restart path that calls `process` on an old session. There is no separate answers or budget
action.

## Alternatives rejected

- A status check in each route: the MCP and internal callers would miss it.
- A new 409 error: the manager asked for the refusal the edit already gives.
- Refusing waive and re-gate on emitted sessions: a later contract emit would have no way out.
- Adding `discarded` to the frontend `PlanSessionStatus` type: it needs new entries in
  `SessionDetail.tsx`, which #1275 is changing.

## Risks

- A caller that discarded emitted sessions to clear them now gets 400. They are already `done` on
  the board.
- A process with no job store (single-pod development) does not stop a discard or reject that lands
  during a run, an emit or a stage poll's
  provider calls after the row is taken. Deployments with `DATABASE_URL` do.
- The guard keys on the current status only. Not covered: sessions already moved off `emitted` or
  `discarded` by this bug (they keep their issue numbers and can be processed, emitted and deleted),
  and a partial emit (#119), which stays `approved` with real child issues and can be rejected.
  No migration: the changelog tells the operator not to re-run such a session.

## Verification

- O1: `tests/test_plan_final_sessions.py`, approve, reject, process, `process_async`, with and
  without the shared session store; the row and the refusal after the grant.
- O2: the same file, discard of emitted and the five actions on discarded.
- O3: the same file, `test_a_rejected_session_can_be_processed_again`.
- O4: `apps/frontend-web/src/components/planning/__tests__/finalSession.test.tsx`, all five portal components.
