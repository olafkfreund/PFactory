---
status: approved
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

`record_downstream` takes no hold. Two related holes are closed:

- A copy with no version (cached from a listing, served by `get` after a failed
  read) is never written over a stored row: `_upsert_session` (919-925) treats
  no version as 0, so the write inserts a missing row or conflicts. The lookup
  that learned the current version is deleted.
- The route ignores `record_downstream` returning False (no match, several, or
  an unverifiable match after an incomplete listing). The response gains
  `"recorded": <bool>`; the rest is unchanged.

Replay: `REGISTRY.apply` runs before `record_downstream`. A repeated event does
not count twice in handbacks, cost or coverage (`_fold_feedback`, the `seen`
list), but `reconcile` still appends a duplicate `history` entry and applies the
status again, so an old event replayed after a newer one moves the status back.
That is so today. This design adds no new answer that asks for a resend.

### 3. A live emit keeps its row (O3)

Two leases guard a live emit: the emit lease on the `plan_sessions` row
(`_emit_lock`, 2912; 1800 s; never renewed) and the job row's grant (600 s,
renewed by a thread). Losing the second lets any writer in.

**a. A row is not reclaimed while someone else's emit lease on it is live.**
"Live" means `emit_lease_until >= now` on the database clock, the same boundary
`renew_emit_lease` accepts (acquire needs `< now`).
`JobStateStore._reclaim_on` (`jobstore/store.py` 573) skips a `running` row
with such a lease. A lease the caller holds itself does not count: the caller
could only acquire it because the previous emitter's had expired. `try_start`
and `reclaim_expired` take an optional `emit_owner`, the caller's own lease
owner from the context variable in (b); the owner string is unique per
acquisition. With no `emit_owner`, every live lease protects: an unknown holder
is never "own". Every reclaim goes through this statement, so no run,
action or edit can get the row while the emit holds its lease. A late heartbeat
still renews the row. The job and session stores are resolved separately
(`service.py` 830-837), so the condition is added only when `plan_sessions` and
its lease columns exist; otherwise reclaim behaves as today.

**b. A live emit renews its lease before each thing it sends.**
`_emit_lock` puts its lease owner in a context variable. A new
`_confirm_emit_lease(session_id)` renews that lease (`renew_emit_lease`, which
never revives an expired one) and raises `EmitInProgressError` when it returns
False or fails. No context variable (dry run, or no shared session store) means
no check. It is called:

- before every `gh` subprocess of the runner `_emit` builds (a `before_call`
  hook on `GhCliRunner`), so every create attempt, retries included, follows a
  renewal. A runner injected by a caller is not guarded; no production caller
  injects one.
- in `_emit_contract`'s `on_signed` (3726), before the `sent` record;
- before every POST of the handoff, by wrapping the transport: the first send,
  each read-back retry and the `create-and-run` fallback all go through
  `http.post`. A refusal there is raised as `contract_emit.PostRefused`, which
  `emit_contract` turns into `outcome: unknown` without another send.

The check is the emit lease, not the row grant: a renewable lease never lapsed,
so by (a) the row was never reclaimed.

**Time bound.** `gh` has no timeout today (`gh_runner.py` 39-55). Each call gets
a hard timeout from the effective lease:
`min(GH_CALL_TIMEOUT_SECONDS = 60, _emit_lease_ttl() / 2)`. The process is
killed, so retries inside `gh` are covered; a timeout is a `GhRunnerError` whose
text carries no retry marker. A short configured lease therefore shortens the
calls, it does not outlive them. The handoff POST already has a 15 s timeout
(`http_transport.py` 33), per socket operation and not derived from the lease.

**Guaranteed:** while the emitting process is alive and keeps its database, the
row is not handed to another writer while a create request is in flight, and
every number GitHub answers with is saved.

**Not guaranteed:** a crash, or a failed database write, between GitHub's answer
and the save leaves that one issue unrecorded, and the next emit creates it
again. So does a call killed by the timeout after GitHub had accepted it. A
process frozen for longer than the lease can also send after losing it.

