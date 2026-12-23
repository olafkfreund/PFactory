---
status: draft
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
- No migration and no new dependency. Without the shared session store there is no guard (same limit
  as #1234).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a superseded run writes nothing and the newer run finishes | step 1 tests and step 4 in postgres-acceptance | pre-merge |
| O2 no draft PR from the poller after reprocessing a rejected plan | step 3 tests | pre-merge |
| O3 no draft PR from a delayed intake setup or a redelivery | step 3 tests | pre-merge |
| O4 a rejected staged plan can still go forward | step 3 edit-and-reprocess test | pre-merge |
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
   - `service.py` 3275-3283 (`_bootstrap_issue_stage`): `runner.run(bootstrap_intent_pr(...),
     context=copy_context())`; import `copy_context` (line 25). Without it the two save callbacks
     carry no grant.
   - `tests/fake_session_store.py` 30: accept `holder: str | None = None`.
   - Existing test that fails: `test_superseded_run_cannot_move_the_newer_grant [shared_sessions]`
     (T 215). The superseded run now raises `StaleSessionError`: expect it at `await run` for that
     parameter; the row assertions stay. `[memory]` is unchanged.
   - New: `test_superseded_run_writes_nothing` (second grant parked: first raises, stored version
     unchanged, second succeeds), `test_superseded_hold_writes_nothing` (reclaim and regrant inside
     `_holding_row`, then `reject`), `test_setup_callbacks_carry_the_grant` (a fake publish that
     asserts `_holder(sid)` and calls `before_push`).
   - Verify: `pytest $T -k "superseded or setup_callbacks"`.
   Deps: none
   Traps: the job row is locked before the session row; keep that order. Do not use `EXISTS`: it
   locks nothing on PostgreSQL. `_upsert_session` swallows any exception, so a fake store that
   rejects `holder` fails silently.

2. Clear the stale error.
   - `store.py` after 397 (`mirror_unless_running`): if `holder` is set and `lifecycle != "failed"`,
     `values.setdefault("error", None)`.
   - New: `test_late_run_nobody_replaced_is_kept`: reclaim, no new grant: the run returns, the row
     is `review`, `error` is None.
   - Verify: `pytest $T -k nobody_replaced`.
   Deps: none. Skills: none (all steps).
   Traps: a `rejected` write is `failed` and keeps its text.

3. The rejected mark.
   - `service.py` 234: `rejected_text: str | None = None` on `PlanSession`.
   - By `_dropped` (134): `_authored(plan)` returns `_canonical` (imported, 53) of title,
     description and criteria texts, each stripped. Not `compute_hash()`: it includes the repository
     commit. `_dropped` also returns True when `rejected_text is not None`.
   - `reject` (2878): set it next to `bootstrap_owed = False`.
   - `process` before `session.status = "processing"` (2004): if the status is `rejected` and there
     is no mark (rejected before the upgrade), set it.
   - `process` before the save after `session.artifacts = artifacts` (2020): if the mark differs
     from `_authored(session.plan)`, clear it; then if `issue_stage_requested and not stage_state`,
     set `bootstrap_owed = True`.
   - Nothing else clears it. `stage_poller.py` and the routes do not change.
   - Existing test that goes hollow: `test_a_selected_sweep_respects_a_cleared_ obligation`. The
     mark now drops the plan first, so it passes even with the `bootstrap_owed` clause of `_dropped`
     removed (tried). Replace its `_reject` with `_setup(shared, sid, bootstrap_owed=False)`.
   - New: `test_rejected_plan_is_not_published_by_the_poller` (`bootstrap_pending`),
     `..._by_a_delayed_setup`, `..._by_a_redelivery` (call the `from-issue` route with `spawn`
     captured), each after a same-text reprocess; `test_edited_rejected_plan_is_published_once`
     (edit: nothing; reprocess and poll: once); `test_plan_rejected_before_upgrade_stays_
     unpublished` (`_rewrite` drops the key, then reprocess).
   - Verify: `pytest $T -k "rejected or selected_sweep or dropped_plan"`.
   Deps: none
   Traps: old payloads must load. Lift the mark only on a successful process().

4. PostgreSQL test, `tests/postgres/test_session_write_grant_pg.py`, marked `postgres`, in the style
   of `test_emit_lease_renew_pg.py`.
   - Setup: create and drop `job_states` and `plan_sessions`; take a real grant with
     `JobStateStore.try_start`; store the session; set `plan.service._RUN_GRANT` to (sid, stamp).
   - Another connection holds the job row `FOR UPDATE`. Call `svc._upsert_session` (changed title)
     in a thread. Poll `pg_blocking_pids` until the write is blocked; fail if it finishes first. In
     the locker set a new `admission.started_at`; commit. Expect `StaleSessionError`, version and
     payload unchanged.
   - Second case: the locker commits without changing the stamp: the write lands.
   - Proves: on PostgreSQL the write waits for the job row and re-reads it after the other
     transaction commits, so a new grant cannot slip between check and write.
   - Fails without step 1: the write never blocks and finishes while the locker holds the row
     ("write finished without waiting"). A check without a row lock fails the same way.
   - Verify: CI job `postgres-acceptance` (PG 15 and 16). Required before merge: its log must show
     both cases passed, not skipped. Locally it skips without `TEST_POSTGRES_URL`.
   Deps: 1
   Traps: never point it at a real database: it drops tables.

5. `CHANGELOG.md`, Unreleased, Bug Fixes: a superseded run no longer writes a plan; a rejected plan
   gets no draft PR until its text changes (#1238).
   - Verify: `grep -n 1238 CHANGELOG.md`.
   Deps: 1, 2, 3

## Tests

`pytest tests/test_plan_row_writes_during_run.py`, then the files that use the session store:
`tests/test_{admission_cancel_races,contract_events_feedback,
ingest_approved,issue_stage_machine,jobstore_state,plan_discard,plan_emit_lease,
plan_orphan_sweep,plan_routes_conflict,plan_service,plan_service_durable_state,
plan_session_delete,plan_stale_write,service_emit_contract,tenant_scoping}.py`. All pass. Run with a
temporary HOME. The first file takes about 15 minutes on a busy machine.

Known limits: no PostgreSQL run yet; old replicas in a rolling deploy drop the mark; a plan rejected
and reprocessed before the upgrade cannot be recognised; an already open draft PR is still polled
after a reprocess (read from code); the row keeps the reclaim's `ended_at`.

## Rollback

Revert the merge commit. No schema change; the extra JSON field is ignored.

## Deviations

None yet.

## Evidence

None yet.

## Review triage

None yet.
