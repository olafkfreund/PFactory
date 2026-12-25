---
status: draft
issue: 1295
tiers:
  1: "standard — a small change in error flow in the plan store and board, with page regression tests"
reviewers:
  - agy (plan)    # independent read of the design
  - agy (diff)    # a provider other than the one that implements
files:
  - plan/2026-12-25-1295-refused-request-stays-visible.md
  - apps/frontend-web/src/stores/plan-store.ts
  - apps/frontend-web/src/components/planning/PlanBoard.tsx
  - apps/frontend-web/src/components/planning/SessionDetail.tsx
  - apps/frontend-web/src/components/planning/__tests__/refusedAction.test.tsx
  - apps/frontend-web/src/components/planning/__tests__/planStoreSessionSwitch.test.tsx
  - CHANGELOG.md
dependencies: []
---

# Plan: a refused Send or Re-process stays on the page (#1295)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

The issue is true. The server's reason is shown, then removed at once.

1. `emitCurrentSession` and `processCurrentSession` in `stores/plan-store.ts`
   catch the failure, set `error` and return normally.
2. So `EmitPanel` and `PlanEditor` treat it as a success. Their `catch` never runs.
3. They call `onUpdated`, which is `reloadIfOpen` in `SessionDetail.tsx`.
4. The reload calls `selectSession`, which sets `error: null`.

On the real planning page there is a second fault. `PlanningView` passes
`store.error` to `PlanBoard`, which then shows the error and a Retry button
instead of the board, including the open plan. Retry mounts the plan again, so
the typed edit is lost. Approve has this fault on dev today.

The person sees nothing. `PlanEditor` also runs `setDirty(false)`, so the
"unsaved changes" mark goes away and the edit looks saved.

Reject had the same fault. #1286, now merged into `dev`, fixed it (it makes
`rejectCurrentSession` throw). Approve already throws.

Checked and fine, so not changed:

- `AnnotationPanel` (apply suggestions already throws; the reason stays).
- `PlanUploadForm` submit (ingest throws; the reason stays). Its category picker
  ignores a failed load on purpose: nothing is saved or sent.
- `ReadinessPanel`, `ProvidersPanel`, `RegistryPanel`, `TemplatesPanel`: each
  shows its own error (read in the code).
- `actOnSession` sets `actionError`, which is shown. `refreshSessions` stays
  quiet on purpose (background poll).
- `EnrichmentPanel`'s `catch` only formats a value.

## Proposed outcome

- **O1.** A refused or failed emit keeps the server's reason on the page.
- **O2.** A refused or failed re-process keeps the reason, and the typed edit
  stays marked unsaved, also when the server saved it before refusing.
