---
status: approved
issue: 1274
author: olafkfreund
---

# Intent: an emitted or discarded plan session is final (#1274)

## Problem

An `emitted` session has a live epic on the git provider. A `discarded` session was abandoned.
Only the edit (`update_plan`) respects this. Checked on `dev` at `a2cf65bf`:

- Reject turns an emitted or discarded session into `rejected` and sends a `rejected` completion
  event. The Emit tab then disappears.
- Process (REST and MCP `plan_process`) re-plans an emitted or discarded session. The old approval
  is gone and a discarded plan is alive again.
- Approve turns either one back into `approved`.
- A discarded session that was approved can still be emitted.
- An emitted session can be discarded, and a discarded session can then be deleted.
- The portal's Approval tab offers Approve and Reject on an emitted or discarded session.

## Proposed outcome

- **O1.** Approve, reject and process are refused on an emitted or discarded session, over REST and
  MCP. The session and its job row stay as they were, and no completion event is sent.
- **O2.** No other action changes a final session: an emitted one cannot be discarded, and a
  discarded one cannot be waived, re-gated, given access, emitted or polled.
- **O3.** A rejected plan can still be processed again.
- **O4.** The portal offers no action that would be refused, and says why.

## Affected users and systems

Portal users, MCP agents and REST callers of PFactory. CFactory sees fewer wrong `rejected` events.

## Constraints

- No new setting, table or dependency.
- The contract emit after the issue emit (#317) and the recovery of a `handoff_pending` stage must
  keep working on an emitted session.
- #1273 and #1275 are handled elsewhere: their code is left alone.

## Open questions

None. Settled below, each decided by the manager on the owner's pre-approval of 2026-12-23:

- `emitted` and `discarded` are final for approve, reject and process. The refusal is the same as
  the one for an edit. A rejected plan may be processed again.
- Waive, re-gate and access approval stay open on an emitted session, because the contract emit
  that follows may need them.
- An emitted session cannot be discarded.
