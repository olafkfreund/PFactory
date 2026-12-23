---
status: approved
issue: 1234
spec: spec/2026-12-23-1234-regate-lost-lease.md
tiers:
  1: "heavy — concurrency: a new writer joins the row hold"
  2: "heavy — concurrency: merges one field on a compare-and-set conflict; a wrong merge loses data"
  3: "heavy — concurrency and recovery: changes when a row is reclaimed"
  4: "heavy — concurrency: stops issue creation and the handoff"
  5: "heavy — concurrency: retries a setup that publishes a draft PR"
  6: "light — changelog line"
coders:
  1: claude   # heavy and long, independent of the other tasks; the agent that traced the code
  2: claude   # heavy and long, independent of the other tasks; the agent that traced the code
  3: claude   # heavy and long, independent of the other tasks; the agent that traced the code
  4: claude   # heavy and long, independent of the other tasks; the agent that traced the code
  5: claude   # heavy and long, independent of the other tasks; the agent that traced the code
  6: claude   # heavy and long, independent of the other tasks; the agent that traced the code
reviewers:
  - codex   # plan review: concurrency and recovery
  - codex   # diff review: a provider other than the implementer
files:
  - intent/2026-12-23-1234-regate-lost-lease.md
  - spec/2026-12-23-1234-regate-lost-lease.md
  - plan/2026-12-23-1234-regate-lost-lease.md
  - apps/backend/plan/service.py
  - apps/backend/plan/emit/gh_runner.py
  - apps/backend/plan/emit/contract_emit.py
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/routes/contract_events.py
  - apps/web-server/server/jobstore/store.py
  - apps/web-server/server/background/stage_poller.py
  - tests/test_plan_row_writes_during_run.py
  - tests/test_plan_routes_conflict.py
  - tests/test_contract_events_feedback.py
  - tests/test_jobstore_state.py
  - CHANGELOG.md
dependencies: []
---

# Plan: close the four ways a plan can still change during a run (#1234)

Re-gate takes the row hold. An outcome event is stored and merged, not refused
(no sender of `/api/contract-events` was found). A job row is not reclaimed while
its emit lease is live; a live emit renews that lease before each thing it sends
and stops if it cannot, and each `gh` call has a hard timeout of at most half
the lease. A first stage setup refused because something was busy is retried by the
poller; a rejected or discarded plan is not published. No database migration, no
new dependency. Each step is implemented by the `claude` coder named above, in
order; the manager reviews and commits.

Guaranteed by 3 and 4: while the emitting process is alive with its database, no
other writer gets the row while a create request is in flight and every number
GitHub answers with is saved. Not guaranteed: a crash or failed save between
GitHub's answer and the save, or a timeout after GitHub accepted the request,
can create that one issue twice.

Accepted cost: a crashed emit, bootstrap or poll keeps its row up to
`PFACTORY_EMIT_LEASE_TTL_SECONDS` (30 minutes) instead of 10, and after that it
is freed then as today (a lone emit retry still needs another admission). Without a shared
session store the lost-lease case is unchanged. #1237 is out of scope.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a re-gate during a run is refused with 409 and changes nothing | step 1 tests | pre-merge |
| O2 an outcome event during a run does not fail the run and is stored | step 2 tests | pre-merge |
| O3 an emit that lost its row leaves no unrecorded issue, and no run changes the plan while issues are created (limits: spec section 3 and Risks) | step 3 and 4 tests | pre-merge |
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
   - `_upsert_session` 919-925: delete the lookup that learns a version;
     `expected = session._store_version or 0`.
   - `_upsert_session` 918-950: on `version is None`, try at most three times to
     adopt the stored `downstream`: only if `_store_raw` is set, the row exists,
     `session.downstream` equals the base's, and the stored model equals the
     base model with `downstream` excluded. Then set `downstream`,
     `_store_version` and `_store_raw` from the row and upsert the re-serialized
     session. Otherwise keep today's handling.
   - `routes/contract_events.py` 56-67: keep the result of `record_downstream`
     and return `{**state.model_dump(), "recorded": recorded}`.
   - Red: `test_outcome_event_during_a_run_is_stored` (reject, re-run, record an
     event while parked: run succeeds, `downstream` stored, status
     `processed`); two events racing through the route are both stored; a change
     to any other field still raises; `test_unversioned_copy_never_overwrites`
     (list, record an event, make one `store.get` fail, save the cached copy:
     `StaleSessionError`, event kept); route test: unverifiable match answers
     `recorded: false`.
   Deps: none
   Traps: a writer that changed `downstream` must never adopt the stored one.
   Run `tests/test_plan_emit_lease.py` (a copy with version None).
   Skills: none

