---
status: approved
issue: 1113
author: olafkfreund
---

# Intent: say that an angle-bracket `system` placeholder trips the intake injection scan

Notation: this file writes the placeholder as `&lt;system&gt;` (HTML entities). Read it as the
word `system` between a real less-than and greater-than sign. The literal form is not written
here because this file may itself be ingested and scanned.

## Problem

PFactory scans untrusted intake text for prompt-injection payloads
(`apps/backend/plan/detect/content_scan.py`, `scan_text`). One pattern is the role tag
`&lt;system&gt;`. The pattern does not look at context, so the ordinary Nix flake placeholder
`packages.&lt;system&gt;.factory-cli`, written inside inline code, matches it.

Approved intent/spec/plan artifacts ingested through
`POST /api/mcp-stdio/plan/sessions/ingest-approved` are marked `untrusted_user_content`
(`apps/backend/plan/ingest/artifacts.py:81`), so they are scanned. A match sets the scan verdict
to `flagged`, which forces the plan to the hard tier (`route_tier` in
`apps/backend/plan/service_helpers.py:134-147`). During the Factory#3865 live test this left hard
review failures that blocked approval until the artifacts were reworded to `${system}` and
approved again.

The behaviour is safe: a flag sends the plan to a human. But it is written down nowhere and no
test pins it, so:

- every author of a Nix-flavoured plan finds it by tripping the scan;
- nothing fails if someone later changes the pattern by accident, in either direction.

## Proposed outcome

- The agent-facing guide and the handover skill say that a literal `&lt;system&gt;` in an
  untrusted intake body is flagged and sent to human review, and that `${system}` is the house
  spelling in intent, spec and plan files.
- A test pins today's behaviour: the angle-bracket form in a code span is flagged, the `${system}`
  form is clean.
- The scanner is unchanged.

## Affected users and systems

- Authors (people and agents) of intent/spec/plan artifacts that mention Nix flake outputs.
- PFactory repo only: two documentation files, one test file, `CHANGELOG.md`.
- No runtime behaviour, API, schema or deployment changes.

## Constraints

- Must not edit `apps/backend/plan/detect/content_scan.py`. It is a security control and the
  owner has not decided whether to change it.
- Must not edit `tests/fixtures/factory_artifacts/3865/{spec,plan}.md`. They contain the
  angle-bracket form (spec line 24, plan lines 315 and 317) and are real approved artifacts.
- Must not weaken or reword the existing flag-to-human behaviour.
- Other teams are changing nearby code in the same wave: keep the diff minimal.

## Open questions

1. Owner decision, not answered here: should the scan ignore a role-tag match inside a code span
   when the surrounding token is clearly a code identifier (for example a dot on both sides),
   while still flagging the bare tag? Until the owner decides, the pull request says
   `Refs #1113`, not `Closes #1113`.
