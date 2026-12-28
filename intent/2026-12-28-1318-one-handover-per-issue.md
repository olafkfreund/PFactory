---
status: approved
issue: 1318
author: olafkfreund
---

# Intent: one hand-over to the coding agent per issue (#1318)

## Problem

Two tasks in one project can be linked to the same issue. Start hands the issue to the coding
agent for both: the provider is asked twice and the work may be paid for twice. The claim and the
`delegation.json` check belong to one task folder. Auto-Fix has a lock per issue, but Start does
not take it, and neither looks at other tasks.

## Proposed outcome

- **O1.** A second task on a handed-over issue is refused by Start and by Auto-Fix.
- **O2.** Two hand-overs of one issue at the same moment give one.
- **O3.** An unconfirmed hand-over of another task counts too.
- **O4.** The same number in another repository the project had before does not count.
- **O5.** The refusal is a 409 with a fixed text, and nothing is changed.

## Affected users and systems

People who start tasks that are linked to an issue; the coding-agent bill; Start and Auto-Fix.

## Constraints

No exception text in an HTTP answer. No new setting and no second lock for one thing.

## Open questions

- None. Releasing an unconfirmed hand-over stays with Recover on the task that made it.
