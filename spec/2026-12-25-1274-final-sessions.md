---
status: approved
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
- poll stage checks at its start. A discard can land during its provider calls, so it checks
  again after it takes the row, before every post outside and every store: the five places that
  take the row, both stage pushes, and the contract POST (`on_signed`). A discarded plan is
  returned as stored. A spec revision's run that refuses a just-discarded plan is caught, and
  the stored session is returned. The check reads the stored status only. It does not reload the session, so a
  save over another replica's change is still refused (#758).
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
- A process with no job store (single-pod development) does not close every race between a
  discard and work in flight. Deployments with `DATABASE_URL` do.
- Not repaired: sessions already moved off `emitted` or `discarded` by this bug, and partial emits
  (#119). No migration. The changelog says so.

## Verification

- O1: `tests/test_plan_final_sessions.py`, approve, reject, process, `process_async`, with and
  without the shared session store; the row, the refusal after the grant, no completion event, and
  the REST codes. MCP proxies the same route functions.
- O2: the same file, discard of emitted, the five actions on discarded, and a discard during a
  stage poll (at each guard: the row holds, both stage pushes, the revision run, the contract
  POST).
- O3: the same file, `test_a_rejected_session_can_be_processed_again`.
- O4: `apps/frontend-web/src/components/planning/__tests__/finalSession.test.tsx`, all five portal components.
