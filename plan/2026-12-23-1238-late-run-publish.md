---
status: approved
issue: 1238
spec: spec/2026-12-23-1238-late-run-publish.md
tiers:
  1: "heavy — concurrency: decides whether a session write happens"
  2: "standard — one field on a stamped job-row write, with a regression check"
  3: "heavy — publication: decides whether a draft PR is opened"
  4: "heavy — concurrency: the only check of the PostgreSQL row lock"
  5: "light — changelog line"
reviewers:
  - codex  # plan review: concurrency and publication
  - codex  # diff review: a provider other than the implementer
files:
  - intent/2026-12-23-1238-late-run-publish.md
  - spec/2026-12-23-1238-late-run-publish.md
  - plan/2026-12-23-1238-late-run-publish.md
  - apps/backend/plan/service.py
  - apps/web-server/server/jobstore/plan_session_store.py
  - apps/web-server/server/jobstore/store.py
  - tests/fake_session_store.py
  - tests/test_plan_row_writes_during_run.py
  - tests/postgres/test_session_write_grant_pg.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a superseded run no longer writes a plan; a rejected plan is no longer published (#1238)

Decided:
- A run whose row another grant took writes nothing. A late run that nobody replaced keeps its
  result, and the stale error text is cleared.
- A reject stands until a person changes the plan's text (title, description, criteria) and it is
  processed. A staged plan with no `stage_state` is then set up by the poller.
- A rejected issue delivered again **without** reprocessing is a new intake and stays as it is.
- A failed session that carries the mark stays the issue's active session, so a redelivery does not
  start a new one (spec open question 1: needs approval with the revised spec).
- Both guarantees start only when the old workers and pollers are gone.
- No migration and no new dependency. Without the shared session store there is no guard.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a superseded run writes nothing and the newer run finishes | step 1 tests and step 4 in postgres-acceptance | pre-merge |
| O2 no draft PR from the poller after reprocessing a rejected plan | step 3 tests | pre-merge |
| O3 no draft PR from a delayed intake setup or a redelivery | step 3 tests | pre-merge |
| O4 a rejected staged plan has a stated way forward: edit and reprocess; if its intent branch was already pushed, delete that branch first | step 3 edit and pushed-branch tests | pre-merge |
| O5 each case has a test that forces the order | steps 1, 3 and 4 | pre-merge |

## Steps

`T=tests/test_plan_row_writes_during_run.py`. New tests go there (use its fixtures and helpers);
write them first and see them fail.

1. Guard the session write with the grant.
   - `plan_session_store.py`: import `JobState` from `.models` (by line 31). `upsert` (111) and
     `_upsert_coro` (132) take `holder: str | None = None`. When set, first in the transaction:
     `update(JobState).where(job_id == session_id, admission["started_at"].as_string() == holder)
     .values(job_id=JobState.job_id)`. No row matched: return `None`.
   - `service.py`: `SessionStore.upsert` (590) takes `holder`. `_upsert_session` (997; the call at
     1017) passes it only when `_holder(sid)` is set. `None` already raises `StaleSessionError`.
   - `service.py`: pass `context=copy_context()` (import, line 25) to the three `runner.run` calls
     whose callbacks save: `bootstrap_intent_pr` (3275) and both `advance_stage_on_pr` calls
     (recovery 3396, advance 3572). Without it those saves carry no grant.
   - Failed-setup cleanup: delete the `try/except` in `bootstrap_issue_stage` (3188-3197). In
     `_bootstrap_issue_stage`, inside the `with` block, wrap everything from `session =
     self.get(...)` (3212) in `try`; re-raise `EmitInProgressError` and `StaleSessionError`; on any
     other error, under `with suppress(PlanServiceError), self._holding_row(self.get(sid)):`
     reload, clear `bootstrap_owed` if there is no `stage_state`, save; then `raise`.
   - `tests/fake_session_store.py` 30: accept `holder: str | None = None`.
   - Existing test that fails: `test_superseded_run_cannot_move_the_newer_grant[shared_sessions]`
     (T 215). The superseded run now raises `StaleSessionError`: expect it at `await run` for that
     parameter; the row assertions stay. `[memory]` is unchanged.
   - New: `test_superseded_run_writes_nothing` (second grant parked: first raises, stored version
     unchanged, second succeeds); `test_superseded_hold_writes_nothing` (regrant inside
     `_holding_row`, then `reject`); `test_setup_callbacks_carry_the_grant`;
     `test_superseded_poll_callbacks_write_nothing` (recovery and advance: lapse the emit lease and
     row lease, regrant, call `before_push`; do the takeover from a separate thread, `_emit_lease`
     cannot run inside the runner's loop); `test_failed_setup_cleanup` (taken over after the hold,
     or row held before it: obligation kept; uncontested: cleared).
   - Verify: `pytest $T -k "superseded or setup_callbacks or failed_setup_cleanup"`.
   Deps: none
   Traps: the job row is locked before the session row. No `EXISTS`: it locks nothing on
   PostgreSQL. `_upsert_session` swallows errors, so a fake store that rejects `holder` fails
   silently.

2. Clear the stale error.
   - `store.py` after 397 (`mirror_unless_running`): if `holder` is set and `lifecycle !=
     "failed"`, `values.setdefault("error", None)`.
   - New: `test_late_run_nobody_replaced_is_kept`: reclaim, no new grant: the run returns, the row
     is `review`, `error` is None.
   - Verify: `pytest $T -k nobody_replaced`.
   Deps: none
   Traps: a `rejected` write is `failed` and keeps its text.

3. The rejected mark.
   - `service.py` 234: `rejected_text: str | None = None` on `PlanSession`.
   - By `_dropped` (134): `_authored(plan)` returns `_canonical` (imported, 53) of title,
     description and criteria texts, each stripped. Not `compute_hash()`: it includes the
     repository commit. `_dropped` also returns True when `rejected_text is not None`.
   - `reject` (2878): set it next to `bootstrap_owed = False`.
   - Rejected before the upgrade: a `model_validator(mode="after")` on `PlanSession` (import from
     pydantic, line 33) sets the mark when the status is `rejected` and there is none. Loading
     comes before every route that changes the status.
   - `process`, before the save after `session.artifacts = artifacts` (2020): if there **is** a mark
     and it differs from `_authored(session.plan)`, clear it; only then, if
     `issue_stage_requested and not stage_state`, set `bootstrap_owed = True`.
   - `find_active_issue_session` (1336): still skip `rejected` and `discarded`; skip `failed` only
     when there is no mark.
   - Nothing else changes: `stage_poller.py` and the routes stay.
   - Existing test that goes hollow: `test_a_selected_sweep_respects_a_cleared_obligation`. The
     mark drops the plan first, so it passes even with the `bootstrap_owed` clause of `_dropped`
     removed (tried). Replace its `_reject` with `_setup(shared, sid, bootstrap_owed=False)`.
   - New, forced order: `test_rejected_plan_is_not_published_by_the_poller` (`bootstrap_pending`)
     and `..._by_a_delayed_setup`, after a same-text reprocess;
     `test_edited_rejected_plan_is_published_once` (edit: nothing; reprocess and poll: once);
     `test_old_reject_survives_an_edit` (`_rewrite` drops the key; title-only edit then poll, and
     then a same-text reprocess).
   - `test_rejected_plan_is_not_published_by_a_redelivery`: call the `from-issue` route (body
     without `start_stage`; stub access and project lookups), capture `spawn` and **await** it;
     same session id and nothing published, after a same-text reprocess and after an edit whose
     reprocess fails.
   - `test_pushed_branch_needs_deleting` (real `bootstrap_intent_pr`; git, clone and PR creation
     faked): after an edit it raises; with the branch gone it publishes. Passes today: it proves
     the way out in O4.
   - Verify: `pytest $T -k "rejected or old_reject or pushed_branch or selected_sweep or
     dropped_plan"`.
   Deps: none
   Traps: old payloads must load. Lift the mark only on a successful `process()`.

4. PostgreSQL test, `tests/postgres/test_session_write_grant_pg.py`, marked `postgres`, in the
   style of `test_emit_lease_renew_pg.py`.
   - Setup: create and drop `job_states` and `plan_sessions`; seed a queued job row
     (`mirror_unless_running`; without it `try_start` raises `SlotDenied`), take the grant, store
     the session. Set `plan.service._RUN_GRANT`, run `svc._upsert_session` with
     `asyncio.to_thread` (it copies the context). Waits are bounded and name PIDs.
   - Order A: another connection holds the job row `FOR UPDATE`; start the write; wait until
     `pg_blocking_pids` shows it blocked by that PID; set a new `admission.started_at`; commit.
     Expect `StaleSessionError`, payload and version unchanged. Without changing the stamp: lands.
   - Order B: lock the **session** row; start the write; wait until blocked; start a job-row update
     and check it is blocked **by the writer's PID**; release. The write lands, then the update.
   - Proves: the write waits for the job row and re-reads it, and keeps that lock until the session
     write commits.
   - Fails without step 1: in A the write never blocks. A check without a row lock fails A; a check
     committed before the write fails B.
   - Verify: CI job `postgres-acceptance`. Required before merge: its log shows the cases passed,
     not skipped, on PG 15 and 16. Locally it skips without `TEST_POSTGRES_URL`.
   Deps: 1
   Traps: never point it at a real database: it drops tables.

5. `CHANGELOG.md`, Unreleased, Bug Fixes: a superseded run no longer writes a plan; a rejected plan
   gets no draft PR until its text changes (#1238).
   - Verify: `grep -n 1238 CHANGELOG.md`.
   Deps: 1, 2, 3

## Tests

`pytest tests/test_plan_row_writes_during_run.py`, then the files that use the session store:
`tests/test_{admission_cancel_races,contract_events_feedback,ingest_approved,issue_stage_machine,
jobstore_state,plan_discard,plan_emit_lease,plan_orphan_sweep,plan_routes_conflict,plan_service,
plan_service_durable_state,plan_session_delete,plan_stale_write,service_emit_contract,
tenant_scoping}.py`. All pass, with a temporary HOME.

Known limits (exist today, not made worse; each a proposed follow-up issue):
`agent_api.plan_process` runs without a grant and can make an admitted run lose its write (only
tests call it); an edited plan whose intent branch was pushed cannot publish until the branch is
deleted; a failed session-store write is still reported as success (failing closed for every
granted write would lose issue numbers in a live emit).
Also: a plan rejected before the upgrade and already edited or reprocessed cannot be recognised; an
open draft PR is still polled after a reprocess (read from code); the row keeps the reclaim's
`ended_at`.

## Rollback

Revert the merge commit. No schema change; the extra JSON field is ignored.

## Deviations

- Step 1: the failed-setup cleanup is a small context manager in the `with`
  statement (`_ending_failed_setup`), not a `try` around the whole body. It runs
  at the same point, under the row; the function stays readable and the lint
  ratchet passes.
- After the Codex diff review, two files not in `files:`:
  `apps/backend/plan/stage_machine.py` calls `before_push` again before it opens
  the PR of an already pushed branch, so a replaced setup stops there;
  `apps/web-server/server/background/stage_poller.py` skips plans that are held
  back instead of trying them on every sweep.
- Step 1: a run that fails after it was replaced raises `StaleSessionError`
  instead of its own error, so its setup does not touch the newer run's plan.
- `tests/test_plan_discard.py` and `tests/test_plan_service_durable_state.py`
  (not in `files:`) use a fake job store, but picked up a real plan store when
  `DATABASE_URL` is set, as in the PostgreSQL CI job. They now use no plan store.
- Step 3: `test_pushed_branch_needs_deleting` now goes through a real reject,
  edit, reprocess and poll.

## Evidence

Temporary HOME. `T` as above. Red runs use the new tests on `origin/dev`.

- 1: `pytest $T` → 180 passed
- 1 red: `pytest $T -k "superseded or nobody_replaced"` → 6 failed, 5 passed
- 1 red: `pytest $T -k "setup_callbacks or failed_setup_cleanup or old_reject"` → 5 failed, 2 passed
- 2: `pytest $T` → 180 passed
- 3: `pytest $T` → 180 passed
- 3 red: `pytest $T -k "rejected or pushed_branch"` → 5 failed, 2 passed (`test_pushed_branch_needs_deleting` passes today, as planned)
- 3 red: `the cases added or changed after the diff review, on the reviewed commit` → 3 failed, 3 passed
- 3: `pytest tests/test_plan_discard.py tests/test_plan_service_durable_state.py` with `DATABASE_URL` on PostgreSQL → 33 passed (6 failed in CI before the test setup was fixed)
- 4: `pytest tests/postgres/test_session_write_grant_pg.py -m postgres` → 3 passed, five times in a row, on a throwaway PostgreSQL 18; PG 15 and 16 run in CI
- 4 red: the same test with no guard → 3 failed; with a plain read instead of a lock → 3 failed; with the check committed before the write → 2 failed
- 5: `grep -c 1238 CHANGELOG.md` → 1
- O1: `pytest $T` → 180 passed
- O2: `pytest $T` → 180 passed
- O3: `pytest $T` → 180 passed
- O4: `pytest $T` → 180 passed
- O5: `pytest $T` → 180 passed
- the 15 other files under Tests → 283 passed after the review fixes
- `ratchet_lint.py --base origin/dev` (ruff and mypy) → passed

Not run: two real replicas, the full suite (CI).

## Review triage

- codex-plan r1: 8 findings
- codex-plan r1 F1 [blocker] poll callbacks save with no grant => fixed (step 1)
- codex-plan r1 F2 [blocker] setup cleanup saves with no grant => fixed (step 1)
- codex-plan r1 F3 [high] synchronous plan_process has no grant => deferred: exists today, only tests call it
- codex-plan r1 F4 [high] pre-upgrade reject lost by an edit => fixed (step 3, mark set at load)
- codex-plan r1 F5 [high] failed reprocess then redelivery publishes => fixed (step 3; spec open question 1)
- codex-plan r1 F6 [high] edited bootstrap_pending plan can be stuck => deferred: exists today; O4 states the way out
- codex-plan r1 F7 [high] PostgreSQL test misses transaction lifetime => fixed (step 4)
- codex-plan r1 F8 [high] failed stamped write reported as success => deferred: exists today; failing closed breaks #1234
- codex-diff r1: 4 findings
- codex-diff r1 F1 [blocker] a replaced setup can still open the PR of a pushed branch => fixed (apps/backend/plan/stage_machine.py)
- codex-diff r1 F2 [blocker] a replaced setup's cleanup touches a finished newer run => fixed (apps/backend/plan/service.py)
- codex-diff r1 F3 held-back plans are retried on every sweep => fixed (apps/web-server/server/background/stage_poller.py)
- codex-diff r1 F4 the pushed-branch test never rejects the plan => fixed (tests/test_plan_row_writes_during_run.py); it passed on the reviewed code too
