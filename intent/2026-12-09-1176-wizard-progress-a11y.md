---
status: approved
issue: 1176
author: olafkfreund
---

# Intent: onboarding progress steps are announced to screen readers

## Problem

`apps/frontend-web/src/components/onboarding/WizardProgress.tsx` draws the onboarding wizard's steps as circles: a number, or a
tick icon once a step is done. A screen reader gets no list structure, is
not told which step is current, and hears nothing for a completed step's
tick. Sighted users see all three. This is the last unlabelled control
found for Factory#3873 X-6 in this portal; the shell, switchers, pipeline
strip and work cards are already labelled.

## Proposed outcome

- **O1.** A screen reader announces the progress indicator as a labelled
  list of steps, marks the current step as current, and says "completed"
  (in the user's language) for each completed step.
- **O2.** The indicator looks exactly as before, and the frontend
  typecheck, lint and tests pass.

## Affected users and systems

Screen-reader users of the PFactory onboarding wizard. The same component
is identical in AIFactory, PFactory and TFactory; each gets its own PR
(AIFactory#2320 and TFactory#1760).

## Constraints

- No visual change: only semantics, hidden text and aria attributes.
- New text goes through i18n in every shipped locale (en, fr, pt-BR).

## Open questions

None. The owner pre-approved the #3873 sweep (2026-12-09).

