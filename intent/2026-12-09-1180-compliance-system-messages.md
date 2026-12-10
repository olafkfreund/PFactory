---
status: approved
issue: 1180
author: olafkfreund
---

# Intent: system messages to users are not user-to-user contact

## Problem

The compliance lens (`apps/backend/plan/review/lenses/compliance.py`) decides from `_CONTACT_RE` whether a plan lets users contact each other. #1135 narrowed the pattern, but two of its alternatives still match a system talking to its users:
- `messag… to (other) users`
- `send messages to users`

So "shows an error message to users", "returns a message to users" and "send a message to users on failure" each set `is_social`. That adds the user-contact, age and jurisdiction findings to a plan that has no user-to-user contact. It is the same symptom as #1135 in another phrasing. ("An error message to the user", singular, is already clean.)

## Proposed outcome

- **O1.** Wording about the system sending messages to users does not set `is_social`. This covers error, status, notification and confirmation messages, "returns a message to users", and "send a message to users on failure".
- **O2.** Real user-to-user contact still sets it: messaging other users, messages between users, users messaging each other, direct or private messages, and every existing social fixture in `tests/test_compliance_lens.py` and `tests/test_compliance_contract.py`.

## Affected users and systems

PFactory plan review: the compliance lens and its tests. Plan authors whose plans get false findings.

## Constraints

- A missed real social feature is worse than a false finding. When the wording is ambiguous, keep flagging.
- Keep the regex linear-time.

## Open questions

None.
