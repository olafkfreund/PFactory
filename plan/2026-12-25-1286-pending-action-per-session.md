---
status: approved
issue: 1286
spec: spec/2026-12-25-1286-pending-action-per-session.md
tiers:
  1: "heavy — the human approval gate, and two requests for one plan"
  2: "standard — local store logic with a new test"
  3: "light — documentation"
reviewers:
  - agy (plan)  # look for a real flow that approves an approved plan and is now refused
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-25-1286-pending-action-per-session.md
  - spec/2026-12-25-1286-pending-action-per-session.md
  - plan/2026-12-25-1286-pending-action-per-session.md
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_plan_approve_once.py
  - tests/test_plan_actions_off_loop.py
  - tests/test_plan_routes_conflict.py
  - apps/frontend-web/src/stores/plan-store.ts
  - apps/frontend-web/src/components/planning/__tests__/pendingActionSessionSwitch.test.tsx
  - guides/agent-handoff.md
  - CHANGELOG.md
dependencies:
  - "#1274 merges first"
---

# Plan: Approve and Send cannot be sent twice after switching plans (#1286)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Why this shape

- Portal: `selectSession` clears the one `sessionLoading` flag, so a running Approve, Reject,
  Apply or Send is forgotten. The store remembers the ids of running requests and
  `selectSession` restores the flag. No component changes.
  `rejectCurrentSession` also rethrows, as approve does: otherwise `ApprovalPanel` reloads the
  plan and the new 409 is cleared before the user reads it.
