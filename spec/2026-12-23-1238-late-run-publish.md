---
status: approved
issue: 1238
author: olafkfreund
intent: intent/2026-12-23-1238-late-run-publish.md
---

# Spec: a superseded run no longer writes a plan, and a rejected plan is no longer published

## Design

### 1. The grant check and the session write are one transaction (O1)

Both tables are in one database (`DATABASE_URL`): `job_states` (job store) and
`plan_sessions` (session store). So the session store does both in the
transaction it already opens.

- `PlanSessionStore.upsert` / `_upsert_coro`
  (`jobstore/plan_session_store.py:111-167`) take `holder: str | None`. When
  set, the first statement of the transaction is:

  ```sql
  UPDATE job_states SET job_id = job_id  -- SQLAlchemy also bumps updated_at
   WHERE job_id = :sid AND (admission ->> 'started_at') = :holder
  ```

  No row matched: return `None`, write nothing.
- `PlanService._upsert_session` (`plan/service.py:997` on) passes
  `holder=_holder(sid)` when there is one. `SessionStore.upsert` (line 590)
  and `tests/fake_session_store.py` accept it.
- `None` already means "lost compare-and-set": the cache reloads and
  `StaleSessionError` is raised. No new error path. Every caller handles it
  already (`process()`, the holding actions, their routes).

Why nothing slips between:

- **PostgreSQL:** the `UPDATE` holds the job row lock until commit. A new grant
  (`try_start`: `SELECT ... FOR UPDATE`) and the reclaim `UPDATE` wait for it.
  If the grant commits first, our `UPDATE` waits, re-reads the row, finds a
  new `started_at` and matches nothing (READ COMMITTED). The job row is locked
  before the session row, and no path locks them the other way round.
- **SQLite:** the `UPDATE` takes the database write lock until commit, so no
  grant can commit between it and the session write.

A reclaim leaves `admission.started_at` in place; only a new grant replaces it.
So a late run that nobody replaced still saves (intent question 2).

**Stale error text:** `JobStateStore.mirror_unless_running`
(`jobstore/store.py`, the `values |=` line) adds `error=None` for a stamped
write whose lifecycle is not `failed`.

**Setup callbacks:** `_bootstrap_issue_stage` runs `bootstrap_intent_pr` on an
`asyncio.Runner` whose context was taken before the hold, so its two save
callbacks carry no grant. Run it with `context=copy_context()` (Python 3.12).
`poll_issue_stage` saves only outside its runner.

### 2. A "rejected, text unchanged" mark (O2, O3, O4)

- New field `PlanSession.rejected_text: str | None = None`. It holds the
  authored text at reject time: title, description and criteria texts, through
  `_canonical`. Not `compute_hash()`: that includes the repository commit, so
  reprocessing the same text after a push would lift the reject.
- The field lives in the session JSON. Old payloads load as `None`. No
  migration.
- **Set:** `reject` (line 2871), next to `bootstrap_owed = False`. Also at the
  start of `process()` when the status is `rejected` and there is no mark (a
  plan rejected before the upgrade).
- **Blocks:** `_dropped` (line 134) also returns True when the mark is set. Its
  three callers (`process()` in a setup, and twice in
  `_bootstrap_issue_stage`) cover the poller, the intake spawn and redelivery.
  `stage_poller.py` does not change.
- **Lifted:** in one place, a successful `process()`, when the authored text now
  differs. If the plan is staged and has no `stage_state`, it then sets
  `bootstrap_owed = True`, so the poller does the setup (O4). A
  `bootstrap_pending` plan is picked up by the poller as today.

Routes that change the text need no extra code; the next processing sees it:
`POST /process` with edits and `apply-suggestions` (both `update_plan`), and
the stage poll's re-ingest of the reviewed spec.

Must not lift it, and do not: `process` without edits, `re-gate`, `approve`, `access/approve`,
`waive`, `emit`, `emit-contract`, redelivery of the issue, the poller. None
changes the authored text. An edit alone does not lift it either: the edited
text has not been processed.

## Orders of events

| Order | Result | Enforced by |
|---|---|---|
| Lease lapses, reclaim, new grant, old run finishes | old run: conflict, writes nothing; new run finishes | guard, row lock |
| Same, old run finishes before the new grant | saved; the new run reads it | same transaction |
| Lease lapses, reclaim, no new grant | saved, row back to `review`, error cleared | `started_at` unchanged |
| Superseded approve/reject/discard hold saves | refused, 409 | same guard |
| Two replicas | the database row lock | guard |
| Killed mid-write | the transaction rolls back | database |
| Reject, reprocess same text, poller or delayed spawn or redelivery | no PR | `_dropped` |
| Reject, edit, poller | no PR yet | mark still set |
| Reject, edit, reprocess | mark lifted, PR opened by the poller | `process()` |
| Reprocess of edited text fails | mark stays | lifted only on success |

## Alternatives rejected

- **Renew the lease, then write** (like `_confirm_emit_lease`): two steps; a
  reclaim fits between them.
- **A condition in the session `UPDATE` (`EXISTS`)**: does not lock the job row
  on PostgreSQL.
- **Clear the mark in each editing route**: more places, and a new route could
  forget.
- **Read `review.human_approval`**: reprocessing replaces the review.

## Risks and rollback

- Without the shared session store there is no guard. That needs a database
  with `plan_sessions` missing; #1234 has the same limit.
- Old replicas in a rolling deploy drop the new field when they write.
- A plan rejected **and** reprocessed before the upgrade cannot be recognised.
- A row that returns to `review` keeps the reclaim's `ended_at`.
- A plan whose draft PR is already open is unchanged: after reprocessing, the
  poller goes on polling that PR (read from code, not in this intent).
- Rollback: revert. The extra JSON field is ignored.

## Verification

In `tests/test_plan_row_writes_during_run.py`, forced order, each red today:

- **O1:** a second grant while the first run is parked: the first raises
  `StaleSessionError`, the second succeeds. Also a superseded holding action,
  and that the setup callbacks see the grant.
- **O2:** `bootstrap_pending`, reject, reprocess, poll: nothing published.
- **O3:** reject, reprocess, then the intake spawn and the redelivery route:
  nothing published.
- **O4:** reject, edit: nothing; reprocess, poll: published once.
- **O5:** these tests. Plus: rejected with no mark (old payload), reprocess:
  nothing published.

One existing test changes:
`test_superseded_run_cannot_move_the_newer_grant[shared_sessions]` expects the
superseded run to return; under O1 it raises `StaleSessionError`.

PostgreSQL: add `tests/postgres/test_session_write_grant_pg.py`; the CI job
`postgres-acceptance` (PG 15 and 16) runs that folder. Hold the job row with
`SELECT ... FOR UPDATE`, start `upsert(holder=old)`, wait until
`pg_blocking_pids` shows it blocked, change `started_at`, commit; assert it
returns `None` and the payload is unchanged. Method as in
`test_emit_lease_renew_pg.py`; create `job_states` in the test.

## Open questions

1. A rejected issue that is redelivered **without** being processed again starts
   a new session (`find_active_issue_session` skips rejected ones), and that
   session gets a draft PR (read from code). **Recommendation:** leave it; a new
   delivery is a new intake. If a reject should outlive the session, make that
   a separate issue.
