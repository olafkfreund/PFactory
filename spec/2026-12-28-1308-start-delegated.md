---
status: approved
issue: 1308
intent: intent/2026-12-28-1308-start-delegated.md
---

# Spec: a handed-over task is not started again (#1308)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

- **One claim.** An exclusive `flock` on `delegation.lock` in the spec folder, as the Auto-Fix
  poll uses, so it holds across replicas on the shared volume. It is taken before anything is
  written or stopped and before the planner starts, and kept until the assignment is answered.
  A second click meanwhile gets 409 and changes nothing. The kernel frees it when the owner
  process is gone, so no heartbeat is needed; a failed planner or a refusal releases it.
- **One record.** `delegation.json` alone says whether the task is handed over. It is written,
  atomically (`write_json_atomic`), before the assignment call with `confirmed: false`, and
  again with `confirmed: true` after the answer (any answer but `False`). It and the queue item
  of a hand-over change only under the claim.
- **Removed** by a refusal (`False` or no agent), by Recover (unconfirmed only) and by the
  tracker, in the same claimed step in which it marks the queue item `declined`. A busy claim
  leaves both for the next round. `declined` itself unlocks nothing.
- **Older hand-overs** have no file: a queue item with status `delegated` or `in_review`
  counts as handed over.
- **Queue item.** Every hand-over has one; Start and the wizard create it if there is none, so
  the tracker can follow the task and decline it.
- **Way back.** Declined (declined, or nothing delivered): the file is gone, so Start and
  Auto-Fix work again. Unconfirmed (the call raised, or the server stopped): the task stays
  `in_progress` with no process, so the card offers Recover; a task log entry and the 409 text
  say to check the issue first. Recover holds the claim while it checks and releases, resets the
  status and does not auto-restart. A confirmed hand-over or a held claim makes it answer 409.
  An unreadable file counts as handed over and is not released: only `confirmed: false` is.
- **One place.** `refuse_start` is used by `start_task_execution` and `start_spec_creation`
  (again after the run lease is taken), and before the task Start route, Recover and plan
  approval write or stop anything.
- A hand-over that finds any run of the task already going is refused. It never waits on it.
- Start and Auto-Fix both set the queue item to `planning` before the planner. Auto-Fix start
  writes it only under the claim, for a build too, so a lost race changes nothing.
- Auto-Fix start holds a second lock per project and issue, so two clicks make one spec.
- The monitor writes no status, sends no completed event and no notification for a
  `--stop-after-planning` run that exits 0. It remembers this across a failover or
  model-fallback retry, whose monitor gets no command. The runner sets the task to `backlog`.

## Alternatives rejected

- The `run_leases` lease as the claim: it fails open without the database.
- A field in `test_plan.json` or `requirements.json`: the worktree sync overwrites both.
- Look for the plan comment on the issue: a network call, and it is posted before a refusal.
- Remove the record on any assignment exception: may pay for a second run.
- A take-back button, route or new status: Recover already exists.

## Risks

- The tracker runs with the Auto-Fix poll, which the page does only while Auto-Fix is on.
  With it off nothing is marked declined and a confirmed hand-over stays blocked.
- One queue item per issue and repo: handing over a second task of the same issue takes the
  item over, so the first is no longer followed and keeps its record.
- An unreadable `delegation.json` blocks until someone removes it.
- A stop between the tracker's queue write and the removal leaves a declined task blocked
  until the file is removed by hand.
- A task handed over from the Start button before this change has no record.
- A call that certainly assigned nobody but raised counts as unconfirmed; Recover releases it.
- While the assignment is being answered the card can show "stuck"; Recover answers 409.
- The claim needs working file locks on the shared volume, as the Auto-Fix poll already does.
- Known limit, unchanged: the run lease fails open when the database is unreachable, so then
  "a run is already going" is only seen on the same pod.

## Verification

`tests/test_start_delegated_1308.py`, plus the delegation, Auto-Fix and agent service tests.
