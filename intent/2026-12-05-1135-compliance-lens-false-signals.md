---
status: approved
issue: 1135
author: olafkfreund
---

# Intent: compliance lens must not read "error message" or "regex matching" as personal data

## Problem

The compliance review lens decides whether a plan handles personal data by searching the plan text
for signal words. Two of those signals are too broad:

- the user-contact signal matches any form of "message", so "prints an error message" counts as
  users contacting each other;
- the profiling signal matches any form of "match", so "regex matching", "pattern matching" and
  "the output matches the spec" count as matching people.

The Factory E2E campaign (olafkfreund/Factory#3882, session
`288-wordfreq-deterministic-word-frequency-cli`, 2026-11-24) hit this with a stdlib word-frequency
CLI that processes no personal data. The plan received:

- "No age assurance stated" (high, blocking);
- "No target jurisdiction stated" (high);
- "User-to-user contact without trust and safety controls" (medium);
- the readiness hard failures `no-blocking-findings` and `jurisdictions-declared`.

Reproduced on `origin/dev` at 6fdf1d6d: a word-frequency CLI plan whose text contains "regex
matching", "pattern matching", "matches the spec" and "prints an error message" is reported as
processing personal data and gets five compliance findings. The same plan without those four
phrases gets none.

## Proposed outcome

- A plan whose only "message" or "match" wording is technical ("error message", "regex matching",
  "pattern matching", "the output matches the spec") is not treated as processing personal data.
  It gets no age, jurisdiction, profiling or user-contact finding, and `jurisdictions-declared`
  reports not applicable.
- A plan that describes people messaging or being matched ("direct messages", "in-app messaging",
  "matching algorithm", "chat with their matches") is still flagged exactly as today.

## Affected users and systems

- PFactory plan review: the compliance lens (`apps/backend/plan/review/lenses/compliance.py`).
- Its three consumers, which share the same signals: the readiness check `jurisdictions-declared`
  (`apps/backend/plan/review/readiness/checks.py`), the emitted compliance block
  (`apps/backend/plan/emit/compliance_block.py`, field `data_classes`), and the lens findings.
- Anyone submitting a non-personal plan (CLI tools, infrastructure, libraries) to PFactory, and
  the Factory E2E campaign.

## Constraints

- Must not weaken detection for real social or messaging products: every existing compliance test
  stays green unchanged.
- Must not touch the "already addressed" escape patterns or the constitution clause classifier.
- Smallest change: other teams are editing nearby code in the same wave.
- No cluster, secret or factory-gitops change.

## Open questions

None. The other broad signals (`accounts?`, `profiles?`, `geo\w*`, `chat`, `connect with`) can
also misfire on technical plans, but they are outside this issue.