**Past 30 minutes on a live emit:** each check renews for another 30 minutes, so
only 30 minutes without sending anything can lapse it; then the next check stops
the emit.

**What is recorded and what the next emit does:** each issue number is saved as
it is created (`_save_progress`, 3506). When a check fails, the emitter records
an error for that issue and each later one, creates nothing more, and `_emit`
saves the partial result; the status stays unemitted. The next emit reuses
`emitted_issue_number` and `emit_result["child_numbers"]` (3502) and creates only
what is missing (#119).

**Refused before or after a send (the handoff).** The transport wrapper knows
whether it has sent anything.

- Nothing sent (`on_signed` or the first POST refused): `EmitInProgressError`.
  `_finish_stage_handoff` re-raises it instead of catching it, so the stored
  stage stays `handoff_pending` and the next sweep retries. A route answers 409.
- Something sent: `outcome: unknown`, as for any ambiguous send. A staged session
  is saved as `needs_human`.

`_finish_stage_handoff` writes to the provider (label, comment) only while
`_confirm_emit_lease` succeeds, on the success path too. Without the lease the
session's saved stage (`needs_human`, or `building`) is what a person sees in the
portal; the GitHub issue keeps its old label and a warning is logged.

**Server crashed.** The dead row is reclaimed once its leases have expired: by
the next admission, or by a caller that now holds this session's emit lease,
through its own reclaim. So a lone stage poll (3100) and a lone first setup
(`process_async`, 3017) recover with nothing else running, as today. No new
reclaim call is added: a reclaim can also fail a live run whose heartbeat is
late.

A lone emit retry, or a setup retry that already has a `stage_state`, does not
recover, today or with this change: both stop at `mirror_unless_running`
(1661-1664) before any reclaim. Another admission frees the row.

While the dead emit lease is live, another emit answers 409, runs and actions on
that plan are refused and its row counts against the run limit: at most
`PFACTORY_EMIT_LEASE_TTL_SECONDS` (30 minutes) after the last renewal, instead
of 10 minutes. So both refusals say what to do:

- row busy (1649): "session X is held by a run; retry when it ends. If that run's
  server stopped, the hold is released after its lease expires, the next time
  any plan is processed";
- emit busy (2954): "... already running on another replica; if that replica
  stopped, retry after its lease expires (30 minutes by default)".

### 4. A refused first setup is retried, a dropped plan is not published (O4, O5)

A new payload field `PlanSession.bootstrap_owed: bool = False` (no database
migration). `ingest_text` sets it to `issue_stage_requested` with the other
intake fields, just before its final save (1102), not in `_store`: the first
save has no repository or issue number, and a sweep there would clear it.

- `bootstrap_issue_stage` (2998) failing with `EmitInProgressError` or
  `StaleSessionError` (the row, the emit lock or the session was busy) leaves it
  True and writes nothing.
- Any other failure, while there is no `stage_state`, sets it False. That is how
  the two are told apart, and why a setup that always fails cannot loop.
- `reject` and `discard` set it False, so a later ordinary run does not bring the
  setup back.
- The poller's first setup passes `owed_only=True`. It may have selected the
  session before a reject cleared the flag, so "still owed" is checked at entry,
  under the first grant and after the hold.
- `stage_poller.py` runs the bootstrap for a session with `bootstrap_owed` and no
  `stage_state`. It already skips `discarded`, `rejected` and `failed`, and
  already retries `bootstrap_pending`.

Sessions from before this change have False and are not retried. A server that
dies during the first setup leaves it True, so the poller finishes the job.

O5: a reject can land after the entry check and before the first run is granted,
and `process()` would then save `processed` over it. So the bootstrap marks its
run with a context variable, and `process()`, right after reading the session
under the grant and before it changes the status, returns a `discarded` or
`rejected` session untouched (freeing the row with `_mirror`); so does an `owed_only` run
whose flag is now False. The bootstrap
checks the same at entry and again after it takes the hold (3019), and returns
without publishing. Reject and discard during a run stay refused.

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
nothing to merge. There is no emit lease, so 3 adds only the `gh` timeout,
reclaim is as today and a lost row lease can still admit a run during an emit.
4 works, but does not survive a restart unless the disk mirror is on. Without a
job store there is no row at all.

## Alternatives rejected

- **Refuse the outcome event with 503.** Loses it for a sender that does not
  retry, and no sender could be checked.
- **Keep feedback in its own column or table.** Schema change.
- **Refuse runs and actions while an emit lease is live, in the service.** Needs
  the check in every entry point; the reclaim statement is one place.
- **Reclaim before the emit takes its lease**, so a lone retry recovers. It can
  also fail a live run whose heartbeat is late, and that run keeps writing.
- **Longer row TTL or faster renewal.** Narrows the window, does not close it,
  and slows recovery of every dead run.
- **Retry inside the bootstrap until the row is free.** A run can hold it for
  minutes, and a restart loses the retry.
- **Refuse approve, reject and discard before the first setup.** A setup that
  keeps failing would make the plan impossible to discard.

## Risks

- A crashed emit, bootstrap or poll keeps its row and a run slot up to 30 minutes
  instead of 10.
- A live run whose heartbeat is more than 10 minutes late can still be reclaimed
  by any admission and keeps writing, so an emit started then can lose what it
  records. So today; worth its own issue.
- A handoff POST is not bounded by the lease: with
  `PFACTORY_EMIT_LEASE_TTL_SECONDS` under about 30, or a server that trickles its
  answer, a run can be admitted while a POST is in flight.
- If the `needs_human` save after a lost lease conflicts, the stage stays
  `handoff_pending` and the next sweep sends again.
- Existing today, not fixed here (one follow-up issue): a plan whose stage is
  `bootstrap_pending` (its draft PR failed), rejected and then processed again,
  is retried by the poller and published (`stage_poller.py` 44, no check in the
  bootstrap).
- Existing today, same issue: the setup spawned by intake, delayed past a reject
  and a reprocess, publishes (`plan_pipeline.py` 475). Today it publishes even
  without the reprocess; this design stops that case.
- Three outcome events landing during one save make that save conflict.
- A `gh` call that needs more than 60 s (or half a short lease) now fails; its
  outcome is unknown.
- On PostgreSQL a reclaim and a renewal that meet exactly at expiry can both
  succeed; it takes 30 minutes without a renewal to get there.
- If the database is down, a progress save is swallowed; the next check then
  stops the emit, but the last issue may be unrecorded. So today.
- A rolling deploy: an old replica drops `bootstrap_owed` when it saves (that
  session is then not retried) and still reclaims without the new condition.
- Not covered: an `update_plan` landing between a finished first run and the
  setup's hold publishes the edited text.

## Verification

- O1: a re-gate during a run raises, the run succeeds; the route answers 409.
- O2: an event during a run is stored and the run succeeds; two racing events
  both survive through the route; an unversioned copy cannot overwrite a stored
  event; an unmatched event answers `recorded: false`.
- O3: with the row lease backdated during a live emit, a second run is refused,
  also at the exact expiry second; with the emit lease lapsed, nothing more is
  created or POSTed and the next emit creates only the rest; with a short lease
  a create in flight is killed before the lease can lapse; a handoff that sent
  nothing stays pending and one that sent makes no provider call; a crashed emit
  is recovered after another plan's admission; after a crash a lone stage poll
  and a lone first setup recover, and another holder's live lease still protects
  the row; admission works on a schema
  without `plan_sessions`.
- O4: with the row held, the setup is refused, then the poller sets it up; a
  setup failing for another reason is not retried.
- O5: a plan rejected or discarded before the first grant, or before the hold,
  gets no draft PR and keeps its status.

PostgreSQL: run the same tests with `ROW_WRITES_TEST_DB_URL` set.
