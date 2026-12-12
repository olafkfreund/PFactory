---
status: approved
issue: 1115
author: olafkfreund
---

# Intent: ingest-approved follow-ups (claim lease, 409, job row, tests)

## Problem

The Opus verification of PR #1114 (Factory#3865) left six follow-ups on the approved-artifact intake
(`POST /api/mcp-stdio/plan/sessions/ingest-approved`). None blocked the merge; all are still open.

1. **Claim lease.** The artifact-review claim is taken with the emit lease TTL (default 1800 s) and is
   never renewed. A pod killed mid-review blocks every resubmit of the same triple with 409 for up to
   30 minutes. A review that runs longer than the TTL lets a second replica take the claim.
2. **409.** A concurrent caller waits about 1 s and then gets 409, while a review takes much longer.
   The in-process path and the cross-replica path word the 409 differently, and neither sends
   `Retry-After`. The cross-replica wait re-lists every session about 40 times per waiting request.
3. **Job row.** `ingest_approved_async` writes one `artifact-review:<uuid>` job row per request, and
   the row always ends as `emitted`, also on dedupe or when nothing was emitted. `job_states` then
   shows emitted plans that do not exist.
4. **Tests.** Readback mismatch → `unknown` is not tested through the service. "Hard failure blocks
   emit" stops at the approval gate and never reaches the readiness gate. The crash-mid-review test
   raises `KeyboardInterrupt`, which runs the cleanup a killed process never runs. Durable admission
   is tested against a fake JobStore.
5. **Router.** The route answers every `PlanServiceError` with a 409 that reads as "retry", also for
   errors a retry cannot fix.
6. **Parser.** A numbered line inside a code fence under `## Steps` starts a new step.

## Proposed outcome

- A pod killed mid-review frees the claim in about one minute. A healthy review of any length keeps it.
- Both "busy" paths answer the same 409 message with a `Retry-After` header. A waiting request lists
  sessions at most twice.
- No `artifact-review:*` row is left in `job_states` after a request ends, and none is ever `emitted`.
- The four test gaps are closed with tests that fail on the old behaviour where the old behaviour was wrong.
- Only "busy" answers 409 with `Retry-After`. Bad input answers 422. Other service errors answer 409
  without `Retry-After`.
- A numbered line inside a code fence stays in the step it belongs to.

## Affected users and systems

- PFactory backend (`apps/backend/plan`) and web server (`apps/web-server/server`).
- Callers of `plan_ingest` for approved artifacts: the Factory CLI and MCP clients.
- Operators who read `job_states` (admission cap, KEDA, portal counts).

## Constraints

- `apps/backend/plan/service.py` is edited by other teams in this wave: change only the
  ingest-approved block and its helpers.
- No change to the emit lease of live emits or to the issue-intake claim.
- No schema migration.
- No cluster, gitops or secret changes.

## Open questions

None.
