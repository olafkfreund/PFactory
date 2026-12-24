---
status: approved
issue: 1246
spec: spec/2026-12-23-1246-failed-session-write.md
tiers:
  1: "heavy — concurrency and data loss: decides what a lost write does"
  2: "heavy — publication: decides whether an operation with outside effects stops"
  3: "standard — one exception handler, with a test"
  4: "light — changelog line"
reviewers:
  - agy  # plan review: data loss and publication paths, a provider other than the writer
  - agy  # diff review: a provider other than the implementer
files:
  - intent/2026-12-23-1246-failed-session-write.md
  - spec/2026-12-23-1246-failed-session-write.md
  - plan/2026-12-23-1246-failed-session-write.md
  - apps/backend/plan/service.py
  - apps/web-server/server/main.py
  - apps/web-server/server/routes/mcp_rpc.py  # the contract tool says why, not "failed"
  - tests/test_plan_session_store_failure.py
  - tests/test_plan_service.py
  - tests/test_plan_stale_write.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a failed write to the shared session store is not reported as success (#1246)

`PlanService._upsert_session` swallows every store error, so a request answers success and the
change is gone (`get` reads the old row back).

Decided:
- A failed write raises `SessionStoreError`; the app answers 503.
- A failed write never stops an emit, stage setup or handoff half way through its outside effects.
  After the effect, the write is retried, then an error names what exists (issues, PR, task).
- When issues were created and the final write still fails, that error is enough. No replay store.
  Decided by the manager under the owner's delegation of 2026-12-23.
- No new table, setting or dependency. Without a shared session store nothing changes.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a person's action whose write fails answers an error and can be retried | ingest, approve, process, approved-ingest and 503 tests | pre-merge |
| O2 a failed write does not stop an emit, stage setup or handoff half way | live emit, last-write blip, retried-cache, stage push and handoff tests | pre-merge |
| O3 the error names the issues, PR or task that exist | live emit, stage setup, stage push, contract emit and handoff tests | pre-merge |
| O4 the job row does not show a change the session store did not take | refused edit and refused approve tests, with a job store | pre-merge |
| O5 without the shared session store nothing changes | the existing suite | pre-merge |

## Steps

Line numbers are `apps/backend/plan/service.py` at `f25b02ac`. Write
`tests/test_plan_session_store_failure.py` first (list under Tests) and see it fail. Steps 1 and 2
go in one commit: step 1 alone would stop a live emit at the first failed progress write.

1. The error, the strict write and the person's actions.
   - Before `SessionNotDeletableError` (458): add `class SessionStoreError(Exception)` with a
     `client_message` property returning `str(self)`, and `_SAVE_RETRY_DELAYS = (0.2, 0.5)`.
     It must not subclass `PlanServiceError`, `RuntimeError` or `ValueError`. Add it to `__all__`.
   - `_upsert_session` (1015): return `bool`. `True` with no store and after a good write; `False`
     in the `except Exception` that only logs today. `StaleSessionError` paths are unchanged.
   - `_save` (977): add `strict: bool = True`. When the upsert returns `False`: if not strict,
     return; else `self._forget_refused(session)` and raise
     `SessionStoreError("the plan could not be saved; retry")`, before `_mirror` and the disk write.
     Fix its docstring.
   - New `_forget_refused(session)`: under `_store_lock`, only if `self._sessions.get(sid) is session`:
     when `_store_raw` is set, cache `PlanSession.model_validate_json(_store_raw)` carrying
     `_store_version` and `_store_raw`; else when `_store_version` is `0` or `None` (never stored, or only read from the disk mirror),
     delete the entry.
   - `_store` (1189): remove its `_save` call. `ingest_text` (1202) and `ingest_bytes` (1248)
     already save at the end; `ingest_approved` keeps its own save before the review (a killed
     worker's record, held by `test_killed_worker_leaves_a_claim_that_blocks_until_it_expires`).
     If only the later write is lost, that row stays `ingested`; a retry makes a new plan and the
     stale sweep takes the old one.
   - `ingest_approved` (1415): add `except SessionStoreError: raise` above `except BaseException`;
     in the latter use `self._save(session, strict=False)`.
   - `update_plan` (1842): the job-row undo catches `(StaleSessionError, SessionStoreError)`.
     After a `SessionStoreError` it also undoes the row when the plan is no longer cached: a copy
     read only from the disk mirror was dropped by `_forget_refused`, not deleted elsewhere. Test it.
   - `process` (1988): re-raise `(StaleSessionError, SessionStoreError)` above `except Exception`;
     the failed-mark save there is `strict=False`.
   - `discard_stale_ingested` (2967): add `SessionStoreError` to the per-session `except`.
   - `_ending_failed_setup` (3215): re-raise `SessionStoreError` with the other two; its
     `bootstrap_owed = False` save is `strict=False`.
   - `record_downstream` (2480): delete the read-back after `_save` and its comment; the strict
     write raises.
   - No change: `_review_existing_epic`, `_refresh_readiness`, `approve`,
     `waive`, `reject`, `discard`, `approve_access` (the strict default is what they need).
   - Two tests assert the old behaviour; change them. `tests/test_plan_stale_write.py`:
     `test_other_store_errors_are_still_swallowed` becomes `test_other_store_errors_are_raised`
     (`_save` raises `SessionStoreError`, the warning is still logged).
     `tests/test_plan_service.py`:
     `test_record_downstream_reports_a_store_that_did_not_take_the_write` expects
     `SessionStoreError`; import it in place of the now unused `StaleSessionError`.
     The contract-events route then answers 503 from the app handler, without its 3 retries.
   → verify by the three test files.
   Deps: none
   Traps: the lint ratchet counts new findings: add `PLR0912` to the `noqa` of `ingest_approved`
   and `# noqa: PLR0912, PLR0915 - one ordered write and publish path` on `_finish_stage_handoff`.
   `_save` is called from worker threads and under the row grant; `_holding_row` writes the
   job row from `get()` on exit, so the cache must hold the stored copy. CI sets `DATABASE_URL`:
   tests that want no job store must delete it.
   Skills: none
2. Writes around outside effects.
   - New `_save_after_effect(session, made: str)`: loop over `(*_SAVE_RETRY_DELAYS, None)` calling
     `_save`; on `SessionStoreError` sleep and retry; after the last, log and raise
     `SessionStoreError(f"{made} exists but the plan could not be saved; check it before
     repeating")`. On success put `session` back in the cache under `_store_lock` (a failed try
     cached the copy from before the effect). On `StaleSessionError` log `made` and re-raise.
   - `import time` at the top; drop the now redundant local imports of `time`.
   - `_bootstrap_issue_stage` (3232): the `record_publication` save is `strict=False`; the final
     save is `_save_after_effect(session, f"draft PR #{pr} on branch {source_branch}")`. The first
     `stage_state` save and `record_pending_head` stay strict.
   - `poll_issue_stage` (3324): both publication callbacks (`record_recovery_publication`,
     `record_stage_publication`) save with `strict=False`; the two saves after a push (head
     recovery, 3485, and the last one of the stage advance, 3646) use
     `_save_after_effect(session, f"a push to {branch} (PR #{pr})")`; the advance's `except` also
     re-raises `SessionStoreError`. All other saves stay strict.
   - `_finish_stage_handoff` (3650): re-raise `SessionStoreError` with `StaleSessionError` and
     `EmitInProgressError`. Outcome unknown: `_save_after_effect(result, "an AIFactory task
     (outcome unknown)")`, keep the error, label and comment, then raise it. Building: the same
     with `f"AIFactory task {result.aifactory_task_id}"`. The other branch keeps a strict `_save`.
   - `_emit` (3721): `_save_progress` saves with `strict=False`. Final save: strict `_save` for a
     dry run or no `emitted_issue_number`; else `_save_after_effect` naming
     `epic #N, #c1, #c2 in <repo>` from `session.emit_result["child_numbers"]`.
   - `_emit_contract` (3836): when `save_result` and not `dry_run` and the result is `ok` or
     `outcome == "unknown"`, use `_save_after_effect` with `f"AIFactory task {id}"` (or
     `(outcome unknown)`); else `_save`. The `sent` record in `on_signed` stays strict.
   → verify by the test file and `tests/test_emit_resumable.py`,
   `tests/test_plan_row_writes_during_run.py`.
   Deps: 1
   Traps: an emit holds the lease and a fenced `gh`; do not add work between the last `gh` call and
   the save. Do not replace the held `session` with a `get()` result between retries.
   Skills: none
3. `apps/web-server/server/main.py`: import `Request` with `FastAPI` (line 18); after
   `app.include_router(plan_meta_routes.router)` (543) import `SessionStoreError` from
   `plan.service` and register `@app.exception_handler(SessionStoreError)` returning
   `JSONResponse(status_code=503, content={"detail": exc.client_message})`.
   In `routes/mcp_rpc.py` (`_tool_get_task_contract`, 251) add `SessionStoreError` to the errors
   whose text the tool passes on.
   → verify by `test_the_app_answers_503` and
   `test_the_contract_tool_says_that_a_retry_can_work`.
   Deps: 1
   Traps: other routes must not catch it; it is not a `PlanServiceError` on purpose. `openapi.yaml` does
   not change.
   Skills: none
4. `CHANGELOG.md`, `## Unreleased` → `### Bug Fixes`, first bullet: "A plan change the shared
   session store did not take now answers 503 instead of success. An emit or handoff still
   finishes, and the error names the issues, PR or task it created."
   → verify by reading the diff.
   Deps: 2
   Traps: none
   Skills: none

## Tests

`tests/test_plan_session_store_failure.py`, a `FakeSessionStore` subclass whose writes can fail
(all, or the next N). 29 test cases: error type; failed ingest leaves nothing; refused approve with
and without working reads; refused write on a disk copy; lost process result is not `failed`; lost
approved-ingest result stays `ingested` and a retry works; live emit goes on and names the numbers;
a blip on the last emit write is retried away; a retried write is what the replica serves; first
stage setup record lost stays owed; stage setup (`before_push`, `after_push`, `after_pr`); stage
push by recovery and by advance (`before_push`, `after_push`, after the advance); refused edit and
approve leave the job row, also for a disk copy; the contract tool passes the reason on; handoff of a known and of an unknown outcome still comments; contract
emit names the task; stale sweep goes on; app answers 503. It reuses fixtures from
`tests/test_plan_row_writes_during_run.py`, `_Gh` from `tests/test_emit_resumable.py`,
`_ready_artifacts` from `tests/test_ingest_approved.py` and `persist` from `tests/conftest.py`.

Not covered: the `SessionStoreError` re-raise around `_emit_contract` in `_finish_stage_handoff`.
Only an artifact session writes before the send, and those do not take that path.

Then `pytest tests -n 4`, and CI (also with `DATABASE_URL` on PostgreSQL).

Tried on a throwaway copy of `f25b02ac` (no `.git`): new file on old code 26 failed, 1 passed
(the error type check); on fixed code 27 passed. The 60 test files that mention `PlanService`,
`session_store` or `plan.service`: 1061 passed. Removing the retry, the re-cache, the disk-copy
drop, a publication callback's `strict=False`, or an after-effect retry at a push, handoff or
contract emit turns a test red. No new ruff findings. The full suite was last run before the
review fixes: 6657 passed, 8 failed (two were the tests step 1 changes; two passed on rerun; four
fail the same way on old code). PostgreSQL tests were not run.

## Rollback

Revert the commit. No data, schema or setting changes.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_plan_session_store_failure.py` on the old code → 33 failed
- 1: `pytest tests/test_plan_session_store_failure.py` → 33 passed; with only the job row undo for a lost disk copy removed → 1 failed
- 2 red: the live emit, retry, stage push and handoff tests in that file on the old code → failed
- 2: the 61 test files that mention `PlanService`, `session_store` or `plan.service` → 1071 passed, 1 failed; that test (`test_backfill_skips_missing_registry_and_unavailable_db`) also fails alone on plain dev
- 3: `test_the_app_answers_503`, `test_the_contract_tool_says_that_a_retry_can_work` → passed
- 3: `scripts/ratchet_lint.py` → PASSED
- 4: CHANGELOG.md
- O1: ingest, approve, process, approved-ingest and 503 tests → passed
- O2: live emit, last-write blip, retried-cache, stage push and handoff tests → passed
- O3: live emit, stage setup, stage push, contract emit and handoff tests → passed
- O4: refused edit and approve tests with a job store, also for a disk copy → passed
- O5: the 61 files above → no new failure

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 the cached session is indexed and can raise KeyError => fixed (a32d524ef3)
- agy-plan r1 F2 the job row is not undone when a disk copy was dropped => fixed (a32d524ef3)
- agy-plan r1 F3 the contract tool hides that a retry can work => fixed (a32d524ef3)
- agy-plan r1 F4 the new error is missing from __all__ => fixed (a32d524ef3)
- agy-diff r1: 3 findings
- agy-diff r1 F1 [blocker] the pause between tries for an issue claim is unreachable => fixed (cfd63f4691)
- agy-diff r1 F2 a refused decision on a disk copy still changes the job status => fixed (cfd63f4691)
- agy-diff r1 F3 the error type test passes without the change => fixed (cfd63f4691)
- agy-diff r2: 0 findings
