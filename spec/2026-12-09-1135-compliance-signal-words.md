---
status: approved
issue: 1135
intent: intent/2026-12-09-1135-compliance-signal-words.md
---

# Spec: the compliance lens stops treating everyday words as personal-data signals

## Design

In `apps/backend/plan/review/lenses/compliance.py` (lines 69-76 on dev), each signal now needs a user context:

- `_CONTACT_RE` drops the bare `messag(?:es?|ing)` alternative. In its place it matches messaging between people only:
  - `(?:direct|private|in[\s-]app|instant)\s+messag(?:es?|ing)`;
  - `messag(?:es?|ing)\s+(?:between|with|to)\s+(?:other\s+)?(?:users|people|members|friends)`;
  - `send\s+messages?\s+to\s+(?:other\s+)?(?:users|people|members|friends)`.

  `chat`, `direct messages`, `dms`, `user-to-user`, `connect with`, `friend requests` and `contact (other) users` stay as they are.
- `_PROFILING_RE` drops the bare `match(?:ing|es|ed)?` alternative. In its place it matches people-matching only:
  - `matchmaking`;
  - `matching\s+(?:algorithm|engine|system|users|people|members|profiles)`;
  - `(?:their|your|user|users'?)\s+matches`;
  - `match(?:es|ed|ing)?\s+(?:users|people|members|profiles)\b`.

  `recommend\w*`, `suggest… people/friends/users`, `personali[sz]\w+` and `ranking algorithm` stay as they are.

No other code changes. `processes_personal_data` and the `is_social` check (`:500`) keep using the same two names.

## Alternatives rejected

- **A stop-list of phrases** ("error message", "matches the spec"). Every new phrase would need adding.
- **Dropping the two signals.** That loses true positives on social plans.

## Risks

- A real social plan phrased differently ("users can message each other") would no longer count as contact. The `messag… with/to … users` form keeps the common phrasing. The regression test runs every existing social fixture in `tests/test_compliance_lens.py` and `tests/test_compliance_contract.py` unchanged.

## Verification

- O1: new tests in `tests/test_compliance_lens.py`:
  - `processes_personal_data` is False, and the lens returns no profiling, user-contact or age/jurisdiction finding, for "prints an error message", "the output matches the spec", "regex matching" and "pattern matching".
  - The #1135 word-frequency CLI text ("a CLI that counts word frequencies, prints an error message on bad input, and the output matches the golden file") gives no blocking finding.
- O2: the existing `test_social_spec_raises_every_expected_finding`, `test_processes_personal_data_detection` and `tests/test_compliance_contract.py` pass unchanged. A new case confirms that "users can send messages to other users" and "matching algorithm" still count.
