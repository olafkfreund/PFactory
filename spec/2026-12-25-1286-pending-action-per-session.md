---
status: approved
issue: 1286
intent: intent/2026-12-25-1286-pending-action-per-session.md
---

# Spec: Approve and Send cannot be sent twice after switching plans (#1286)

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23.

**Portal (`stores/plan-store.ts`).** A `pending` set of session ids inside the store's closure, next
to `loadSeq`. `startState` adds the id; `applyResult` and `applyFailure` delete it. `selectSession`
ends with `sessionLoading: pending.has(sessionId)` instead of `false`. A failed load does so only
when the plan is already on screen; a plan that never loaded shows its error. If a request for that
session answered while the load ran, the record just read may be older, so `selectSession` reads it
once more and keeps that request's error. A plan opened during that second read is not
overwritten. Every panel already disables on `sessionLoading`, so no component changes, and the
actions need no in-flight guard of their own: a double click sends one request.

`rejectCurrentSession` rethrows, as approve already does. Without that, `ApprovalPanel` treats a
refused reject as done and reloads the plan, and the reload clears the message.

**Server (`PlanService.approve`).** After the "process the plan before approving" check, raise
`ApprovalError` when all of these hold: the status is `approved`; `approval_is_valid` (the hash
still matches the plan); `auth_kind` is not `provider_review`; and it is not a `user` approving over
a non-user approval. The route already maps `ApprovalError` (a `RuntimeError`) to 409. The method
runs under `_one_action_at_a_time`, so of two concurrent calls the second sees the first's save.
Across replicas the store version already answers 409.

**Server (`PlanService.reject`).** After the "process the plan before rejecting" check, raise
`ApprovalError` when the status is already `rejected`. The reject route maps it to 409. An edit
or a new run changes the status, so the plan can be rejected again.

## Alternatives rejected

- Set `actionBusy` in approve, reject and emit: it is global, so a live Send that takes minutes
  would block approving every other plan.
- A busy map in the store state read by each panel: four components change, three of them also
  changed by #1274.
- Answer a repeat approve with 200 and the unchanged session: the issue asks for a refusal.
- A change to emit: it is already refused or idempotent.

## Risks

- A script that approves or rejects twice now gets 409 on the second call.
- The set lives in one browser tab. A reload or a second tab does not know about a running
  request; the server rules cover that.
- A second Apply suggestions is not refused by the server. Read from the code: it can append
  the same text again and run again.
- The approve route saves before it writes the audit row. If that write fails, the retry gets
  409 and the `plan.session.approve` row is missing; the session keeps the approval record.
- A failed Send is still cleared by the reload `EmitPanel` does, because
  `emitCurrentSession` does not rethrow. This is older behaviour and no new Send refusal is
  added. Not part of this issue.
- A request that never answers keeps its plan busy until the page is reloaded.
- A run started with the Run button or from the board uses `actOnSession`, which does not mark
  the pane busy. Approve and Reject stay on during it. Not part of this issue.
- On `dev` without #1274, an emitted plan can still be approved again. #1274's
  `_refuse_final` closes that, so this task must not merge before it.

## Verification

- O1: `pendingActionSessionSwitch.test.tsx`, the four actions, success and failure, and the disabled
  button in `SessionDetail`. Also: a reopen after the answer, a failed first load, a failed reload,
  a kept error, an answer that arrives during the load, and a refused reject that stays on screen.
- O2: `test_plan_approve_once.py`, the approve-approve and reject-reject cases of
  `test_plan_actions_off_loop.py`, and the reject 409 in `test_plan_routes_conflict.py`.
- O3: the reject, changed-plan, stage-machine and signed-in cases of `test_plan_approve_once.py`;
  `test_ingest_approved.py` and the stage tests.
