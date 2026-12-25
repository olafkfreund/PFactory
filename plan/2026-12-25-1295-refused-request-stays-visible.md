---
status: approved
issue: 1295
tiers:
  1: "standard — a small change in error flow in the plan store and its callers, with page regression tests"
reviewers:
  - agy (plan)    # independent read of the design
  - agy (diff)    # a provider other than the one that implements
files:
  - plan/2026-12-25-1295-refused-request-stays-visible.md
  - apps/frontend-web/src/stores/plan-store.ts
  - apps/frontend-web/src/components/planning/PlanBoard.tsx
  - apps/frontend-web/src/components/planning/PlanUploadForm.tsx
  - apps/frontend-web/src/components/planning/ReadinessPanel.tsx
  - apps/frontend-web/src/components/planning/PlanEditor.tsx
  - apps/frontend-web/src/components/planning/AnnotationPanel.tsx
  - apps/frontend-web/src/components/planning/__tests__/refusedAction.test.tsx
  - apps/frontend-web/src/components/planning/__tests__/planStoreSessionSwitch.test.tsx
  - apps/frontend-web/src/components/planning/__tests__/pendingActionSessionSwitch.test.tsx
  - apps/frontend-web/src/components/planning/__tests__/plan-store.test.ts
  - CHANGELOG.md
dependencies: []
---

# Plan: a refused request stays on the page (#1295)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

The issue is true. The server's reason is shown, then removed at once.

1. `emitCurrentSession` and `processCurrentSession` in `stores/plan-store.ts`
   catch the failure, set `error` and return normally.
2. So `EmitPanel` and `PlanEditor` treat it as a success. Their `catch` never runs.
3. They call `onUpdated`, which is `reloadIfOpen` in `SessionDetail.tsx`.
4. The reload calls `selectSession`, which sets `error: null`.

On the real planning page there are more faults of the same kind:

- `PlanningView` passes `store.error` to `PlanBoard`, which then shows the error
  and a Retry button instead of the board, including the open plan. Approve has
  this on dev today.
- A refused new plan (the New plan dialog) sets `loading` and `error`. An open
  plan is unmounted, the typed edit and the reason are lost. With no plan open,
  the board is replaced by the error.
- A refused Process button (`actOnSession`) and a refused waiver
  (`ReadinessPanel`) leave the open plan as it was before the server changed it.

The person sees nothing. `PlanEditor` also runs `setDirty(false)`, so the
"unsaved changes" mark goes away and the edit looks saved.

Reject had the first fault. #1286, now in `dev`, fixed it. Approve already throws.

Checked and fine, so not changed:

- The upload category picker ignores a failed load on purpose: nothing is saved
  or sent.
- `ProvidersPanel`, `RegistryPanel`, `TemplatesPanel`: each shows its own error.
  They do not act on the open plan.
- `refreshSessions` stays quiet on purpose (background poll).
- `EnrichmentPanel`'s `catch` only formats a value.

## Proposed outcome

- **O1.** A refused or failed emit keeps the server's reason on the page.
- **O2.** A refused or failed re-process keeps the reason. The typed edit stays
  marked unsaved. It stays marked until the editor remounts or the person
  discards, even if the server saved the edit before it refused.
