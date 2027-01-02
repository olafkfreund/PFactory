---
status: approved
issue: 1286
author: olafkfreund
---

# Intent: Approve and Send cannot be sent twice after switching plans (#1286)

## Problem

Confirmed on `origin/dev` at 448d7127. The portal keeps one `sessionLoading` flag for the pane.
Approve, Reject, Apply suggestions and Send set it, but `selectSession`
(`apps/frontend-web/src/stores/plan-store.ts`) clears it when another plan loads. Back on the
first plan, the button works again while the first request still runs. `actionBusy` (#1275) is
set only by process, save and the board actions, so it does not cover them.

On the server:

- A second live Send while the first runs is already refused with 409 (`_emit_lock`). One sent
  after it finished returns the stored record when a session store is set. Nothing to add.
- A second Approve is accepted. It waits for the first, then overwrites who approved and when,
  and writes a second audit event.
- A second Reject is accepted too. It overwrites who rejected and when, appends the reason
  again and publishes the completion event a second time.

## Proposed outcome

- **O1.** A plan reopened while its Approve, Reject, Apply suggestions or Send request runs
  shows as busy, and its buttons stay off until the request answers.
- **O2.** A second approve of an approved, unchanged plan is refused with 409 and a message
  naming the first approver; the first approval record is kept. A second reject of a rejected
  plan is refused the same way, and no second completion event is published.
- **O3.** Approvals that are needed still work: after a reject or a change to the plan, by a
  signed-in user over a shared-token approval, and by the stage machine from a PR.

## Affected users and systems

Portal users; REST and MCP callers of `plan_approve`; the hosted PFactory portal.

## Constraints

No new setting, table or dependency. #1274 merges first and changes the same method.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23:

- The marker is per plan session. A busy request on one plan does not block another plan.
- Apply suggestions and Reject are covered too in the portal: the same flag, the same fault.
- The server also refuses a second Reject. A second Apply suggestions is not refused by the
  server: the issue names Approve and Send. It is left for a follow-up.
- A signed-in user may approve again over a non-user approval, because live contract emission
  needs a user approval (`tests/test_ingest_approved.py`).
- The other three board-level gaps are out of scope: no second rule for dry-run Send, and a
  board-card process does not mark the pane.
