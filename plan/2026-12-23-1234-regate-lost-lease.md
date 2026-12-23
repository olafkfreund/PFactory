---
status: draft
issue: 1234
spec: spec/2026-12-23-1234-regate-lost-lease.md
tiers:
  1: "heavy — concurrency: a new writer joins the row hold"
  2: "heavy — concurrency: merges one field on a compare-and-set conflict; a wrong merge loses data"
  3: "heavy — concurrency and recovery: changes when a row is reclaimed"
  4: "heavy — concurrency: stops issue creation and the handoff"
  5: "heavy — concurrency: retries a setup that publishes a draft PR"
  6: "light — changelog line"
reviewers:
  - codex   # plan review: concurrency and recovery
  - codex   # diff review: a provider other than the implementer
files:
  - intent/2026-12-23-1234-regate-lost-lease.md
  - spec/2026-12-23-1234-regate-lost-lease.md
  - plan/2026-12-23-1234-regate-lost-lease.md
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/jobstore/store.py
  - apps/web-server/server/background/stage_poller.py
  - tests/test_plan_row_writes_during_run.py
  - tests/test_plan_routes_conflict.py
  - CHANGELOG.md
dependencies: []
---

# Plan: close the four ways a plan can still change during a run (#1234)

Re-gate takes the row hold. An outcome event is stored and merged, not refused
(no sender of `/api/contract-events` was found). A job row is not reclaimed while
its emit lease is live, and a live emit renews that lease before each creation,
stopping if it cannot. A first stage setup refused because something was busy is
retried by the poller; a rejected or discarded plan is not published. No database
migration, no new dependency. The manager does every step: all touch
`service.py` or its tests, so none is handed off.

Accepted cost: a crashed emit, bootstrap or poll keeps its row up to
`PFACTORY_EMIT_LEASE_TTL_SECONDS` (30 minutes) instead of 10. Without a shared
session store the lost-lease case is unchanged. #1237 is out of scope.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a re-gate during a run is refused with 409 and changes nothing | step 1 tests | pre-merge |
| O2 an outcome event during a run does not fail the run and is stored | step 2 tests | pre-merge |
| O3 an emit that lost its row leaves no unrecorded issue, and no run changes the plan while issues are created | step 3 and 4 tests | pre-merge |
| O4 a setup refused because the row was held happens without redelivery | step 5 test | pre-merge |
| O5 no draft PR for a plan rejected or discarded before setup reached it | step 5 test | pre-merge |

## Steps

Write each step's test first and see it fail. New tests go in
`tests/test_plan_row_writes_during_run.py` (fixtures `svc`, `store`, `url`).

1. Re-gate holds the row.
   - `apps/backend/plan/service.py` 2637-2646 (`re_gate`): after `self.get`, call
     `self._refuse_before_bootstrap(session)`; do the review check and
     `_refresh_readiness` inside `with self._holding_row(session):`.
   - `apps/web-server/server/routes/plan_pipeline.py` 736-741: catch
     `(EmitInProgressError, StaleSessionError)` as 409, before
     `PlanServiceError`.
   - Red: `test_regate_during_a_run_is_refused` (with `_during_run`: raises
     `EmitInProgressError`, the run succeeds, row `processed`); route case in
     `tests/test_plan_routes_conflict.py` expecting 409.
   Deps: none
   Traps: `EmitInProgressError` is a `PlanServiceError`; order the `except`s.
   Skills: none

2. Outcome events survive a running plan.
   - `service.py` 220: add `_store_raw: str | None = PrivateAttr(default=None)`.
   - Set it where a version is set: `_load_from_store` 1596, `_insert_new` 967,
     and after a successful upsert at 950.
   - `_upsert_session` 918-950: on `version is None`, try at most three times to
     adopt the stored `downstream`: only if `_store_raw` is set, the row exists,
     `session.downstream` equals the base's, and the stored model equals the
     base model with `downstream` excluded. Then set `downstream`,
     `_store_version` and `_store_raw` from the row and upsert the re-serialized
     session. Otherwise keep today's handling.
   - Red: `test_outcome_event_during_a_run_is_stored` (reject, re-run, record an
     event while parked: run succeeds, `downstream` stored, status
     `processed`). Also: two copies each folding a different event, the second
     raises `StaleSessionError`; a change to any other field still raises.
   Deps: none
   Traps: a writer that changed `downstream` must never adopt the stored one.
   Skills: none

