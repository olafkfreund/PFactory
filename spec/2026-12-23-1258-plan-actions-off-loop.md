---
status: draft
issue: 1258
intent: intent/2026-12-23-1258-plan-actions-off-loop.md
---

# Spec: plan actions no longer stop the event loop

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23.

1. **Routes.** `re_gate`, `approve`, `reject` and `discard` take the form of `approve_access`:
   `_guard_session`, `await db.close()`, `await asyncio.to_thread(...)`. `approve` closes after it
   has read the approver's name. It then uses the same `AsyncSession` for the audit entry and the
   commit: a closed session opens a new connection on next use. Checked with a real database in
   `test_approve_audits_through_the_session_it_closed`.
2. **One action at a time per plan.** A decorator in `plan/service.py`,
   `_one_action_at_a_time`, holds a per-session `threading.RLock` around the whole method, so
   the read, the change and the save are one unit. It is on `update_plan`, `apply_suggestions`,
   `re_gate`, `approve`, `waive`, `reject`, `discard`, `delete_session` and `approve_access`.
   This gives a replica the order the event loop gave it.
   `record_downstream` takes the same lock from its reload to its save, so a delete cannot land
   between them and have the plan written back. A plan deleted since the list is "not recorded".
   Its route (`contract_events.py`) calls it with `to_thread`, because it can now wait.
3. **Other direct calls**, one `to_thread` each: `_guard_session`, `get_session`, `audit_pack`,
   `emit` and `emit_contract` (their second read), `list_sessions` (`org_stamps` and the list),
   `ingest_text` (all three), `ingest_bytes`, `find_active_issue_session`, `update_plan` in
   `process`, `apply_suggestions` and its read, `delete_session`. In `contract_events.py`,
   `record_downstream`.
4. **`main.py`**: the comment that calls the import pure is corrected.

`asyncio.to_thread` copies the context, so context variables reach the thread. The service's own
context variables are set inside the call.

### What protects each read-change-save

Measured with two threads that both read before either saves, on the old service code (which is
what `to_thread` alone would run).

| Pair | With a database, no lock | Without a database, no lock | With the lock |
|---|---|---|---|
| approve / reject | version or row hold: 409 where it was 200 | nothing: reject reports done and notifies, state reads approved | in turn |
| approve / approve (double click) | version: 409 where it was 200 | nothing (same result) | in turn |
| re-gate / approve | version or row hold: 409 | nothing | in turn |
| discard / discard | version or row hold: 409 | nothing | in turn, one notice |
| edit / approve | version: 409 | nothing: the edit drops the review | in turn |
| two suggestion applies | none: each reads the text again after computing it | nothing | in turn |
| discard / process | row hold: the second is refused 409 | nothing, as before this change | unchanged |
| process / re-gate, approve, reject, discard | row hold: `/process` gets 409. New within a replica, see below | nothing | unchanged |
| callback / action | version: the callback retries three times, or the action adopts the feedback | nothing: both write the same cached object | unchanged |
| callback / delete | the deleted row refuses the write | the callback writes the deleted plan back | in turn |
| MCP dry-run emit / action | row hold and version: one of the two is refused | nothing: both write the same cached object | unchanged, the dry run takes no lock |
| delete / action | no version check on delete | nothing | in turn |

The `process /`, `callback /` and `MCP` rows are from reading the code. "callback / delete" is
also shown by `test_a_callback_does_not_bring_back_a_deleted_plan`, with and without a database.

Two overlaps are new within one replica and are accepted:

- A `/process` request that arrives while a person's action holds the row is refused 409 "is
  already being processed; retry". Before, the action blocked the loop, so the request waited.
  `waive` and `approve_access` already behave this way. A retry works and nothing is lost. The
  wording is not exact, and is left as it is.
- The MCP dry-run `emit_contract` (`mcp_rpc.py`) still runs on the loop. With a database it can be
  refused with "retry", or make an action answer 409. It does not take the lock, because waiting
  for it on the loop would stall the replica.

Between replicas the row hold and the store version stay the protection. The lock is per process.

## Alternatives rejected

- **`to_thread` in the routes only.** New 409 answers for a double click, and lost updates
  without a database. The new tests fail on it.
- **A lock in the routes.** Misses the sweep and the other in-process callers, and needs a lock
  that both the loop and threads can use.
- **Block for the row hold instead of refusing.** Changes behaviour between replicas, and does
  nothing without a database.
- **A version check for the file and memory modes.** A new mechanism for the same result.

## Risks

- A waiting action keeps one worker thread of the default executor. A very slow store with many
  requests can fill it and delay other threaded work. `/api/health` is not affected.
- A locked method called on the loop would block the loop while it waits. The routes now call
  them in threads. `ingest_approved` calls `approve` for a plan it has just created.
- The lock table grows by one entry per acted-on session, like `_emit_locks`.
- The routes of item 3 do not close the request's database session first. It stays checked out
  for the call, as it did before.
- `process` does not take the lock. Without a database, a run and a discard can still overlap,
  as they could before.
- Still on the loop: `session_org` (inside the authorization callbacks, it may read a stamp
  from the store) and `ensure_tracked_project` (file registry). Neither is a one-line change.
  Other route modules were not examined.

## Verification

- O1: `test_a_slow_store_does_not_stop_the_loop` for the four actions, and
  `test_the_guard_read_does_not_stop_the_loop`.
- O2: `test_actions_on_one_plan_run_one_at_a_time`, `test_two_applied_suggestions_both_survive`,
  `test_across_replicas_the_row_and_version_still_refuse`,
  `test_approve_audits_through_the_session_it_closed`, `tests/test_plan_routes_conflict.py`.
- O2, also: `test_the_other_locked_actions_take_turns` (waive, access approval, delete) and
  `test_a_callback_does_not_bring_back_a_deleted_plan`.
- O3: `test_no_route_calls_the_service_on_the_loop` reads both route files and fails on any
  direct service call in an `async` handler except `process_async`. The existing route tests pass.