- **O3.** A refused reject keeps the reason (from #1286; the test keeps it so).
- **O4.** No refused request on a plan, and no refused new plan, replaces the
  planning page or the open plan. A new plan that is refused keeps its reason in
  the dialog and leaves the typed edit alone.
- **O5.** After a refusal the open plan and its board row are as the server now
  has them.

## Design

One path in `stores/plan-store.ts` handles every refusal.

1. `emitCurrentSession` and `processCurrentSession` rethrow, as approve and apply
   suggestions already do. `onUpdated` and `setDirty(false)` are after the
   `await`, so they are skipped.
2. `refused(sessionId, err)` puts the reason in `actionError` with
   `actionErrorSessionId`, never in `error`. The open plan and the board already
   show `actionError`. It survives the plan being closed or remounted. This
   matters because a saved edit sets the plan to `ingested`, which moves its card
   to another column and remounts the plan. `error` is cleared by that remount.
   The store keeps the bare reason. `PlanBoard` puts the plan's title in front
   when it is shown and that plan is not the open one. A new action or waiver
   clears the reason of its own session, and a reason with no session (a refused
   new plan). It keeps another session's reason, as #1286 does.
3. `refused` then calls `reread(sessionId)` and `refreshSessions()`. The server
   can change a plan before it refuses (`POST /process` saves the edit and drops
   the review, then may answer 409 or 500).
4. `reread` reads the open plan and sets `currentSession`. It takes a number from
   `loadSeq`, so the newest load wins: a newer re-read or selection drops it. It
   is also dropped if another writer set `currentSession` meanwhile. A failed
   read is ignored.
5. `applyFailure` (process, apply suggestions, approve, reject, emit) uses
   `refused`. `actOnSession` (board and header buttons) keeps its own message and
   calls `reread`. A new store action `waiveSessionChecks` calls `refused`, and
   `ReadinessPanel` uses it.
6. A refused new plan sets `actionError` with no session id and leaves `error`
   alone. `PlanUploadForm` shows the message that has no session id. It is also on
   the board, so it is not lost if the dialog was closed while the request ran.
7. `PlanBoard` shows its loading state only while no plan is open, or before the
   first list load. So a new plan does not unmount the open one.

Rejected:

- Keeping the reason in `error` and patching the board and the plan view. The
  reason is still lost when the card changes column.
- Clearing nothing in `selectSession`. The reload would still run after a
  failure, and `PlanEditor` would still drop the unsaved mark.
- A check of the store's error in each panel. It adds code in every caller.

Risks:

- `PlanEditor` and `AnnotationPanel` no longer repeat the reason next to their
  button. It is in the plan's banner.
- On the board view the reason shows twice or three times (board, banner,
  panel), as it does today for approve.
- There is one message slot, and a later refusal replaces it.
- A plan's reason stays on the board, under its title, after the person opens or
  acts on another plan. It goes with the next action on that plan, a board
  button, or a new refusal. #1286 keeps it so for a closed plan; this now holds
  for a plan that was open when refused. `dev` cleared that one on the next
  action or selection.
- A refused new plan's reason stays until the next action or waiver.
- When the card moves column the plan remounts: the tab resets, and the editor
  shows the saved text.
- One or two more GETs after a refused action.
- The only callers of emit and process are `EmitPanel`, `PlanEditor` and tests.
  Both panels catch.

## Done when

All in `refusedAction.test.tsx` unless named.

| Outcome | Proven by | When |
|---|---|---|
| O1 | "emit keeps the reason" | pre-merge |
| O2 | "re-process keeps the reason and the edit stays unsaved" | pre-merge |
| O3 | "reject keeps the reason" | pre-merge |
| O4 open plan | "the planning page keeps the open plan and the typed edit" | pre-merge |
| O4 closing | "closing the plan ... keeps the board" (two cases; the board names the plan) | pre-merge |
| One slot | `planStoreSessionSwitch.test.tsx`: "a later action clears the reason of a refused new plan", "keeps the reason of another plan until that plan is acted on" | pre-merge |
| O4 new plan | "a refused new plan keeps its reason and the open plan", "... leaves the board in place" | pre-merge |
| O5 saved edit | "shows what the server saved before it refused", "keeps the reason when the saved edit moves the card to another column" | pre-merge |
| O5 other actions | "a refused Process button re-reads the open plan", "a refused waiver re-reads the plan" | pre-merge |
| O5 order | `planStoreSessionSwitch.test.tsx`: "a late re-read of the failed plan A does not replace B", "of two re-reads of A, the newer one wins" | pre-merge |

## Steps

1. The branch holds `origin/dev`, which has #1286.
   - `stores/plan-store.ts`: rethrow in process and emit; add `reread`,
     `refused`, the ingest refusal path and `waiveSessionChecks`; call `reread`
     in `actOnSession` (Design 1-6).
   - `components/planning/ReadinessPanel.tsx`: call `waiveSessionChecks`.
   - `components/planning/PlanUploadForm.tsx`: take the error from `actionError`
     when `actionErrorSessionId` is null.
   - `components/planning/PlanBoard.tsx`: `loading &&
     !(selectedId && sessionsLoaded)`, and the title in front of the reason of a
     plan that is not open.
   - `PlanEditor.tsx`, `AnnotationPanel.tsx`: correct the comment in `catch`.
   - Add `__tests__/refusedAction.test.tsx`.
   - Existing tests that read the refusal from `error` read `actionError`
     (`planStoreSessionSwitch`, `pendingActionSessionSwitch`, `plan-store`). Two
     also expect the rethrow. One no longer expects the title in the store. Add
     the two re-read order tests and the refused-new-plan clearing test.
   - `CHANGELOG.md`, Unreleased, Bug Fixes: one entry for #1295.
   → verify by `npx vitest run src/components/planning` in `apps/frontend-web`
   Deps: none (#1286 is merged)
   Traps: new tests add no lint warnings. Never `npm ci` through a symlinked
   `node_modules`.
   Skills: none

## Tests

`npx vitest run src/components/planning` in `apps/frontend-web`: all pass. With
`dev`'s code and these tests, 18 fail: the refusal tests above and the existing
tests moved to `actionError` or the rethrow. Apply suggestions, approve, reject
and upload pass there; they are guards.

## Rollback

Revert the commit.

## Deviations

## Evidence

- 1 red: `npx vitest run src/components/planning` with dev's page → 19 failed, 136 passed
- 1: `npx vitest run` → 627 passed, 6 skipped; typecheck, lint (0 errors) and build pass
- 1: 47877f17
- O1: `npx vitest run src/components/planning` → passed
- O2: `npx vitest run src/components/planning` → passed
- O3: `npx vitest run src/components/planning` → passed
- O4: `npx vitest run src/components/planning` → passed
- O5: `npx vitest run src/components/planning` → passed

## Review triage

- agy-plan r1: 5 findings
- agy-plan r1 F1 [blocker] refused new plan loses its reason or blanks the board => fixed (apps/frontend-web/src/stores/plan-store.ts ingestRefused; PlanUploadForm.tsx; PlanBoard.tsx loading condition; two page tests in refusedAction.test.tsx failed on the tried fix first)
- agy-plan r1 F2 [blocker] refused board or header action leaves the open plan stale => fixed (apps/frontend-web/src/stores/plan-store.ts actOnSession calls reread; test 'a refused Process button re-reads the open plan')
- agy-plan r1 F3 board row stays old after a refusal on the open plan => fixed (apps/frontend-web/src/stores/plan-store.ts refused calls refreshSessions; the reason moved from error to actionError, because a page test showed it vanishes when the re-read row moves the card to another column)
- agy-plan r1 F4 refused waiver does not re-read the plan => fixed (apps/frontend-web/src/stores/plan-store.ts waiveSessionChecks; ReadinessPanel.tsx; test 'a refused waiver re-reads the plan')
- agy-plan r1 F5 re-read race and two tests that could pass on dev => fixed (apps/frontend-web/src/stores/plan-store.ts reread takes a loadSeq number; planStoreSessionSwitch.test.tsx asserts the GET was issued and 'of two re-reads of A, the newer one wins'; the server-saved test asserts the reason and the unsaved mark, and fails on dev)
- agy-diff r1: 2 findings
- agy-diff r1 F1 [blocker] the test for clearing a refused new plan's reason passes on the old code => fixed (apps/frontend-web/src/components/planning/__tests__/planStoreSessionSwitch.test.tsx)
- agy-diff r1 F2 the server-saved test does not check the unsaved mark => fixed (apps/frontend-web/src/components/planning/__tests__/refusedAction.test.tsx)
