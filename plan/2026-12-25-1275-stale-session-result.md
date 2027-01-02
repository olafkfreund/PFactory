---
status: approved
issue: 1275
tiers:
  1: "standard — async ordering inside one browser store; no server or shared data, and deterministic tests check it"
  2: "light — one changelog line"
reviewers:
  - agy (plan)  # look for a store write that can still reach another session's pane
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-25-1275-stale-session-result.md
  - apps/frontend-web/src/stores/plan-store.ts
  - apps/frontend-web/src/components/planning/SessionDetail.tsx
  - apps/frontend-web/src/components/planning/PlanEditor.tsx
  - apps/frontend-web/src/components/planning/__tests__/planStoreSessionSwitch.test.tsx
  - CHANGELOG.md
dependencies: []
---

# Plan: a late result for one plan session must not touch another (#1275)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

The claim holds on `dev` at `a2cf65bf`. In `plan-store.ts`, `processCurrentSession`,
`applyAcceptedSuggestions`, `approveCurrentSession`, `rejectCurrentSession` and
`emitCurrentSession` write their result to `currentSession` without checking which session is
open. `SessionDetail` returns nothing when the ids differ and reloads only when `sessionId`
changes, so the pane stays blank. Only `actOnSession` checks the id.

The same cause has three more effects. Their failures set `error`, which the other session's
pane shows. A slow `selectSession(A)` that returns after `selectSession(B)` replaces B. The
pane of B shows `actionError` from a card action on A. A panel of A that finishes late calls
`onUpdated`, which reloads whichever plan is open and re-enables B's buttons mid-action. While
A is processing, the store drops a save on B and the editor marks itself saved.

## Proposed outcome

- **O1.** A result or a load for A never replaces B, and the list row of A still updates.
- **O2.** A failure for A never shows in the pane of B. It still shows as the board message.
- **O3.** No busy flag stays set after overlapping actions or a session switch, and a finished
  action on A does not clear B's busy state.
- **O4.** A retried action does not keep the old failure message, and no save is silently
  dropped.

## Design

The store, plus small changes in `SessionDetail` and `PlanEditor`.

- "Open" means `currentSession.session_id` equals the id, the guard `actOnSession` uses.
- `selectSession` drops a different `currentSession` at once, so B's load already counts as a
  switch. The pane then shows the loading spinner, not nothing. A reload of the same session
  keeps it.
- `selectSession` counts its calls (`loadSeq`); only the latest one writes.
- The five actions share two helpers. `applyResult` always updates the list row, and takes the
  pane and clears `sessionLoading` only if the session is open. `applyFailure` sets `error` if
  it is open. If not, it sets `actionError`, prefixed with the plan title, and refreshes the
  list, so the failure is not lost.
- Each of the five actions, when it starts, clears an `actionError` left for its own session.
  Success alone does not, so another action's real failure is not hidden.
- `SessionDetail` passes one `onUpdated` to the panels. It reloads only if the open session
  (read live from the store) is still this `sessionId`.
- `PlanEditor` disables Re-process while `actionBusy` is set.
- A flag left alone by a closed session belongs to the `selectSession` that replaced it.
  `actionBusy` is always cleared by the call that set it.
- New field `actionErrorSessionId`; `SessionDetail` shows `actionError` only for its own id.
  The board shows the
  same field.

Rejected: a separate "requested session id" state (a second source of truth, and the existing
tests set `currentSession` directly); hiding the problem in `SessionDetail` by reloading when
ids differ (errors and flags would still cross over).

Not changed: discard (`actOnSession` writes no `currentSession` there), the live feed (it only
calls `refreshSessions`), ingest (the view follows the new plan), and the emit, approval and
readiness panel files.

Known limit, both older than this change and left for a follow-up (a pending-action marker
per session):

- Approve, reject, emit and apply suggestions are tracked only by `sessionLoading`. Go A, B, A
  while one runs, and A's reload re-enables the buttons, so a second click sends a second
  request.
- In the same path, if the action returns before A's reload, the pane can show the older
  snapshot until Refresh.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no replacement, list row updates | the `keeps B` cases, the late-load case and the processing pane case | pre-merge |
