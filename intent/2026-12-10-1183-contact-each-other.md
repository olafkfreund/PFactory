---
status: approved
issue: 1183
author: olafkfreund
---

# Intent: the compliance lens sees "messages to each other" and "to another user"

## Problem

`_CONTACT_RE` (`apps/backend/plan/review/lenses/compliance.py`) matches neither "users send messages to each other" nor "send a message to another user". Both are user-to-user contact, so plans phrased that way get no user-contact, age or jurisdiction findings. Found in the #1180 diff review.

## Proposed outcome

- **O1.** "users send messages to each other" and "send a message to another user" (and the same with "person" or "member") are flagged as user-contact.
- **O2.** Every phrase the current tests treat as not contact is still not flagged.

## Affected users and systems

PFactory plan review (compliance lens).

## Constraints

Narrow alternatives only; no change to the other patterns.

## Open questions

None.
