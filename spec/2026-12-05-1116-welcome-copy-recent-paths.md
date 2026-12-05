---
status: approved
issue: 1116
intent: intent/2026-12-05-1116-welcome-copy-recent-paths.md
---

# Spec: planning welcome copy and no pod paths in project lists (#1116)

## Design

All changes are in `apps/frontend-web/src`.

**D1. Welcome copy (PF-5).** Replace the subtitle in two keys in each of three locales under
`shared/i18n/locales/<locale>/`:

| Locale | New text |
| ------ | -------- |
| `en` | Plan software with AI agents, then hand the approved plan to AIFactory |
| `fr` | Planifiez des logiciels avec des agents IA, puis transmettez le plan approuvé à AIFactory |
| `pt-BR` | Planeje software com agentes de IA e depois entregue o plano aprovado ao AIFactory |

- `welcome.json`, key `hero.subtitle` (rendered by `components/WelcomeScreen.tsx:52`).
- `onboarding.json`, key `welcome.subtitle` (rendered by `components/onboarding/WelcomeStep.tsx:77`).

Both keys keep their names; only the values change.

**D2. Recent Projects.** In `components/WelcomeScreen.tsx` delete the `<p>` that renders
`{project.path}` (lines 109-111). The row keeps the name, the "Initialized" badge and the relative
time. No replacement subtitle.

**D3. Projects page.** In `pages/ProjectsPage.tsx` delete the `<div>` that renders `{project.path}`
with `title={project.path}` (lines 46-48). The slug line below it stays and is the row's subtitle.
This is the same bug as D2, on the page the welcome screen links to, and it is three deleted lines.

**D4. Tests.**

- New `components/__tests__/WelcomeScreen.test.tsx`: render with one project whose path is
  `/home/nonroot/.pfactory/workspaces/x`; the name is shown, the path is not, and the subtitle is
  the new English sentence.
- `pages/__tests__/ProjectsPage.test.tsx`: one added test that the fixture path `/code/alpha` is
  not shown and the slug `alpha-app` is.

## Alternatives rejected

- **Show `project.slug` under the name in Recent Projects.** `slug` is optional on `Project`, so
  some rows would have a subtitle and some not. The name is enough there.
- **A new API field with a display path.** The constraint is no API change, and nothing useful
  would be shown.
- **Leave the Projects page for another issue.** It would leave the same pod path one click away
  and cost a second PR for three lines.
- **Rename the i18n keys.** No gain, and it would touch the components.
- **Hide other `path` uses** (Add Project's discovered-folder list, context cards). Those show paths
  the user picks or that belong to the repository content, not the workspace root of a registered
  project. Out of scope.

## Risks

- A test elsewhere asserts the old sentence or a rendered path. Checked on `origin/dev`:
  `OnboardingWizard.test.tsx:25` mocks its own subtitle string, `project-routing.test.tsx:59` mocks
  `WelcomeScreen` whole, and `ProjectsPage.test.tsx` uses the path only in the fixture.
- Other code still reads `project.path` (git status, GitHub setup). Only rendering is removed; the
  field stays.
- The French and Portuguese sentences are my translations, not reviewed by a native speaker.

## Verification

- `git grep -i "autonomously\|de manière autonome\|forma autônoma" -- apps/frontend-web/src/shared/i18n/locales/*/welcome.json apps/frontend-web/src/shared/i18n/locales/*/onboarding.json`
  prints nothing.
- `git grep -n "project\.path}" -- apps/frontend-web/src/components/WelcomeScreen.tsx apps/frontend-web/src/pages/ProjectsPage.tsx`
  prints nothing.
- `npm -w apps/frontend-web run typecheck`, `run test` and `run lint` pass (the three frontend CI
  jobs).
- After the release, the owner re-tests the prod portal.