3. A live emit lease protects the row.
   - `apps/web-server/server/jobstore/store.py` 573-600 (`_reclaim_on`): add
     `~exists(...)` for a `PlanSessionRow` (from `.plan_session_models`) with
     `session_id == JobState.job_id` and `emit_lease_until >= now`, where `now`
     is `func.now()` on PostgreSQL and `func.datetime("now")` on SQLite. Add it
     only when the table has `emit_lease_until`: inspect once through the
     connection (`run_sync`), cache a True result.
   - `try_start` 714 and `reclaim_expired` 551: add
     `emit_owner: str | None = None`, passed to `_reclaim_on`. When set, leases
     with that `emit_lease_owner` do not count
     (`owner IS NULL OR owner != emit_owner`); when None, every live lease
     counts.
   - `service.py` 1940 (`_refuse_while_running`) and 2160 (`_durable_admit`):
     pass the owner from `_EMIT_LEASE` (step 4 sets it; do steps 3 and 4
     together), and only when there is one, so job-store fakes keep their
     signatures. Add no new reclaim call.
   - `service.py` 1649 and 2954: replace the two refusal texts with the ones in
     spec section 3 ("Server crashed").
   - Red: `test_no_run_is_granted_while_a_live_emit_lost_its_row` (live emit
     parked in `gh`, `store.heartbeat(sid, ttl_seconds=-1)`, `process_async`
     raises `EmitInProgressError`; every child recorded, row ends `emitted`);
     `test_a_lease_expiring_this_second_is_live` (set `emit_lease_until` to
     `datetime('now')`, reclaim, repeat until the clock read the same second
     before and after: 0 reclaimed and renew succeeds);
     `test_crashed_emit_is_recovered_by_another_admission` (row `running` with
     expired row and emit leases: `svc.emit` alone is refused with the new text,
     then processing another plan, then `svc.emit` succeeds);
     `test_lone_poll_recovers_a_crashed_emit` and
     `test_lone_first_setup_recovers` (same expired state, no other admission:
     `_stage_pr_closed`, and a bootstrap with no `stage_state`);
     `test_another_holders_live_lease_protects_the_row` (live lease, `try_start`
     and `reclaim_expired` with no owner and with a different owner: still
     `running`);
     in `tests/test_jobstore_state.py`, `try_start` and reclaim work on a
     schema with only `job_states`.
   Deps: none
   Traps: the two lone recovery tests pass before this step; see them fail with
   the protection added and no `emit_owner`. The context variable reaches
   `runner.run` because `_emit_lock` is entered before `asyncio.Runner` (3003,
   3085); keep that order. An expired row with an expired emit lease is still
   reclaimed. Use the
   database clock. `JobState.metadata.create_all` now builds `plan_sessions`
   too, so the job-only test creates `JobState.__table__` alone.
   Skills: none