3. A live emit lease protects the row.
   - `apps/web-server/server/jobstore/store.py` 573-600 (`_reclaim_on`): import
     `PlanSessionRow` from `.plan_session_models`; add
     `~exists(...)` for a row with `session_id == JobState.job_id` and
     `emit_lease_until > now`, where `now` is `func.now()` on PostgreSQL and
     `func.datetime("now")` on SQLite (as `PlanSessionStore._now_and_until`).
   - Red: `test_no_run_is_granted_while_a_live_emit_lost_its_row` (live emit
     parked in `gh`, `store.heartbeat(sid, ttl_seconds=-1)`, `process_async`
     raises `EmitInProgressError`; the emit records every child and the row ends
     `emitted`). Also: an expired row with an expired emit
     lease is still reclaimed.
   Deps: none
   Traps: tests that build the schema with `JobState.metadata.create_all` get
   `plan_sessions` from this import; run them. The clock is the database's.
   Skills: none

4. The emit stops when its lease is gone.
   - `service.py` 116-118: add a `_EMIT_LEASE` context variable
     `(session_id, owner)`. `_emit_lock` 2956-2962 sets it around `yield` when it
     took a lease, and resets it.
   - Add `_confirm_emit_lease(session_id)`: no value for this session, return;
     else `renew_emit_lease(sid, owner, _emit_lease_ttl())`; False or an
     exception raises `EmitInProgressError`.
   - `_emit` 3490-3493: wrap `gh` when `not dry_run` so `create_issue` confirms
     first and every other attribute passes through.
   - `_emit_contract` 3726-3746 (`on_signed`): confirm first.
   - Red: `test_emit_stops_when_its_lease_lapsed`
     (`PFACTORY_EMIT_LEASE_TTL_SECONDS=1`, gate after the first child for more
     than 2 s: no further issue, epic and child recorded, not `emitted`; a second
     emit creates only the rest); `test_lapsed_lease_sends_no_handoff` (fake
     `http` sees no POST).
   Deps: none
   Traps: the error text must not match `_is_retryable` in
   `emit/github_emitter.py`, or it is retried. SQLite lease times have whole
   seconds.
   Skills: none

5. Retry a refused first setup; never publish a dropped plan.
   - `service.py` 146: add `bootstrap_owed: bool = False`. `_store` 1047 (or
     `ingest_text` 1084) sets it to `issue_stage_requested`.
   - `bootstrap_issue_stage` 2998-3070: move the body to
     `_bootstrap_issue_stage`; the public method re-raises
     `EmitInProgressError` and `StaleSessionError` untouched, and on any other
     exception, if `bootstrap_owed` and no `stage_state`, saves it False
     (suppressing `PlanServiceError`) and re-raises.
   - In the body: after 3008, return the session if `session.discard` or status
     is `discarded` or `rejected`. After the hold at 3019, re-read and check
     again; when `discard` is set but the status is not `discarded`, restore it
     and save before returning.
   - `apps/web-server/server/background/stage_poller.py` 40-52: bootstrap also
     when `session.bootstrap_owed and not session.stage_state` (check before the
     `isinstance(raw, dict)` skip), with the same exception handling.
   - Red: `test_setup_refused_by_a_holder_is_retried_by_the_poller` (hold the
     row, bootstrap raises, release, `poll_active_issue_stages(svc)` publishes);
     `test_failed_setup_is_not_retried` (provider error, two sweeps, one
     attempt); `test_dropped_plan_gets_no_draft_pr` (reject and discard after
     the first run, discard before it).
   Deps: none
   Traps: the poller reads `ISSUE_STAGES_ENABLED`; set it in the test. Do not
   write anything on a busy refusal.
   Skills: none

6. `CHANGELOG.md`, under Unreleased, Bug Fixes: one entry for #1234 naming the
   30-minute recovery time.
   Deps: 1, 2, 3, 4, 5
   Traps: none
   Skills: none

## Post-merge

1. Release with the usual PFactory flow. No migration. During the rollout old
   replicas still reclaim the old way; avoid live emits until all are replaced.

## Tests

From the repository root:

```bash
P=/mnt/code/Source-home/GitHub/PFactory/apps/web-server/.venv/bin/python
run() { env -u DATABASE_URL PYTHONDONTWRITEBYTECODE=1 "$P" -m pytest -p no:cacheprovider -q "$@"; }

run tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py
run tests/test_contract_events_feedback.py tests/test_issue_stage_machine.py \
    tests/test_emit_resumable.py tests/test_jobstore_state.py \
    tests/test_plan_orphan_sweep.py tests/test_ingest_approved.py
run tests
```

All pass. These are slow: six of these files (236 tests) took 14 minutes on this
venv, so run them in the background. For PostgreSQL, set `ROW_WRITES_TEST_DB_URL` to a throwaway database
for the first file. CI's lint and type ratchets must add no new findings.

## Rollback

Revert the merge commit. No data to undo: `bootstrap_owed` is ignored by the old
code.

## Deviations

None yet.

## Evidence

## Review triage
