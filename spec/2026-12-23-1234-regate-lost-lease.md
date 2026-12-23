---
status: draft
issue: 1234
intent: intent/2026-12-23-1234-regate-lost-lease.md
---

# Spec: re-gate, the outcome callback, a lost lease and early actions no longer change a plan during a run

Line numbers are on `origin/dev` at #1236. `service.py` is
`apps/backend/plan/service.py`.

## Design

### 1. Re-gate takes the row hold (O1)

`re_gate` (`service.py` 2637) follows `waive`: `_refuse_before_bootstrap`, then
`with self._holding_row(session)`. The route (`plan_pipeline.py` 722) answers
409 for `EmitInProgressError`.

### 2. The outcome event is stored, not refused (O2)

Open question 1. No sender was found: AIFactory, TFactory and PFactory are all
deployed with `*_COMPLETION_WEBHOOK` pointing at CFactory `/api/events`
(factory-gitops `apps/{aifactory,pfactory,tfactory}/manifests/manifests.yaml`),
and CFactory has no reference to `/api/contract-events`. So the event is stored,
which cannot lose it. A sender pointed here by hand may not retry: AIFactory
sends once when its outbox is off.

A conflict caused only by a callback is resolved in `_upsert_session`
(`service.py` 907), a three-way merge of one field:

- A new private `PlanSession._store_raw` holds the payload this copy was loaded
  from or last wrote.
- On a failed compare-and-set, if this copy did **not** change `downstream` and
  the stored row equals `_store_raw` in every other field, take the stored
  `downstream` and version and write again (at most three times).
- Otherwise raise `StaleSessionError` as today. A callback that loses to another
  callback therefore still conflicts and is refolded by the route's retry
  (`routes/contract_events.py` 58).

The route and `record_downstream` do not change. The callback takes no hold.

Replay: `REGISTRY.apply` runs before `record_downstream`. A repeated event does
not count twice in handbacks, cost or coverage (`_fold_feedback`, the `seen`
list), but `reconcile` still appends a duplicate `history` entry and applies the
status again, so an old event replayed after a newer one moves the status back.
That is so today. This design adds no new answer that asks for a resend.

### 3. A live emit keeps its row (O3)

Two leases guard a live emit: the emit lease on the `plan_sessions` row
(`_emit_lock`, 2912; 1800 s; never renewed) and the job row's grant (600 s,
renewed by a thread). Losing the second lets any writer in.

**a. A row is not reclaimed while its emit lease is live.**
`JobStateStore._reclaim_on` (`jobstore/store.py` 573) skips a `running` row
whose `plan_sessions` row has `emit_lease_until` later than the database clock.
Every reclaim goes through this one statement, so no run, action or edit can get
the row while the emit holds its lease. A late heartbeat still renews the row.

**b. The emit checks its lease before each thing it creates.**
`_emit_lock` puts its lease owner in a context variable. A new
`_confirm_emit_lease(session_id)` renews that lease
(`renew_emit_lease`, which never revives an expired one) and raises
`EmitInProgressError` when it returns False or fails. It is called:

- before every `gh.create_issue` in `_emit` (a small wrapper around `gh`);
- in `_emit_contract`'s `on_signed` (3726), before the `sent` record and the
  handoff POST.

No context variable (dry run, or no shared session store) means no check. The
check is the emit lease, not the row grant: the lease being renewable proves it
never lapsed, and by (a) the row was therefore never reclaimed.

**Past 30 minutes on a live emit:** each check renews for another 30 minutes, so
only 30 minutes without creating anything can lapse it. Then the next check
stops the emit.

