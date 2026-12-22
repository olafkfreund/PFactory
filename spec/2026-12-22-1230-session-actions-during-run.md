---
status: approved
issue: 1230
intent: intent/2026-12-22-1230-session-actions-during-run.md
---

# Spec: waive, access approval and emit hold the row

## Design

Use `PlanService._holding_row` (`apps/backend/plan/service.py`), the hold that
approve, reject and discard use. It takes the row's run grant (uncapped): a row
a run holds refuses the action with `EmitInProgressError`, and while the action
holds it no run is granted.

| Method | Where the hold goes |
|---|---|
| `waive` | around the refresh, waiver and save |
| `approve_access` | around the lookup, curation and save |
| `emit` | inside `_emit_lock`, around the session read and `_emit` |
| `emit_contract` | inside `_emit_lock`, around `_emit_contract` |

For emit the hold is entered before anything is read for use, so the refusal
comes before the first issue, document upload, completion event or handoff.

One rule comes before the hold: a session with `issue_stage_requested` and no
`stage_state` never takes it through these four methods. Its first bootstrap
processes the session, then takes the row and saves `stage_state`; the poller
only retries a bootstrap that saved it, so an action winning the row in between
would drop the bootstrap for good. The test is `stage_state` alone, which only
the bootstrap sets, so it does not depend on how far the run has got.

- `waive`, `approve_access`: raise `EmitInProgressError` (409, "awaits its stage
  bootstrap; retry after it"). Nothing is read for use or written. A waiver
  given earlier would be discarded anyway, because the bootstrap re-processes.
- `emit`, `emit_contract`: keep their present 400 for staged sessions, moved in
  front of the hold (`emit_contract` with `stage_handoff=True` is unaffected).

Re-entrancy and ordering:

- The private `_emit` and `_emit_contract` take no hold. The staged handoff
  (`_finish_stage_handoff`) calls `_emit_contract` while `poll_issue_stage`
  already holds the row, so it is unaffected.
- `_holding_row` returns at once when this context already holds the row
  (`_HELD_ROW`), which already covers the poller's `approve` call.
- `_emit_lock` and the row grant are both non-blocking tries, so there is
  nothing to deadlock on. Order is emit lock, then row, as in the poller.
- The approve route does not emit. The only emit that follows an approval is
  the staged handoff above.

What a refused caller sees:

| Caller | Today's handling | Change |
|---|---|---|
| `/waive`, `/access/approve` routes | `EmitInProgressError` would map to 400 | add it to the 409 clause |
| `/emit`, `/emit-contract` routes, MCP proxy | 409 | none |
| MCP `get_task_contract` (dry emit-contract) | would report a generic build failure | return the retry message |
| agent tool `plan_emit` | reports `Plan emit HTTP 409`, without the retry text | none: visible |
| `access_cli` | raises on the HTTP error, without the retry text | none: visible |
| stage poller | logs at debug, keeps the state, retries next tick | none |
| portal | shows the error response | none |

No automatic caller of waive or access approval exists.

A run asked for during an emit meets a row already `running`: `_durable_admit`
refuses it at once with "already being processed" (409 on the routes), and
`process` refuses it through `_refuse_while_running`. The poller's bootstrap and
re-plan calls take the same emit lock, so they do not meet a held emit.

Stores:

- PostgreSQL and SQLite: identical, confirmed with a prototype.
- No database: there is no job store, `_holding_row` yields without holding,
  and behaviour is unchanged. There is also no version conflict.
- Shared session store but job store not attached: `refuse_unseen` answers 409,
  as for approve.
- Job store that cannot answer: 409 (fail closed), dry runs included.

## Alternatives rejected

- Check only (`_refuse_while_running`): a run can be granted between the check
  and the save, which leaves the duplicate-issue case open.
- Hold inside `_emit` / `_emit_contract`: works through `_HELD_ROW`, but takes
  the hold after `emit` has already read the session, and adds a nested path for
  no gain.
- Retry the run's save on conflict: a merge of two writers, far larger, and it
  would not stop emit publishing a half-planned session.
- An uncounted hold (new column or state, excluded from the cap count): a schema
  or admission change for a delay that only shows with several long emits at
  once. Revisit if it is seen.
- A status check without a job store: a second mechanism, and it would block the
  cleanup of a crashed session still marked `reviewing`.

## Risks

- A live emit occupies one concurrency slot (default cap 4) until it ends;
  other plans' runs wait. Confirmed with cap 1.
- During an emit the row reads `running` / `processing`, so approve, reject,
  discard, edit, waive and access approval also answer 409. Intended.
- The hold lasts while its lease is renewed. A database outage longer than the
  lease stops the renewal and does not stop the emit: a run can then be granted
  and the two overlap. With the shared store a later save may conflict, but the
  grant alone does not guarantee it. Runs and approve hold the row the same way;
  stopping work on lease loss is left to a follow-up.
- A first stage bootstrap refused for another reason (the emit lock, or an
  approve or discard holding the row) is still not retried by the poller. That
  predates this change; follow-up.
- The synchronous `process` call takes no grant, so an action can take the row
  after its check. No server route or tool uses it (`agent_api.plan_process` has
  no caller outside tests); unchanged.
- `_emit_lock` may store a session row the shared store is missing before the
  hold is tried. That restores state and is not a change to the plan.
- A process killed during an emit leaves the row `running` until the lease
  lapses, then it is reclaimed as `failed`. Issue numbers are saved as they are
  created, so the existing resume still works.
- As for approve today, a hold on an already finished row rewrites its end time,
  and on a `failed` row replaces the row's error text with the default one.
- The hold calls the database synchronously from the waive and access routes, as
  approve already does.

## Verification

- O1, O2, O3: tests that park a run and act during it, expecting the refusal, an
  unchanged session, no created issue, and a run that completes.
- O4: a test that gates the issue creation of a live emit, asks for a run, and
  expects the refusal; then the emit succeeds and a second emit creates nothing.
- O5: route tests for 409 on waive and access approval, a test of the MCP
  tool's message, and a test that the four actions on a staged session before its
  first bootstrap never take the row, including while the bootstrap is parked
  between its run and its hold. The poller's retry is covered by the
  existing `EmitInProgressError` handling and its tests.
