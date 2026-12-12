---
status: approved
issue: 1197
author: olafkfreund
---

# Intent: a one-line triple-backtick code span does not open a code fence

## Problem

`ingest_artifacts` (`apps/backend/plan/ingest/artifacts.py`) turns an approved plan's numbered steps into child issues. Its helper `_fenced` treats any line that starts with three backticks as the start of a code fence, including a line such as `` ```a``` then b ``, which is an inline code span, not a fence. No closing fence follows, so the rest of the document counts as code.

Two results, both reproduced against `origin/dev`:

- Such a line inside the steps: every later numbered step is folded into the step before it. A plan with steps First, Second, Third yields one child issue, with no error. This is a regression from #1193, which made the steps loop skip fenced lines; the commit before it yields all three.
- Such a line in a paragraph before `## Steps`: the heading is hidden and ingest fails with `ArtifactIngestError: plan needs numbered steps`. This is older than #1193.

## Proposed outcome

- **O1.** A plan whose step text contains a line starting with a one-line triple-backtick span (`` ```a``` then b ``) yields one child issue per numbered step.
- **O2.** A plan with such a line in a paragraph before `## Steps` is ingested, with all its steps.
- **O3.** Real code fences behave as today: numbered lines and `##` headings inside a fence (backtick or tilde, any length, with or without an info string) are not steps or sections.

## Affected users and systems

PFactory backend: approved-artifact intake (`plan_ingest_approved`), which reads intent, spec and plan files written by people and agents.

## Constraints

- Follow CommonMark: the info string of a backtick fence cannot contain a backtick. `apps/backend/plan/detect/content_scan.py` already applies this rule; the two must agree.
- No change to how a fence closes, to tilde fences, or to the public shape of `ingest_artifacts`.

## Open questions

None.
