---
status: approved
issue: 1183
intent: intent/2026-12-10-1183-contact-each-other.md
---

# Spec: the compliance lens sees "messages to each other" and "to another user"

## Design

Add two alternatives to `_CONTACT_RE`:

- `messag(?:es?|ing)\s+to\s+each\s+other`
- `messag(?:es?|ing)\s+to\s+another\s+(?:user|person|member)`

The existing `send\s+messages?\s+to\s+...` alternative is covered by the second, because "send a message to another user" contains "message to another user". The closing `\b` of the group still applies.

## Alternatives rejected

- Matching bare "to another": would flag "forward the message to another service".

## Risks

A plan that says "send an error message to another user" is flagged. That is the same trade the owner accepted in #1180 for "to people" and "to members".

## Verification

- O1: positive cases in `test_people_messaging_and_matching_still_count` (`tests/test_compliance_lens.py`).
- O2: the existing negatives in `test_everyday_words_are_not_personal_data_signals` pass unchanged, plus "forward the message to another service" as a new negative.