- Server: a second Send is already refused (`_emit_lock`, 409) or returns the stored record.
  A second Approve or Reject is accepted and overwrites the first record. Only those two are
  added. A second Apply suggestions is left out (see the spec's Risks).

## Order with #1274

#1274 merges first. It is a hard prerequisite: only its `_refuse_final` refuses a second
approve of an emitted plan. Rebase on it, then apply the change. Tried on its worktree head: `git apply -C1`
applies everything except `CHANGELOG.md` (the `reject` hunk needs the reduced context); add that
bullet by hand above the existing ones. In
`approve`, #1274's `_refuse_final(session, "approvals")` stays first and the new check comes
after "process the plan before approving". In `reject`, its `_refuse_final(session,
"rejections")` also stays first. #1274 changes `PlanEditor.tsx`; this task does not.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 reopened plan stays busy | `pendingActionSessionSwitch.test.tsx` | pre-merge |
| O2 second approve refused, record kept | `test_plan_approve_once.py`, approve-approve case | pre-merge |
| O2 second reject refused, no second event | `test_plan_approve_once.py`, reject-reject case, route 409 | pre-merge |
| O3 needed approvals still work | reject, changed-plan, stage-machine and signed-in cases, `test_ingest_approved.py`, `test_issue_stage_machine.py` | pre-merge |

## Steps

1. Server, test first.
   - New `tests/test_plan_approve_once.py`: second approve raises `ApprovalError` naming the
     first approver and leaves `human_approval` unchanged; approve after reject works; a `user`
     approval over an `unknown` one works, and a second `user` approval is refused. Also: a
     `provider_review` approval goes through again; approve works after the plan changed; a
     second reject is refused, keeps the record and publishes no event.
   - `tests/test_plan_actions_off_loop.py`, `test_actions_on_one_plan_run_one_at_a_time`: for
     `approve-approve` expect exactly one "already approved" error. Add a `reject-reject`
     pair: one "already rejected" error and one completion event.
   - `tests/test_plan_routes_conflict.py`: a reject that raises `ApprovalError` answers 409.
   - `apps/backend/plan/service.py`: import `ApprovalError` from `plan.review.approval`. In
     `PlanService.approve`, before `_refresh_readiness`:

     ```python
     # A repeat would overwrite who approved and when (#1286). Two go
     # through: the stage machine re-applying a PR approval, and a
     # signed-in user approving after a token approval, which emit needs.
     given = session.review.human_approval
     if (
         session.status == "approved"
         and auth_kind != "provider_review"
         and not (auth_kind == "user" and given.auth_kind != "user")
         and approval_is_valid(session.review, session.plan)
     ):
         raise ApprovalError(f"this plan is already approved by {given.approved_by}")
     ```

     Traps: the local name is `approval_is_valid`, not `is_valid`. `test_ingest_approved.py`
     approves with a token and then as a user; that must stay allowed. The approve route already answers 409.
   - In `PlanService.reject`, after the review check:

     ```python
     # A repeat would overwrite who rejected and publish the event again (#1286).
     if session.status == "rejected":
         who = session.review.human_approval.approved_by
         raise ApprovalError(f"this plan is already rejected by {who}")
     ```

   - `plan_pipeline.py`: import `ApprovalError`; the reject route maps it to 409.
2. Portal, test first.
   - New `pendingActionSessionSwitch.test.tsx` (16 cases). Among them: a first load that fails
     shows its error and is not loading, also after the request answers; a failed reload of the
     open plan stays busy until the answer; a reload keeps the failure of the request it waited for; another plan opened during the second
     read is not overwritten.
     Through `SessionDetail`: a reject answered 409 stays on screen.
   - `plan-store.ts`: in `rejectCurrentSession`, `throw err;` after `applyFailure` (its only UI
     caller, `ApprovalPanel.handleReject`, already catches it).
   - `plan-store.ts`: `const pending = new Set<string>();` above `applyResult`;
     `pending.delete` as the first line of `applyResult` and `applyFailure`; `startState` adds the
     id. `selectSession` ends with `sessionLoading: pending.has(sessionId)` on success and
     `get().currentSession !== null && pending.has(sessionId)` on a failed load (a plan that
     never loaded must show its error, not a spinner). If the id was pending when the load
     started and is not when it answers, call `getSession` once more. Do not call
     `selectSession` again: that clears the request's error. Check `seq !== loadSeq` after the
     last `await`, so a plan opened during the second read stays (the `catch` already checks it).
   - No in-flight guard in the four actions: each is called only from a button disabled on
     `sessionLoading`, and React applies a click's update before the next click. A guard that
     returns early would also tell the panel the request succeeded.
3. Documentation: one paragraph in `guides/agent-handoff.md` after the `$PF` line under the
   curl example, and one bullet under `## Unreleased` / `### Bug Fixes` in `CHANGELOG.md`. The
   OpenAPI shape does not change.

## Tests

- `cd apps/frontend-web && npx vitest run src/components/planning`, `npx tsc --noEmit -p .` and
  `npm run lint` (blocking in CI)
- `pytest tests/test_plan_approve_once.py tests/test_plan_actions_off_loop.py
  tests/test_ingest_approved.py tests/test_plan_service.py tests/test_review_approval.py
  tests/test_plan_routes_conflict.py tests/test_issue_stage_machine.py
  tests/test_plan_completion.py` with a temporary HOME.

## Rollback

Revert the merge commit. No stored data changes shape.

## Deviations

- Two of the new tests assumed one process without a database: CI's PostgreSQL run
  gives a fresh copy from `get()` and has sign-in on. The approve test now saves
  the changed plan (it fails the old way on a throwaway PostgreSQL). The reject
  test now replaces the access check like the other route tests: with sign-in on,
  that check called the fake service. Both files pass (43), also with sign-in on.

## Evidence

- 1 red: `pytest tests/test_plan_approve_once.py tests/test_plan_actions_off_loop.py tests/test_plan_routes_conflict.py` on dev → 8 failed, 65 passed
- 1: `pytest tests/test_plan_approve_once.py tests/test_plan_actions_off_loop.py tests/test_plan_routes_conflict.py` → 73 passed
- 1: `pytest -n 4` on every test file that names the plan service or an approval → 1857 passed, 43 skipped, 1 xpassed
- 2 red: `npx vitest run pendingActionSessionSwitch.test.tsx` with the old store → 13 failed, 3 passed
- 2: `npm test`, `npm run typecheck`, `npm run lint` and `npm run build` in apps/frontend-web → 51 files passed, 0 errors
- 3: guides/agent-handoff.md
- O1: `npx vitest run pendingActionSessionSwitch.test.tsx` → 16 passed
- O2: `pytest tests/test_plan_approve_once.py` → passed within the 73
- O3: `pytest tests/test_ingest_approved.py tests/test_issue_stage_machine.py` → passed within the 1857

## Review triage

- agy-plan r1: 2 findings
- agy-plan r1 F1 no in-flight guard on approve, reject, emit and apply => rejected: not reachable. The only callers are button clicks in ApprovalPanel, EmitPanel and AnnotationPanel, each disabled on sessionLoading, which the fix keeps true after switching plans. React 19 applies a click's update before the next click: the reviser's temporary test double-clicked Approve and one request was sent. An early-return guard would also make the panel treat the ignored call as a success. The reason is written in the plan and spec.
- agy-plan r1 F2 plan does not say to check seq again after the second read => fixed (plan/2026-12-25-1286-pending-action-per-session.md step 2 and the spec design; the code already checked it; a case in apps/frontend-web/src/components/planning/__tests__/pendingActionSessionSwitch.test.tsx fails when the check is removed)
- agy-diff r1: 0 findings
