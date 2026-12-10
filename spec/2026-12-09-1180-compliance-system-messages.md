---
status: approved
issue: 1180
intent: intent/2026-12-09-1180-compliance-system-messages.md
---

# Spec: system messages to users are not user-to-user contact

## Design

Narrow two alternatives of `_CONTACT_RE` (`apps/backend/plan/review/lenses/compliance.py:75-82`). "To users" alone is how a system addresses its audience, so contact "to users" now needs "other". "To people", "to members" and "to friends" keep flagging with or without "other" (owner decision 2026-12-10, after the diff review: plain "to people" is usually real contact, and ambiguous wording keeps flagging):
- `messag(?:es?|ing)\s+(?:between|with|to)\s+(?:other\s+)?(?:users|people|members|friends)` becomes `messag(?:es?|ing)\s+(?:(?:between|with)\s+(?:other\s+)?(?:users|people|members|friends)|to\s+(?:(?:other\s+)?(?:people|members)|other\s+users|friends))`.
- `send\s+messages?\s+to\s+(?:other\s+)?(?:users|people|members|friends)` becomes `send\s+messages?\s+to\s+(?:(?:other\s+)?(?:people|members)|other\s+users|friends)`.

Everything else stays: `chat`, direct, private and in-app messages, `dms`, "message (other) users" as a verb, "messaging each other", "messaging app/feature", `user-to-user`, "connect with", friend requests, and "contact (other) users". Ambiguous wording keeps flagging. The verb form "message users" is one example; the intent's "when ambiguous, keep flagging" constraint covers it.

## Alternatives rejected

- **Exclude "error|status|notification message".** It misses "returns a message to users", and the list of system nouns never ends.
- **Drop the "to" alternatives entirely.** "Send messages to other users" and "message to friends" are real contact.

## Risks

- **A plan that says only "messages to users" for real peer messaging stops flagging.** This is narrow: peer messaging nearly always also says other users, each other, between, chat or DM. The intent accepts it for the system-wording case.
- **Regex cost:** still alternation and literals, so linear.

## Verification

- **O1:** extend `test_everyday_words_are_not_personal_data_signals` with these phrases, and assert that `is_social` adds no contact, age or jurisdiction finding:
  - "shows an error message to users"
  - "returns a message to users"
  - "send a message to users on failure"
  - "sends a notification message to users"
  - "send messages to users when the export finishes"
- **O2:** the existing `test_people_messaging_and_matching_still_count` cases plus four new ones, all of which must still flag:
  - "send a message to friends"
  - "messages between users"
  - "message to other members"
  - "users exchange direct messages"
  - "send messages to people nearby"
  - "send messages to members of a group"

  The full `tests/test_compliance_lens.py` and `tests/test_compliance_contract.py` must pass.