| O2 no error crosses to B | the `does not report the error` cases and the card-action pane case | pre-merge |
| O3 no stuck or cleared flag | the `sessionLoading` and `actionBusy` assertions, the two-actions case and the late-panel case | pre-merge |
| O4 no stale message, no dropped save | the retry case and the disabled Re-process assertion | pre-merge |

## Steps

1. Test first, then code.
   - Add `apps/frontend-web/src/components/planning/__tests__/planStoreSessionSwitch.test.tsx`:
     for process, save, apply suggestions, approve, reject and emit, start on A, open B, then
     succeed or fail; plus late, failed and closed loads, a retry, the board message, a failure
     of the open session, two actions on one session, and three `SessionDetail` cases (one
     through the Approve button). See it fail (21 of 23 on `dev`; the two-actions and
     open-session cases guard behaviour `dev` already has).
   - `apps/frontend-web/src/stores/plan-store.ts`: give the `create` callback a body holding
     `loadSeq`, `applyResult`, `startState`, `applyFailure` and `processedRow`; use them in the five actions;
     keep the existing `throw err` in apply suggestions and approve; `processCurrentSession`
     clears `actionBusy` in `finally`; `actOnSession` also sets `actionErrorSessionId`, and clears it when it starts;
     `selectSession` as in Design; `clearCurrentSession` bumps `loadSeq` and clears
     `sessionLoading`.
   - `SessionDetail.tsx`: derive `actionError` from `actionErrorSessionId === sessionId` and
     use it in the alert; pass `reloadIfOpen` as every panel's `onUpdated`.
   - `PlanEditor.tsx`: Re-process is also disabled when `actionBusy !== null`.
   → verify by the Tests commands.
   Deps: none
   Traps: lint allows 3004 warnings, add none that can be avoided; do not edit the emit or
   approval panel files (#1273, #1274); run with a temporary HOME.
   Skills: none
2. `CHANGELOG.md`: one line under Unreleased, Bug Fixes. No guide or API description
   describes this behaviour.
   → verify by `git diff CHANGELOG.md`.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

None. It reaches users with the next PFactory release.

## Tests

In `apps/frontend-web`, with a temporary `HOME`, after
`npm ci --ignore-scripts --no-audit --no-fund`: `npm run typecheck`, `npm run lint`,
`npm run build` and `npm test` all exit 0.

## Rollback

Revert the commit. No data or schema changes.

## Deviations

## Evidence

- 1 red: `npx vitest run planStoreSessionSwitch` with the new tests on dev's code → 21 failed, 2 passed (the two guard behaviour that dev already has)
- 1: `npm test` in `apps/frontend-web` → 582 passed, 6 skipped
- 1: `npm run typecheck`, `npm run lint`, `npm run build` → exit 0; 2870 lint warnings
- 1: 85561c9e
- 2: CHANGELOG.md
- O1: `npx vitest run planStoreSessionSwitch` → passed as part of `npm test`
- O2: `npx vitest run planStoreSessionSwitch` → passed as part of `npm test`
- O3: `npx vitest run planStoreSessionSwitch` → passed as part of `npm test`
- O4: `npx vitest run planStoreSessionSwitch` → passed as part of `npm test`

## Review triage

Three read-only reviews of the draft and trial patch (not the agy reviews), all taken:

- A late panel of A reloaded B and cleared B's busy state: fixed in `SessionDetail`.
- A failure message survived a successful retry: cleared when an action starts.
- A save on B was dropped while A processed: Re-process is disabled.
- The board message did not name the plan: prefixed with the title.
- Load guards and other new lines had no test: tests added, each checked by removing the line.
- The A, B, A limit was understated: restated under Design, not fixed.

- agy-plan r1: 1 finding
- agy-plan r1 F1 a card action should also reset the session of the earlier error => fixed (apps/frontend-web/src/stores/plan-store.ts)
- agy-diff r1: 1 finding
- agy-diff r1 F1 no test that an action on another plan keeps the message, and a wrong comment => fixed (apps/frontend-web/src/components/planning/__tests__/planStoreSessionSwitch.test.tsx)