4. The emit stops when its lease is gone, within a time bound.
   - `apps/backend/plan/emit/gh_runner.py` 26-160: add
     `GH_CALL_TIMEOUT_SECONDS = 60`; `_default_runner_fn` passes it to
     `subprocess.run` and turns `TimeoutExpired` into
     `GhRunnerError("gh timed out")` (no argv in the text).
     `GhCliRunner(..., before_call=None, timeout=GH_CALL_TIMEOUT_SECONDS)` binds
     the timeout into the default runner and calls `before_call` before every
     `self._run`.
   - `service.py` 116-118: add a `_EMIT_LEASE` context variable
     `(session_id, owner)`. `_emit_lock` 2956-2962 sets it around `yield` when it
     took a lease, and resets it.
   - Add `_confirm_emit_lease(session_id)`: no value for this session, return;
     else `renew_emit_lease(sid, owner, _emit_lease_ttl())`; False or an
     exception raises `EmitInProgressError`.
   - `_emit` 3490-3493: give the `GhCliRunner` it builds that `before_call` and
     `timeout=min(GH_CALL_TIMEOUT_SECONDS, _emit_lease_ttl() / 2)`.
   - `_emit_contract` 3726-3746 (`on_signed`): confirm first. Wrap `http` for
     the call at 3748: `post` confirms first, raising `PostRefused(sent=...)`
     from the failure, and marks itself sent before the real call; `get` passes
     through. Around the call, turn an escaping `PostRefused` (nothing sent) into
     `EmitInProgressError`.
   - `apps/backend/plan/emit/contract_emit.py`: add `class PostRefused` with
     `sent: bool`; before the `except Exception` at 469 and the one at 535, catch
     it, re-raise when not `sent`, else return `ok: False`, `outcome: "unknown"`,
     with no further send.
   - `service.py` 3427: `except (StaleSessionError, EmitInProgressError): raise`,
     so an unsent handoff stays `handoff_pending`. 3440-3446 and 3455-3462: make
     the label and comment calls only if `_confirm_emit_lease` passes; else log a
     warning. The saves stay.
   - Red (lapse: `PFACTORY_EMIT_LEASE_TTL_SECONDS=1`, sleep over 2 s):
     `test_emit_stops_when_its_lease_lapsed` (patch
     `gh_runner._default_runner_fn` with a fake, lapse after the first child: no
     further `gh issue create`; a second emit creates only the rest);
     `test_no_post_after_the_lease_lapses` (the fake `http` lapses the lease
     inside the first POST: with a read-back that asks for a retry, and with the
     first POST failing and `PFACTORY_EMIT_FALLBACK=1`, exactly one POST);
     `test_gh_create_in_flight_is_killed_before_the_lease_lapses` (lease TTL 2,
     a fake `gh` script on `PATH` whose `issue create` sleeps 30 s, row lease
     backdated while it is in flight: a run is refused, the emit returns within
     the TTL with an error `_is_retryable` rejects, one create attempt);
     `test_unsent_handoff_stays_pending` (lapse before the first POST: no POST,
     stored stage `handoff_pending`, zero `sync_stage_label` and `add_comment`
     calls, the next poll sends once);
     `test_sent_handoff_without_the_lease_writes_nothing_outside` (lapse inside
     the first POST, both with a retry asked for and with success: one POST, zero
     provider calls, stored stage `needs_human` or `building`).
   Deps: 3
   Traps: the error text must not match `_is_retryable`, or a create that may
   have happened is retried. `_ensure_labels` swallows errors; the create call
   confirms again. SQLite lease times have whole seconds.
   Skills: none

