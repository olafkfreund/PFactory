---
status: approved
issue: 1230
author: olafkfreund
---

# Intent: waive, access approval and emit answer 409 during a run

## Problem

Since #1223 (PR #1229) approve, reject and discard are refused while a pipeline
run holds a plan session. Waive, access approval and emit are not. They change
and save the session while the run is working on an older copy.

With the shared session store (a database is configured), the run then fails
with a conflict when it saves and its work is lost. Reproduced for waive, access
approval, emit (dry and live) and emit-contract (dry), on SQLite and PostgreSQL.

Reproduction found a second, worse effect. A run can also start while a live
emit is creating issues. The emit then fails with a conflict after the issues
exist, the session holds no record of them, and a later emit creates a second
set.

Without a database there is no row version, so no conflict: the issue's claim
does not hold there. The actions still apply in the middle of a run, as approve
does in that mode.

## Proposed outcome

- **O1.** A waiver during a run answers 409 and changes nothing.
- **O2.** An access approval during a run answers 409 and changes nothing.
- **O3.** Emit and emit-contract, dry or live, during a run answer 409, change
  nothing, create no issue and send no handoff.
- **O4.** A run asked for while emit is in progress is refused, and the emit
  completes and records what it created.
- **O5.** No refusal is silently dropped: every refused caller receives the
  refusal or retries by itself, and these changes add no new way to lose a first
  stage bootstrap.

## Affected users and systems

Plan portal users, agents using the MCP tools and the access CLI, the stage
poller. Deployments with a database; no schema change.

## Constraints

- Reuse the #1223 row hold. No schema change, no new dependency.
- No deadlock and no self-refusal in the staged approval and handoff path.
- Behaviour with no run in progress stays as it is, apart from what the hold
  already does for approve, reject and discard.

## Open questions

Each has a recommendation; approving this intent accepts them.

1. Does "emit" include emit-contract and dry runs? Recommended: yes. All of
   them save the session, and a live emit-contract sends the handoff.
2. Refuse without a job store (no database)? Recommended: no. Match approve,
   reject and discard; there is no conflict there.
3. Fix the same pattern in the other writers found while reading (readiness
   re-gate, downstream outcome callback)? Recommended: no, file one follow-up
   issue.
4. A held live emit can last minutes and counts against the plan concurrency
   cap. Accept? Recommended: yes; see the spec.
