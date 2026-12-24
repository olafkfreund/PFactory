---
status: approved
issue: 1237
author: olafkfreund
---

# Intent: small follow-ups to holding the plan row during session actions

## Problem

Three leftovers from the review of #1236 (#1230). All three are still true at
`7207649c`.

1. A person's action holds the plan's job row as `running`. The cap on running
   plans (`PFACTORY_MAX_CONCURRENT_PLANS`, default 4) counts that row. An emit
   can hold it for minutes, so new runs wait for work that is not a run.
2. A staged plan refuses waive, re-gate and access approval until its first
   stage setup has made `stage_state`. The answer is "awaits its stage
   bootstrap; retry after it". Since #1234 a failed setup is no longer retried
   by itself, so the advice is wrong and the setup is not named.
3. The waive and access approval routes call the synchronous service on the
   event loop. Its database calls and the credential probe block every other
   request.

## Proposed outcome

- **O1.** A held row does not take one of the running-plan slots.
- **O2.** The refusal is true in every state. It names the first stage setup
  (repository and issue, when both are known). It says to retry only when the
  stage poller will run the setup.
- **O3.** Waive and access approval do their work off the event loop.

## Affected users and systems

Portal and API users who waive or approve access. Deployments that set
`DATABASE_URL` (the job store). The `job_states` table: one new key in the
existing `admission` JSON, no schema change.

## Constraints

- Admission stays multi-replica safe. The cap on real runs does not change.
- No new setting, table, column or dependency.
- `apps/backend/plan/service.py` is being changed by #1246 and #1224 too: keep
  the change to `_refuse_before_bootstrap` and one small helper it calls.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23:

- Point 1: leave holds out of the count instead of only documenting it.
- Point 2: name the setup; do not store the failure's error text.
- Point 2: say "retry after it" only when the poller will run the setup. In
  every other state use one neutral sentence. Claim no failure and no run.
  Leave the issue reference out when the repository or number is missing.
- Point 1: a normal grant removes the hold key. An unreadable or missing key
  counts as a run. Counting one too many is better than one too few.
- Point 3: only the two routes the issue names.