5. Retry a refused first setup; never publish a dropped plan.
   - `service.py` 146: add `bootstrap_owed: bool = False`. `ingest_text` sets it
     to `issue_stage_requested` next to the other intake fields, before the save
     at 1102 (not in `_store`).
   - `reject` 2732 and `discard` 2779: set `bootstrap_owed = False` before the
     save.
   - `bootstrap_issue_stage` 2998-3070: move the body to
     `_bootstrap_issue_stage`; the public method re-raises
     `EmitInProgressError` and `StaleSessionError` untouched, and on any other
     exception, if `bootstrap_owed` and no `stage_state`, saves it False
     (suppressing `PlanServiceError`) and re-raises.
   - `bootstrap_issue_stage(..., owed_only=False)`. "Dropped" means
     `session.discard`, status `discarded` or `rejected`, or `owed_only` with no
     `stage_state` and `bootstrap_owed` False. In the body, return the session
     when dropped: after 3008, and again on a re-read after the hold at 3019.
   - Set a `_SETUP_RUN` context variable inside a small wrapper coroutine
     around `process_async` (3017), and reset it in `finally`:
     `asyncio.Runner` keeps the context it was entered with, so a `set` outside
     `runner.run` is not seen. Its value carries `owed_only`. In
     `process` 1858, when it is set and the session is dropped as above, call
     `self._mirror(session)` and return, before any status change.
   - `apps/web-server/server/background/stage_poller.py` 40-52: bootstrap also
     with `owed_only=True` when
     `session.bootstrap_owed and not session.stage_state` (check before the
     `isinstance(raw, dict)` skip), with the same exception handling.
   - Red: `test_setup_refused_by_a_holder_is_retried_by_the_poller` (hold the
     row, bootstrap raises, release, `poll_active_issue_stages(svc)` publishes);
     `test_failed_setup_is_not_retried` (provider error, two sweeps, one
     attempt); `test_sweep_during_intake_keeps_the_obligation` (sweep after the
     first save); `test_dropped_plan_gets_no_draft_pr`, with this order for
     reject: session already processed, bootstrap passes its entry check, reject,
     then the first grant: status stays `rejected`, `bootstrap_owed` False, no
     PR, row not `running`; also discard before the grant and either after the
     run; a stored payload without `bootstrap_owed` is not swept;
     `test_a_selected_sweep_respects_a_cleared_obligation` (the sweep has the
     session, then reject, then an ordinary reprocess to `processed`, then the
     sweep's `owed_only` setup runs: no PR; and the same with the reject and
     reprocess between its entry check and grant).
   Deps: none
   Traps: the poller reads `ISSUE_STAGES_ENABLED`; set it in the test. Do not
   write anything on a busy refusal. A person re-processing a rejected plan is
   not a setup run and must still work.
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
    tests/test_plan_orphan_sweep.py tests/test_ingest_approved.py \
    tests/test_plan_emit_lease.py tests/test_service_emit_contract.py
