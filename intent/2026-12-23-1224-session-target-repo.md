---
status: draft
issue: 1224
author: olafkfreund
---

# Intent: report the target repository on plan session rows and completion events

## Problem

`PlanSession.summary()` and `build_completion_event()` carry no repository. CFactory
(olafkfreund/CFactory#636) shows a work item to a project only when every factory that wrote to
it reported a repository of that project. So every item with a PFactory slice stays visible to
org admins only. The claim still holds on `dev` at eb615eeb: the new tests fail there (22 of 22) because
neither the row nor the event has a `repo` key.

The session already stores `repo`, but it is often text the caller typed (`ingest-text`, file
upload). `emit_repo` is where the epic issue was created, not the target of the plan.

## Proposed outcome

- **O1.** A list row and a completion event of a session with a known repository carry `repo`.
- **O2.** `repo` is null unless a configured project named the repository.

## Affected users and systems

PFactory API and completion events. CFactory reads both (`repo` on the row, top-level `repo` or
`correlation.repo` on the event) and uses them to decide who may see a work item.

## Constraints

- The value feeds an access decision in CFactory: never guess, never trust typed input alone.
- Additive only. No new dependency, setting, table or service.
- Keep the overlap with #1245 and #1246 (also in `plan/service.py`) small.

## Open questions

None. Settled below. Decided by the manager on the owner's pre-approval of 2026-12-23.

1. Which value is the target? The session's `repo`. Never `emit_repo`.
2. What is configured? A project registry record that the repo matches and whose `source` is not
   `plan-session`. `ensure_tracked_project` makes those from typed input.
3. Does an issue intake for an unregistered repository count? No. The `from-issue` caller types
   the repository and nothing checks it, so it is typed input. This narrows the manager's first
   rule ("a configured project or issue intake"), after two reviews.
