---
status: approved
issue: 1176
spec: spec/2026-12-09-1176-wizard-progress-a11y.md
tiers:
  1: "standard — markup and aria changes in one component, two i18n keys in three locales, one new test"
reviewers:
  - codex (plan) # agent-team default; the step is not light
  - codex (diff) # the manager (Claude) implements step 1
files:
  - apps/frontend-web/src/components/onboarding/WizardProgress.tsx
  - apps/frontend-web/src/components/onboarding/WizardProgress.test.tsx
  - apps/frontend-web/src/shared/i18n/locales/en/onboarding.json
  - apps/frontend-web/src/shared/i18n/locales/fr/onboarding.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/onboarding.json
  - intent/2026-12-09-1176-wizard-progress-a11y.md
  - spec/2026-12-09-1176-wizard-progress-a11y.md
  - plan/2026-12-09-1176-wizard-progress-a11y.md
dependencies: []
---

# Plan: onboarding progress steps are announced to screen readers

PFactory, branch `fix/1176-wizard-progress-a11y`, base `dev`. The manager
does the one step. The same change goes to AIFactory#2320 and TFactory#1760.

## Decisions carried from the spec

- `apps/frontend-web/src/components/onboarding/WizardProgress.tsx`: the outer `div` becomes an `ol` with
  `aria-label={t('wizard.progressLabel')}`. Each step wrapper becomes an
  `li` with `aria-current={isCurrent ? 'step' : undefined}`. The tick icon,
  the step number and the connecting line get `aria-hidden="true"`. A
  completed step adds `<span className="sr-only">, {t('wizard.stepCompleted')}</span>`
  after its visible label. The component calls `useTranslation('onboarding')`.
  Classes, props and the caller do not change.
- New keys in `wizard`, after `helpText`, in each locale:

| Locale | `wizard.progressLabel` | `wizard.stepCompleted` |
|---|---|---|
| en | Setup progress | completed |
| fr | Progression de la configuration | terminée |
| pt-BR | Progresso da configuração | concluída |

- New test `apps/frontend-web/src/components/onboarding/WizardProgress.test.tsx`: three steps, the first completed and the second
  current. Expect a list named `wizard.progressLabel` with three items,
  `aria-current="step"` only on item 2, and the text `wizard.stepCompleted`
  only inside item 1. Uninitialised i18n returns keys.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 The indicator is a labelled list, the current step is marked, and completed steps say completed | npx vitest run src/components/onboarding/WizardProgress.test.tsx passes; it fails against the old component | pre-merge |
| O2 No visual change, and the frontend checks pass | git diff of the component shows no className change; npm run typecheck, lint (0 errors) and test pass | pre-merge |

## Steps

1. Write `apps/frontend-web/src/components/onboarding/WizardProgress.test.tsx` first and run it red against the old component. Then
   change `apps/frontend-web/src/components/onboarding/WizardProgress.tsx` and add the two keys to the three locale files, as
   text insertions after `helpText` that keep the files' formatting.
   → verify by:
   ```bash
   cd apps/frontend-web
   npx vitest run src/components/onboarding/WizardProgress.test.tsx
   git diff -U0 -- src/components/onboarding/WizardProgress.tsx | grep '^[-+].*className' ; echo "className lines changed: expect only the div->ol/li element lines"
   npm run typecheck && npm run lint && npm test
   ```
   Deps: none
   Traps: AIFactory has a locale-parity test, so every locale gets both
   keys; keep UTF-8 characters unescaped in the JSON; `aria-hidden` on
   the lucide icon, not on its wrapper.

## Tests

The commands in step 1.

## Post-merge

None.

## Rollback

Revert the squash commit on `dev`.

## Deviations

None yet.

### Evidence

### Review triage

- codex-plan r1: not obtained (Codex usage limit: "try again at Dec 10th, 2026 11:52 PM"; the run failed with backend_failed before reading anything)
