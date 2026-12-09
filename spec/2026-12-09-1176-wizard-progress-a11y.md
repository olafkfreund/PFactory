---
status: approved
issue: 1176
intent: intent/2026-12-09-1176-wizard-progress-a11y.md
---

# Spec: onboarding progress steps are announced to screen readers

## Design

In `apps/frontend-web/src/components/onboarding/WizardProgress.tsx`:

1. The outer `<div className="flex items-center justify-center">` becomes
   `<ol className="flex items-center justify-center" aria-label={t('wizard.progressLabel')}>`,
   and each step's wrapper `<div key={step.id} className="flex items-center">`
   becomes an `<li>` with the same classes and
   `aria-current={isCurrent ? 'step' : undefined}`.
2. The tick icon gets `aria-hidden="true"`; the step number gets
   `aria-hidden="true"` too, because the ordered list already numbers the
   steps.
3. After the visible step label, a completed step adds
   `<span className="sr-only">, {t('wizard.stepCompleted')}</span>`.
4. The connecting line gets `aria-hidden="true"`.
5. The component calls `useTranslation('onboarding')` itself. Its props
   and its caller (`OnboardingWizard.tsx`) do not change.

`ol` and `li` take Tailwind classes, and Tailwind's preflight already
removes list markers and padding, so nothing moves on screen.

Two new keys in the `wizard` object of each `apps/frontend-web/src/shared/i18n/locales/<locale>/onboarding.json`,
after `helpText`:

| Locale | `wizard.progressLabel` | `wizard.stepCompleted` |
|---|---|---|
| en | Setup progress | completed |
| fr | Progression de la configuration | terminée |
| pt-BR | Progresso da configuração | concluída |

`sr-only` is the Tailwind utility the codebase already uses for hidden
labels (for example `components/RateLimitIndicator.tsx`).

A new test, `apps/frontend-web/src/components/onboarding/WizardProgress.test.tsx`, renders three steps (the first completed, the second
current). It checks for a list named by `wizard.progressLabel`, three list
items, `aria-current="step"` only on the second, and the completed text
only on the first. Tests run without initialising i18n, so `t()` returns
the key.

## Alternatives rejected

- **`aria-label` on each circle.** That repeats the visible label and still
  gives no list or current-step semantics.
- **A `completedLabel` prop passed from `OnboardingWizard`.** That changes
  the caller in each portal for no gain; the component can translate
  itself.

## Risks

- A browser stylesheet without Tailwind's preflight would show list
  markers. The app always loads Tailwind, and the visual check below
  covers it.
- An existing test that queries the indicator by its `div` structure. A
  search of the onboarding tests finds no such query.

## Verification

- O1: the new `WizardProgress.test.tsx` passes, and fails against the old
  component.
- O2: `npm run typecheck`, `npm run lint` (0 errors) and `npm test` pass.
  `git diff` shows only the attribute, element-name and hidden-text
  changes listed above (no class changes).

