---
status: approved
issue: 1316
author: olafkfreund
---

# Intent: re-process a plan with new text only in the version the caller read

Taken from the approved CFactory#723 intent. The owner agreed on 2026-12-28 that
approving the CFactory#723 spec approves this file.

## Problem

CFactory needs to send changed text to a plan that waits for approval.
`POST /api/plan/sessions/{id}/process` takes an edit without a guard: it overwrites
a plan edited after the caller read it, and drops an approval given in between. An
edit also leaves the original `raw_text` and the old criteria, and the review rules
read both.

## Proposed outcome

- **O1.** A caller can read an id of the exact content of a plan.
- **O2.** New text replaces the description, the criteria and the original text together.
- **O3.** A plan approved, emitted or edited after the caller read it is left as it is,
  and the caller gets a 409 that says what it is now.
- **O4.** A caller that sends none of the new fields sees no change.

## Affected users and systems

CFactory, which is deployed after this. The portal and the MCP tools do not change.

## Constraints

The check holds against approve, in one process and between replicas. No migration.

## Open questions

None.