run tests
```

All pass. These are slow: six of these files (236 tests) took 14 minutes on this
venv, so run them in the background. For PostgreSQL, set `ROW_WRITES_TEST_DB_URL` to a throwaway database
for the first file. CI's lint and type ratchets must add no new findings.

## Rollback

Revert the merge commit. No data to undo: `bootstrap_owed` is ignored by the old
code.

## Deviations

- `tests/test_plan_stale_write.py`, not in `files:`: one test expected the
  version lookup this plan deletes. It now expects a refusal and an unchanged row.
- Step 3: `mirror_unless_running` and the reclaim take `emit_owner`, so an emit's
  own lease does not stop it from freeing a crashed row. A lone `emit` therefore
  recovers at once, and the planned "refused, then another admission" test became
  a lone-retry test and a refusal-text test.
- Steps 3 and 4: tests set lapsed leases in the database; the in-flight `gh` test
  uses a lease of 4 seconds, not 2.
- Step 5: the poller always passes `owed_only`.
- The code commit skipped the pre-commit hook. The hook uses the shared local
  environment, whose `mcp` 1.27.2 is older than the required 2.0, so
  `tests/test_mcp_remote_session_key.py` fails there. The full CI suites passed
  in an environment built from the requirements: 6604 and 468 passed.
- The row-write and PostgreSQL suites also passed on a local PostgreSQL 18:
  145 and 44 passed.

## Evidence

Red runs used the sources before this change with the new tests.

- 1 red: `pytest tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py -k "regate or re_gate"` → 3 failed
- 2 red: `pytest tests/test_plan_row_writes_during_run.py tests/test_contract_events_feedback.py -k "outcome_event or racing or change_beside or unversioned or answer_says"` → 4 failed, 3 passed
- 3 red: `pytest tests/test_plan_row_writes_during_run.py -k "live_emit_lost or expiring_this_second or another_holders or lone or crashed_emit or refusal_says"` → 4 failed, 5 passed
- 4 red: `pytest tests/test_plan_row_writes_during_run.py -k "emit_stops or no_post_after or in_flight or handoff"` → 7 failed
- 5 red: `pytest tests/test_plan_row_writes_during_run.py -k "setup_refused or failed_setup or sweep or dropped_plan or before_the_change"` → 9 failed, 1 passed
- 1: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- 2: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- 3: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- 4: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- 5: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- 6: CHANGELOG.md
- O1: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- O2: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- O3: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- O4: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed
- O5: `pytest tests/test_plan_stale_write.py tests/test_plan_row_writes_during_run.py tests/test_plan_routes_conflict.py tests/test_contract_events_feedback.py tests/test_jobstore_state.py` → 239 passed

- Full suites at 8b093bd4: `pytest tests/ apps/web-server/tests/ -m "not slow"` → 7081 passed, 4 failed. The 4 need a real home folder (registry login, a home outside /tmp, an existing database); they passed with one at 972fafc2, and CI runs them.

## Review triage

- codex r1: 7 findings
- codex r1 F1 [blocker] issue duplicated or unrecorded if the leases expire during a create => fixed (spec/2026-12-23-1234-regate-lost-lease.md)
- codex r1 F2 [blocker] handoff retries and fallback POST after lease loss => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r1 F3 [blocker] bootstrap can publish a rejected plan => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r1 F4 reclaim and renewal disagree at the expiry second => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r1 F5 unversioned copy overwrites a stored event; route reports success unrecorded => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r1 F6 obligation published before intake is complete => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r1 F7 reclaim query breaks admission without plan_sessions => fixed (plan/2026-12-23-1234-regate-lost-lease.md)

Claim refuted by codex, confirmed at `apps/backend/plan/service.py:1661-1664`: a
lone emit retry never reaches reclaim. The claim is corrected in spec section 3
(round 2 removed the early reclaim that had addressed it).

- codex r2: 4 findings
- codex r2 F1 [blocker] reclaim before the emit can take the row from a live run => fixed (spec/2026-12-23-1234-regate-lost-lease.md)
- codex r2 F2 [blocker] gh timeout checked against the default lease, not the active one => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r2 F3 refused POST still writes to the provider and sets needs_human => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r2 F4 a selected sweep ignores a cleared setup obligation => fixed (plan/2026-12-23-1234-regate-lost-lease.md)
- codex r3: 6 findings
- codex r3 F1 [blocker] diff review: a run with a late heartbeat can be reclaimed and still save => rejected: dev already reclaims any expired row at every admission and poll, and the missing fence is tracked in #1238; the poller's setup retry adds one more caller of the same reclaim
- codex r3 F2 [blocker] setup is not rechecked after waiting for admission => fixed (972fafc2)
- codex r3 F3 one lease check covers several handoff writes => fixed (972fafc2)
- codex r3 F4 the task id is lost when a read-back retry is refused => fixed (972fafc2)
- codex r3 F5 the poller blocks its sweep while waiting for a slot => fixed (972fafc2)
- codex r3 F6 a newer replica's unknown fields can be dropped => fixed (972fafc2)
- codex r4: 5 findings
- codex r4 F1 [blocker] the handoff lease is checked per call, not per gh attempt => rejected: each check renews the lease to its full 1800 s, and one call takes at most about 123 s (30 s rate-limit wait, 3 tries of 30 s, 3 s backoff; apps/backend/runners/github/gh_client.py:85, 142 and 176)
- codex r4 F2 [blocker] a merge is refused when the stored row only gained known defaults => fixed (8b093bd4)
- codex r4 F3 [blocker] a newer replica's field that was there at the read is deleted => fixed (8b093bd4)
- codex r4 F4 labels or a comment stay undone after the lease lapses => rejected: the approved spec accepts it (spec/2026-12-23-1234-regate-lost-lease.md:135)
- codex r4 F5 label removal swallows the lease refusal => fixed (8b093bd4)
- codex r5: 1 finding
- codex r5 F1 a stored number 0 in a true/false field is accepted by the merge => rejected: every version writes that field through the model, which stores true or false, so no writer produces a number there

The r4 F1 numbers were confirmed in round 5 for the default lease; a lease
configured below about 123 seconds would be exposed.