**What is recorded and what the next emit does:** each issue number is saved as
it is created (`_save_progress`, 3506). When a check fails, the emitter records
an error for that issue and each later one, creates nothing more, and `_emit`
saves the partial result; the status stays unemitted. The next emit reuses
`emitted_issue_number` and `emit_result["child_numbers"]` (3502) and creates only
what is missing (#119).

**Server crashed, emit lease still live:** another emit answers 409 as today.
Runs and actions on that plan are refused and its row counts against the run
limit until the lease expires, at most `PFACTORY_EMIT_LEASE_TTL_SECONDS` (30
minutes) after the last renewal, instead of 10 minutes. Then the next
`try_start` reclaims the row by itself and the next emit resumes. The same holds
for a crash during a stage bootstrap or poll, which also hold the emit lease.

### 4. A refused first setup is retried, a dropped plan is not published (O4, O5)

A new payload field `PlanSession.bootstrap_owed: bool = False` (no database
migration). `ingest_text` sets it to `issue_stage_requested`.

- `bootstrap_issue_stage` (2998) failing with `EmitInProgressError` or
  `StaleSessionError` (the row, the emit lock or the session was busy) leaves it
  True. It writes nothing, so it cannot disturb the holder.
- Any other failure, while there is no `stage_state`, sets it False. That is how
  the two are told apart, and why a setup that always fails cannot loop.
- `stage_poller.py` runs the bootstrap for a session with `bootstrap_owed` and no
  `stage_state`. It already skips `discarded`, `rejected` and `failed`, and
  already retries `bootstrap_pending`.

Sessions from before this change have False and are not retried. A server that
dies during the first setup leaves it True, so the poller finishes the job.

O5: the bootstrap returns without publishing when the session has a `discard`
record or is `discarded` or `rejected`, checked at entry and again after it takes
the hold (3019), re-reading the session. A discard that lands between the entry
check and the first run's grant is overwritten by `process()`; the second check
sees the `discard` record and restores `discarded`.

### 5. Who saves a session

| `_save` caller | Holds the row, or why it need not |
|---|---|
| `_store`, `ingest_text`, `ingest_bytes` (1057, 1102, 1140) | New session being created; nothing runs it yet. |
| `ingest_approved` (1359, 1365, 1369) | Does not hold the session's row; admission uses an `artifact-review:` ticket job. The session is new but listable after 1359, so a discard can land during the review: it wins, and the intake fails with a conflict. Nothing is silently overwritten. Unchanged. |
| `update_plan` (1741) | Conditional write of the row first (#1209). With (a) it cannot pass during a live emit. Unchanged. |
| `process` (1883, 1895) | Is the run that holds the grant. A direct call without admission only refuses a running row. Unchanged. |
| `_review_existing_epic` (1979) | Every caller passes `save=False`. |
| `record_downstream` (2339) | No hold, by design: see 2. |
| `_refresh_readiness` (2634) | Its callers hold: `approve`, `waive`, `emit`, and now `re_gate`. |
| `approve`, `waive`, `reject`, `discard`, `approve_access` | Hold. |
| `bootstrap_issue_stage` (3045-3069) | Holds from 3019. The new clearing write in 4 happens after a failure, compare-and-set. |
| `poll_issue_stage` (3119-3392), `_finish_stage_handoff` | Each write is under `_holding_row` (3112, 3129, 3156, 3238, 3263, 3300, 3305). |
| `_emit`, `_emit_contract` | Under `emit` / `emit_contract` or the poller's hold. |

### 6. Lock order

In-process emit lock, then emit lease (`plan_sessions`), then row grant
(`job_states`). Bootstrap, poll, emit and emit-contract take them in that order.
Person actions, re-gate and `process_async` take only the row. Nothing takes an
emit lock while holding a row. All refuse instead of waiting, except
`process_async` waiting for a free slot, which happens before the hold is taken.
`_holding_row` is re-entrant through `_HELD_ROW`, so `approve` inside the poller
does not refuse itself. The new reclaim condition only reads `plan_sessions`
inside the admission transaction, so it adds no row lock.

### 7. Without the shared session store

This is the degraded mode (no database, or `plan_sessions` not migrated). There
is no compare-and-set, so a re-gate or callback never made a run conflict; 1
still refuses a re-gate during a run, and all copies are one object, so 2 has
nothing to merge. There is no emit lease, so 3 does nothing and a lost row lease
can still admit a run during an emit. 4 works, but does not survive a restart
unless the disk mirror is on. Without a job store there is no row at all.

## Alternatives rejected

- **Refuse the outcome event with 503.** Loses it for a sender that does not
  retry, and no sender could be checked.
- **Keep feedback in its own column or table.** Schema change.
- **Refuse runs and actions while an emit lease is live, in the service.** Needs
  the check in every entry point; the reclaim statement is one place.
- **Longer row TTL or faster renewal.** Narrows the window, does not close it,
  and slows recovery of every dead run.
- **Retry inside the bootstrap until the row is free.** A run can hold it for
  minutes, and a restart loses the retry.
- **Refuse approve, reject and discard before the first setup.** A setup that
  keeps failing would make the plan impossible to discard.

## Risks

- A crashed emit, bootstrap or poll keeps its row and a run slot up to 30 minutes
  instead of 10.
- `_reclaim_on` now needs the `plan_sessions` table and its lease columns. Both
  are older migrations in the same database.
- If the database is down, a progress save is swallowed; the next check then
  stops the emit, but the last issue may be unrecorded. So today.
- An issue already being created when a lease lapses is still created; its
  number is saved unless the row was rewritten in that instant.
- A rolling deploy: an old replica drops `bootstrap_owed` when it saves (that
  session is then not retried) and still reclaims without the new condition.
- Not covered: an `update_plan` landing between a finished first run and the
  setup's hold publishes the edited text.

## Verification

- O1: a re-gate during a run raises, the run succeeds; the route answers 409.
- O2: an event during a run is stored and the run succeeds; two racing events
  both survive.
- O3: with the row lease backdated during a live emit, a second run is refused
  and every issue is recorded; with the emit lease lapsed, no further issue is
  created and the next emit creates only the rest; a lapsed lease sends no
  handoff.
- O4: with the row held, the setup is refused, then the poller sets it up; a
  setup failing for another reason is not retried.
- O5: a plan rejected or discarded before the hold gets no draft PR.

PostgreSQL: run the same tests with `ROW_WRITES_TEST_DB_URL` set.
