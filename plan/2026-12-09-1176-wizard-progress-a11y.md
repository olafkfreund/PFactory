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

- Step 1, after agy diff review r1 F2: the `ol` also gets `role="list"`. Tailwind's preflight sets `list-style: none`, and Safari/VoiceOver then drops the implicit list role. Markup and attributes only, no visual change; the test's `getByRole('list')` still passes.
  The redundant role trips `jsx-a11y/no-redundant-roles` (blocking lint in CI), so the line carries a one-line `eslint-disable-next-line` with that reason. `npm run lint` → 0 errors after the change.

### Evidence

- 1 red: `npx vitest run src/components/onboarding/WizardProgress.test.tsx` against the old component → 1 failed
- 1: same command after the change → 1 passed
- 1: `git diff -U0 -- src/components/onboarding/WizardProgress.tsx | grep '^[-+].*className'` → the div→ol and div→li element lines, the Check icon line gaining aria-hidden (classes unchanged on all three) and the added sr-only span
- O1: WizardProgress.test.tsx → passed (labelled list, aria-current="step" on item 2 only, completed text in item 1 only)
- O2: `npm run typecheck` → ok; `npm run lint` → 0 errors; `npm test` → 46 of 47 files pass, 544 passed, 6 skipped; 1 failure in src/__tests__/project-routing.test.tsx ("returns to an unauthenticated project deep link after login") is flaky and unrelated: run alone 3 times it passed 2, failed 1

### Review triage

- codex-plan r1: not obtained (Codex usage limit: "try again at Dec 10th, 2026 11:52 PM"; the run failed with backend_failed before reading anything)
- agy-diff r1: 2 findings
- agy-diff r1 F1 the className-check evidence line omitted the Check icon line (classes unchanged) => fixed (evidence line corrected)
- agy-diff r1 F2 Safari/VoiceOver drops list semantics on an ol with list-style none unless role="list" is set => fixed (role="list" added; see Deviations)
