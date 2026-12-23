---
status: approved
issue: 1234
author: olafkfreund
---

# Intent: re-gate, the outcome callback, a lost lease and early actions no longer change a plan during a run

## Problem

#1223 (PR #1229) and #1230 (PR #1236) made a person's actions take the plan's job
row, so they are refused while a run holds it. Four ways around that remain. All
were reproduced with a forced interleaving on SQLite.

- **Readiness re-gate** saves the session during a run. With the shared session
  store (a database is configured), the run then fails with a conflict and its
  work is lost.
- **The downstream outcome callback** does the same, and is told its event was
  stored. It can only match a session that already has a correlation key, such as
  a rejected plan that is being run again.
- **A lost row lease during a live emit** does not stop the emit, and a second
  run is granted. With the shared session store, all the issues were created,
  the session recorded none of them and the emit ended in a conflict, so a later
  emit would create a second set. Without it, the emit completes but the job row
  does not show the plan as emitted.
- **A staged session's first setup** fails when approve, reject or discard holds
  the row, including approve and reject, which are then refused anyway. The
  stage poller does not retry it: only a new delivery of the issue does. And a
  reject or discard that lands after the first run but before setup takes the row
  is ignored: the intent draft PR is still published for the dropped plan.

## Proposed outcome

- **O1.** A re-gate during a run is refused with 409 and changes nothing.
- **O2.** An outcome event that arrives during a run does not make the run fail,
  and is either stored or answered so that the sender knows to send it again.
- **O3.** After an emit has lost its row, it never leaves issues that the session
  does not record, and no run changes the plan while issues are still being
  created.
- **O4.** A staged session whose first setup was refused because another action
  held the row gets it set up without the issue being delivered again, unless the
  plan was discarded.
- **O5.** No intent draft PR is published for a plan that was rejected or
  discarded before setup reached it.

## Affected users and systems

Plan portal users, agents using the MCP tools, the stage poller, AIFactory and
TFactory as senders of outcome events, GitHub repositories that receive emitted
issues and draft PRs. Deployments with a database.

## Constraints

- Reuse the row hold and the existing leases. No schema change, no new
  dependency.
- A crashed server must still free its row by itself.
- No deadlock and no self-refusal in the staged setup, approval and handoff path.
- Behaviour with no run in progress stays as it is.

## Open questions

Each has a recommendation; approving this intent accepts them.

1. Does a refused outcome event have to survive a sender that does not retry?
   The senders' retry behaviour was not checked. Recommended: check AIFactory and
   TFactory while writing the spec; if they do not retry, store the event instead
   of refusing it.
2. Does the lost-lease case include a live emit-contract, which sends a handoff?
   Recommended: yes. It takes the same hold; it was not reproduced separately.
3. The emit lease is not renewed and lasts 30 minutes. In scope? Recommended:
   only as far as O3 needs it.
4. Retry a first setup that failed for any other reason (provider error, changed
   default branch)? Recommended: no; only one refused because the row was held.
5. #1237 (emits counted against the run limit, the message for a failing setup,
   database calls on the event loop) stays separate. Recommended: yes.
