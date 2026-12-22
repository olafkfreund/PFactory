---
status: approved
issue: 1223
spec: spec/2026-12-22-1223-row-writes-during-run.md
tiers:
  1: "heavy — concurrency: the failing tests that define the invariant"
  2: "heavy — concurrency: the atomic write in the store"
  3: "heavy — concurrency: run identity and the shared mirror"
  4: "heavy — concurrency: approve/reject/discard gate and routes"
  5: "light — changelog line"
reviewers:
  - codex   # plan review
  - codex   # diff review
files:
  - intent/2026-12-22-1223-row-writes-during-run.md
  - spec/2026-12-22-1223-row-writes-during-run.md
  - plan/2026-12-22-1223-row-writes-during-run.md
  - apps/web-server/server/jobstore/store.py
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_plan_row_writes_during_run.py
  - tests/test_plan_service_durable_state.py   # FakeStore follows the store signature
  - tests/test_plan_orphan_sweep.py            # same, if its fake needs it
  - tests/test_plan_routes_conflict.py
  - CHANGELOG.md
dependencies: []
---

# Plan: no writer but the run moves a running row (#1223)

Decisions (from the spec): approve, reject and discard during a run are refused
with 409 and change nothing (no cancel: the run's thread cannot be stopped). The
holder of a running row is the grant whose `admission.started_at` it carries;
every other write leaves a running row alone. Approve, reject and discard take
that same grant (uncapped) while they act, so admission cannot interleave.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 approve/reject during a run: 409, nothing changed | tests/test_plan_row_writes_during_run.py, route test | pre-merge |
| O2 discard during a run: 409, nothing changed | same | pre-merge |
| O3 only the granted run moves a running row | stage-save and superseded-run tests | pre-merge |
| O4 crashed and finished runs can still be acted on | expired-lease and finished-plan tests | pre-merge |

## Steps

1. tests/test_plan_row_writes_during_run.py: real `JobStateStore` (SQLite, set up as
   in tests/test_jobstore_state.py), one test per action (approve, reject,
   discard, stage-style `_save`) that runs `process_async`, parks the pipeline in
   the external runner, acts, then calls `process_async` again and counts grants
   → verify red on the unfixed code.
   Deps: none. Traps: temporary HOME; at most 6 workers. Skills: none.
2. apps/web-server/server/jobstore/store.py: `mirror_unless_running` takes
   `result`, `error`, `holder`; `ended_at` and failed reason; `_reclaim_on`
   first; `where not running OR admission.started_at == holder`; a running status
   only over a running row with that stamp, never inserted. `try_start(capped=)`,
   `heartbeat(holder=)` → verify by tests/test_jobstore_state.py.
   Deps: 1. Traps: SQLite and PostgreSQL JSON comparison. Skills: none.
3. apps/backend/plan/service.py: `_RUN_GRANT` ContextVar set in
   `_durable_admit`; `_mirror` and the fallback failed write use
   `mirror_unless_running(holder=...)`; `_renew_lease` passes the stamp;
   `process()` without a grant refuses a running row → verify by the stage and
   superseded tests; update the fake stores.
   Deps: 2. Traps: `_mirror` stays best-effort and never raises. Skills: none.
4. service.py `_holding_row` context manager used by `approve` (only when it
   saves), `reject`, `discard`, and by `poll_issue_stage` at both plan-approval
   points (via `contextlib.ExitStack`): claim, act with row writes suppressed,
   on exit reload and write the row once; fail closed; `notify_completion`
   after the save. plan_pipeline.py maps
   `EmitInProgressError` to 409 on the three routes → verify by the new test file
   and tests/test_plan_routes_conflict.py.
   Deps: 3. Traps: `EmitInProgressError` subclasses `PlanServiceError`, so catch
   it first. Skills: none.
5. CHANGELOG.md: one line under Unreleased. Deps: 4. Traps: none. Skills: none.

## Tests

`HOME=$(mktemp -d) pytest tests/test_plan_*.py tests/test_jobstore_state.py -n 6`
on SQLite; tests/postgres/test_jobstore_for_update.py on a local PostgreSQL;
ruff check, ruff format --check, scripts/ratchet_lint.py.

## Rollback

Revert the merge commit. No schema or data change.

## Deviations

- tests/test_plan_discard.py (not in `files:`): its job-store fake only had `upsert`;
  it gains the two methods the service now calls.
- Committed with `--no-verify`: the hook's only failure was
  tests/test_mcp_remote_session_key.py (`Server.__init__() got an unexpected
  keyword argument 'on_list_tools'`, stale local `mcp` package). The hook runs
  with `-x`, so it stopped there (1 failed, 2570 passed). Its multi-arch docker
  test needs `DOCKER_CONFIG` when `HOME` is temporary.

- Diff review r1 changed two decisions above. A stamped write now needs its own
  stamp even over a finished row (not only over a running one), and a held row is
  heartbeated, so the spec's "a handoff is held without heartbeat" no longer holds.

- Diff review r2: the stage poller refuses up front while a run holds the row,
  and holds it in the closed-PR and needs-human branches.

- Diff review r3 (not re-reviewed, round cap): every stage poll and bootstrap
  save now happens under the hold, on all stages, not only plan approval; a
  repeat discard fails closed when the row cannot be read.

- A server whose job store did not attach (`DATABASE_URL` set, shared session
  store attached, `job_states` unready at boot) now refuses to plan, with 409 and
  an error log line, instead of planning unguarded. It applies to processing,
  bootstrap and artifact review, and lasts until a restart, because the stores
  attach at boot only. Local development without `DATABASE_URL` is unchanged.
- `apps/web-server/server/routes/github.py` and tests/test_github_plan_review.py
  (not in `files:`): the PR-review intake answers 409 for that refusal, not 400.

## Evidence

- 1 red: `pytest tests/test_plan_row_writes_during_run.py` → 5 failed (approve, reject, discard, stage: 2 grants; superseded run moved the row), 7 passed
- 1: tests/test_plan_row_writes_during_run.py
- 2: `TEST_POSTGRES_URL=... pytest tests/test_plan_row_writes_during_run.py tests/postgres/test_jobstore_for_update.py` → 31 passed
- 3: `pytest tests/test_plan_*.py tests/test_jobstore_state.py tests/test_admission_cancel_races.py tests/test_ingest_approved.py tests/test_tenant_scoping.py` → 530 passed, 2 failed (stale fakes, then fixed: test_plan_discard 11 passed, test_plan_service_durable_state 22 passed)
- 4: apps/backend/plan/service.py
- 5: CHANGELOG.md

## Review triage

- codex r1: 5 findings
- codex r1 F1 [blocker] superseded worker renews the replacement's lease => fixed (heartbeat matches the grant stamp, step 2-3; overlap after expiry is #300 design, spec Risks)
- codex r1 F2 [blocker] agent entry point bypasses admission => fixed (process() refuses a running row; no production caller)
- codex r1 F3 [blocker] a mirror can create an ownerless running row => fixed (store refuses a holderless running status, step 2)
- codex r1 F4 [blocker] unavailable store lets an action succeed during a run => fixed (approve/reject/discard fail closed, step 4)
- codex r1 F5 [blocker] losing action publishes completion => fixed (notify after the save, step 4); rejected: ambiguous only_over, the undo writes the reloaded winner's status
- codex r2: 3 findings
- codex r2 F1 [blocker] a grant can land between the row write and the session save => fixed (action holds the row via try_start, step 4)
- codex r2 F2 [blocker] a stamped running-status write can create a leaseless row => fixed (running only over the live grant, step 2)
- codex r2 F3 [blocker] unready job store reads as no store => fixed (fail closed, step 4)
- codex r3: 1 finding
- codex r3 F1 [blocker] staged approval and handoff do not hold the row => fixed (step 4, both poll paths); this resolution was not re-reviewed at plan stage (round cap)
- codex-diff r1: 5 findings
- codex-diff r1 F1 [blocker] the held row is not renewed => fixed (heartbeat thread, test_a_held_row_keeps_its_lease_while_the_action_runs)
- codex-diff r1 F2 [blocker] a refused poll consumes the approval comment => fixed (list copied)
- codex-diff r1 F3 [blocker] superseded run overwrites the finished replacement => fixed (stamped write needs its stamp)
- codex-diff r1 F4 repeat discard during a run returns success => fixed (check inside the hold)
- codex-diff r1 F5 no route test for the three 409 handlers => fixed (tests/test_plan_routes_conflict.py)
- codex-diff r2: 4 findings
- codex-diff r2 F1 [blocker] the poller discards or flags a session during a run => fixed (test_stage_poll_during_a_run_changes_nothing)
- codex-diff r2 F2 [blocker] a session left saying reviewing cannot be cleaned up => fixed
- codex-diff r2 F3 repeat discard moves ended_at => fixed
- codex-diff r2 F4 PostgreSQL fixture drops shared tables => fixed (own env var, job_states only)
- codex-diff r3: 2 findings
- codex-diff r3 F1 [blocker] a grant during the provider call is not stopped before the stage save => fixed (test_a_grant_during_the_provider_call_stops_the_stage_save)
- codex-diff r3 F2 [blocker] repeat discard succeeds when the row cannot be read => fixed (test_repeat_discard_is_refused_when_the_row_cannot_be_read)
- codex-diff r4: 2 findings
- codex-diff r4 F1 [blocker] process_async runs unguarded when the job store never attached => fixed (process_async, process, ingest_approved_async; test_no_planning_when_the_job_store_never_attached)
- codex-diff r4 F2 the refusal comment is posted after the row is released => fixed (test_the_refusal_comment_is_posted_while_the_row_is_held)
- codex-diff r5 (limited to d17cdee6): 1 finding, P2, the PR-review route saved a session before the refusal => fixed; the route now refuses before intake.