- **O3.** A refused reject keeps the reason (from #1286; the test keeps it so).
- **O4.** A refused action leaves the open plan on the planning page. A plan
  closed after or during the refusal leaves the board in place.
- **O5.** After a refusal the page shows the plan as the server now has it.

## Design

1. `emitCurrentSession` and `processCurrentSession` rethrow after `applyFailure`,
as approve and apply suggestions already do. The panels need no change:
`onUpdated` and `setDirty(false)` are after the `await`, so they are skipped,
and the existing `catch` blocks now work.
2. `PlanBoard` shows its error state only when no plan is open
   (`error && !selectedId`). The open plan has its own error banner.
3. The skipped reload was also the only re-read after a failure, and the server
   can change the plan before it refuses: `POST /process` saves the edit and
   drops the review, then may answer 409 or 500; a live emit saves its progress.
   So `applyFailure`, for the open plan, reads it again and sets only
   `currentSession`. The reason stays. The read is dropped if the store's
   `currentSession` changed meanwhile, and a failed read is ignored. This runs
   for every action that uses `applyFailure`. The editor keeps the typed text;
   Discard then returns to the server's text.

4. `SessionDetail` calls `clearCurrentSession` when it closes (effect cleanup).
   Today the reload clears the error; it is now skipped, so closing the plan
   would turn the board into the error and Retry. The cleanup covers every way
   of closing. A refusal that arrives after the close then goes to
   `actionError` and is shown on the board with the plan's title, as #1275 does.

Rejected:

- `clearError` in that cleanup. It misses a refusal that arrives after the
  close.
- Not clearing `error` in `selectSession`. The reload would still run after a
  failure, `PlanEditor` would still drop the unsaved mark, and a manual refresh
  should clear an old message.
- Checking `store.error` in each panel. It adds code in every caller and can
  read another action's error.

Risks:

- A failed list load while a plan is open now keeps the board; the reason shows
  in the plan's banner, without the board's Retry button.
- One more GET after a failed action.
- Reopening a closed plan now shows "Loading session" for one GET instead of
  the last copy.
- Closing a plan also drops a list-load error that was shown in its banner.
- Not changed: with a "View Plan" deep link, a re-read of the list opens the
  closed plan again. `dev` does this today.
- The only callers of the two actions are the two panels and tests. Both panels
  catch.
- The reason can show twice (page banner and panel), as it does today for
  approve.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 emit keeps the reason | `refusedAction.test.tsx`, "emit keeps the reason" | pre-merge |
| O2 re-process keeps the reason and stays unsaved | `refusedAction.test.tsx`, "re-process keeps the reason and the edit stays unsaved" | pre-merge |
| O3 reject keeps the reason | `refusedAction.test.tsx`, "reject keeps the reason" | pre-merge |
| O4 the open plan stays | `refusedAction.test.tsx`, "the planning page keeps the open plan and the typed edit" | pre-merge |
| O4 closing keeps the board | `refusedAction.test.tsx`, "closing the plan ... keeps the board" (two cases) | pre-merge |
| O5 a late re-read does not replace another plan | `planStoreSessionSwitch.test.tsx`, "a late re-read of the failed plan A does not replace B" | pre-merge |
| O5 the server's state is shown | `refusedAction.test.tsx`, "shows what the server saved before it refused" | pre-merge |

## Steps

1. Bring this branch up to `origin/dev`, which has #1286. Then:
   - `apps/frontend-web/src/stores/plan-store.ts`: add `throw err;` after
     `applyFailure(...)` in `processCurrentSession` and `emitCurrentSession`
     (two lines). Do not touch `rejectCurrentSession`; #1286 did it.
   - Same file, `applyFailure`, open-plan branch: read the plan again (Design 3).
   - `components/planning/PlanBoard.tsx`: `error ?` becomes
     `error && !selectedId ?`.
   - `components/planning/SessionDetail.tsx`: the `selectSession` effect returns
     a cleanup that calls `clearCurrentSession` (Design 4).
   - Add `components/planning/__tests__/refusedAction.test.tsx` (page tests
     through `SessionDetail`, `PlanningView` and `PlanUploadForm`).
   - `__tests__/planStoreSessionSwitch.test.tsx`: in "the board message names the
     plan that failed" and "a failure of A while B is still loading...", replace
     `await run;` with `await expect(run).rejects.toThrow('boom');`. Add the late
     re-read test (Design 3).
   - `CHANGELOG.md`, Unreleased, Bug Fixes, below the newest entries: "A refused
     or failed Send (emit) or Re-process keeps the server's reason on the page,
     and the typed edit stays marked unsaved, also when the server had saved it
     before refusing. Before, the reason vanished at once and the edit looked
     saved. A refused action on a plan, open or since closed, also no longer
     replaces the planning page with the error and a Retry button (#1295)."
   → verify by `npx vitest run src/components/planning` in `apps/frontend-web`
   Deps: none (#1286 is merged)
   Traps: new tests add no lint warnings. Never `npm ci` through a symlinked
   `node_modules`.
   Skills: none

No guide or API description covers these messages, and no API changes, so the
changelog is the only document.

## Post-merge

1. Nothing.

## Tests

`npx vitest run src/components/planning` in `apps/frontend-web`: all pass. With
`dev`'s store, board and detail view, these fail: emit, re-process, the
planning-page test, close while the request runs, the server-saved test, the
late re-read test and the two `rejects.toThrow` tests. "Close after the
refusal" passes there and fails with the new store and board but no cleanup.

## Rollback

Revert the commit.

## Deviations

## Evidence

## Review triage
