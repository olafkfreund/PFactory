---
status: approved
issue: 1312
author: olafkfreund
---

# Intent: a ticked "delegate" box never turns into a build here (#1312)

## Problem

A person ticks "Delegate coding to the project's autonomous agent" in the wizard, presses Start,
and gets a normal local run, which is paid. Nothing on the page says so.

The issue says the field is dropped on create. For the wizard it is not: the wizard posts to
`POST /api/projects/{id}/tasks`, which saves the whole `metadata`. The local run comes from
Start: the wizard links no issue, and a ticked task without one falls through to the local
build. The field is dropped by `POST /api/tasks`, by a task update, and from the task the
page reads back.

## Proposed outcome

- **O1.** The choice is kept on create, and on update when it is sent; the page reads it back.
- **O2.** Start hands over a ticked task with a linked issue, and the server follows it through
  one queue record; the Auto-Fix round does not import it again.
- **O3.** A ticked task that cannot be handed over gets 409 with our own text, and nothing starts.
- **O4.** Recover and plan approval do not build a ticked task here.
- **O5.** The page shows why Start was refused.

## Affected users and systems

People who tick the box; the model and agent bill; the task wizard and task cards.

## Constraints

No exception text in an HTTP answer. No new setting. What the follower (#1310) does is unchanged.

## Open questions

- The wizard has no way to link an issue, so a task made there can be ticked but never handed
  over; it now gets the refusal. Linking an issue from the wizard would be a new feature.
