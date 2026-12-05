---
status: approved
issue: 1116
author: olafkfreund
---

# Intent: planning welcome copy and no pod paths in project lists (#1116)

Follow-up to `intent/2026-11-23-1116-ui-test-fixes.md`, which closed PF-1 to PF-4. This covers
what is still open on the issue.

## Problem

- **PF-5.** The PFactory welcome screen and the onboarding wizard say "Build software autonomously
  with AI-powered agents". That sentence was copied from AIFactory. PFactory plans and hands the
  approved plan to AIFactory; it does not build. The same wrong sentence is in `en`, `fr` and
  `pt-BR`.
- **Pod paths.** Under each name in Recent Projects the welcome screen prints the project's
  filesystem path inside the pod (`/home/nonroot/.pfactory/workspaces/...`). It means nothing to a
  portal user and exposes the container layout. Factory#3887 removed the same line from the project
  switcher. The Projects page prints the same path above the project slug.

## Proposed outcome

- The welcome screen and the onboarding wizard describe planning and the handover to AIFactory, in
  all three locales.
- Recent Projects and the Projects page show project names (and, on the Projects page, the slug)
  with no pod path.

## Affected users and systems

- Everyone who opens the PFactory web portal.
- Code: `apps/frontend-web` only. No backend, API, chart or cluster change.

## Constraints

- Frontend only. No new API field.
- The three locales stay in step.
- Smallest diff: other teams are changing nearby code in the same wave.
- The live re-test on prod is the owner's, after the release.

## Open questions

None.
