---
status: approved
issue: 1238
author: olafkfreund
---

# Intent: a superseded run no longer writes a plan, and a rejected plan is no longer published

## Problem

#1234 (release 0.9.11) left three gaps. All were reproduced with a forced order
of events on SQLite, with the shared session store. PostgreSQL was not used.

- **A run that lost its row still saves.** A run's lease lapses, the row is
  reclaimed and a second run is granted. The first run then finishes and writes
  the session. The second, newer run fails with "changed by another replica",
  its work is lost and the row shows `failed`.
- **The poller publishes a rejected plan that was processed again.** A staged
  plan whose first draft PR was not published yet (`bootstrap_pending`) is
  rejected, then processed again. The poller opens the intent draft PR.
- **The setup started at intake does the same.** It is delayed past a reject
  and a new processing run, and then opens the draft PR. A redelivery of the
  issue starts the same setup for a `bootstrap_pending` plan (read from code).

What #1234 already stops: the last two cases when the plan is **not** processed
again after the reject. It does not stop the first case at all.

A related observation: when a run's row was reclaimed and no other run took it,
the late run saves and the row goes back to `review`, but keeps the "lease
expired" error text.

## Proposed outcome

- **O1.** A run whose row another grant has taken writes nothing to the session
  or the row, and the newer run finishes normally.
- **O2.** A rejected plan gets no intent draft PR from the poller after it is
  only processed again.
- **O3.** A rejected plan gets no draft PR from a delayed intake setup or a
  redelivery after it is only processed again.
- **O4.** A rejected staged plan still has a stated way to go forward.
- **O5.** Each case has a test that forces the order.

## Affected users and systems

People who reject staged plans, and the repositories that receive draft PRs.
Anyone running more than one replica, or a server slow enough to miss a lease.
The same session save is used by a person's actions, the stage setup and the
stage poll while they hold the row.

## Constraints

- No new dependency. A database migration only if the spec shows it is needed.
- Keep #1234's guarantees, including the retry of a setup refused as busy.
- Sessions stored before the change must still load and work.

## Open questions

The owner accepted every recommendation below on 2026-12-23.

1. What should a reject mean for a staged plan's draft PR? Today a staged plan
   can only go forward through that PR, so "never publish" would strand it.
   **Recommendation:** the reject stands until a person changes the plan's text.
   Processing the same text again does not publish; an edited and reprocessed
   plan may.
2. A run lost its lease, but no one else took the row. Keep its result, or
   refuse it? **Recommendation:** keep it (the work is finished and nothing is
   overwritten), and clear the stale error text.
