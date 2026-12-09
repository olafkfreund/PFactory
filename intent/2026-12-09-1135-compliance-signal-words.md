---
status: approved
issue: 1135
author: olafkfreund
---

# Intent: the compliance lens stops treating everyday words as personal-data signals

## Problem

The compliance lens decides whether a plan "processes personal data" from keyword patterns in `apps/backend/plan/review/lenses/compliance.py`. Two of them are too broad:

- `_CONTACT_RE` matches a bare `message`, `messages` or `messaging`, so "prints an error message" counts as user-to-user contact.
- `_PROFILING_RE` matches a bare `match`, `matches`, `matched` or `matching`, so "the output matches the spec" and "regex matching" count as profiling.

The Factory E2E campaign (#3882) hit this. A stdlib word-frequency CLI got the blocking findings "No age assurance stated" and "No target jurisdiction stated", plus the readiness hard failures, although it handles no personal data.

## Proposed outcome

- **O1.** A plan that mentions an error message, output that matches a spec, or regex/pattern matching gets no personal-data, profiling or user-contact finding from the compliance lens.
- **O2.** A real social plan (the existing MyFriends fixture: matching algorithm, chat with matches, direct messages) still raises every finding it raises today.

## Affected users and systems

PFactory plan review. Anyone whose plan text uses those everyday words.

## Constraints

- The lens is a review aid, not a security control. Still, it must not lose true positives on the existing social fixtures.
- Change only the two patterns and their tests.

## Open questions

None.
