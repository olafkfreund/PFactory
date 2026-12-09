---
status: approved
issue: 1174
intent: intent/2026-12-09-1174-onboarding-copy.md
---

# Spec: onboarding wizard copy says what PFactory is for

## Design

Replace five string values in each `apps/frontend-web/src/shared/i18n/locales/<locale>/onboarding.json`. Keys
and every other value stay. `WelcomeStep.tsx` and `CompletionStep.tsx`
read these keys today, so no component changes.

| Locale | Key | Now | New |
|---|---|---|---|
| en | `welcome.features.aiPowered.title` | AI-Powered Development | AI-Powered Planning |
| en | `welcome.features.aiPowered.description` | Generate code and build features using Claude Code agents | Turn an issue into a draft intent, spec and plan for you to review |
| en | `welcome.features.specDriven.description` | Define tasks with clear specifications and let PFactory handle the implementation | Approve each stage, then hand the approved plan to AIFactory for implementation |
| en | `completion.subtitle` | PFactory is ready to help you build amazing software | PFactory is ready to help you plan your next change |
| en | `completion.finish` | Finish & Start Building | Finish & Start Planning |
| fr | `welcome.features.aiPowered.title` | Développement assisté par IA | Planification assistée par IA |
| fr | `welcome.features.aiPowered.description` | Générez du code et construisez des fonctionnalités avec les agents Claude Code | Transformez un ticket en brouillon d'intention, de spécification et de plan à relire |
| fr | `welcome.features.specDriven.description` | Définissez des tâches avec des spécifications claires et laissez PFactory gérer l'implémentation | Approuvez chaque étape, puis confiez la mise en œuvre du plan approuvé à AIFactory |
| fr | `completion.subtitle` | PFactory est prêt à vous aider à construire des logiciels incroyables | PFactory est prêt à vous aider à planifier votre prochain changement |
| fr | `completion.finish` | Terminer et commencer à construire | Terminer et commencer à planifier |
| pt-BR | `welcome.features.aiPowered.title` | Desenvolvimento com IA | Planejamento com IA |
| pt-BR | `welcome.features.aiPowered.description` | Gere código e construa funcionalidades usando agentes Claude Code | Transforme uma issue em um rascunho de intenção, especificação e plano para revisão |
| pt-BR | `welcome.features.specDriven.description` | Defina tarefas com especificações claras e deixe o PFactory cuidar da implementação | Aprove cada etapa e envie o plano aprovado ao AIFactory para implementação |
| pt-BR | `completion.subtitle` | PFactory está pronto para ajudá-lo a construir software incrível | PFactory está pronto para ajudá-lo a planejar sua próxima mudança |
| pt-BR | `completion.finish` | Finalizar e Começar a Construir | Finalizar e Começar a Planejar |

`completion.finish` is the finish button next to the subtitle
(`CompletionStep.tsx:158`); it said "Start Building", so it changes with
the subtitle (plan review r1).

The "memory" and "parallel" feature cards stay: they describe shared
platform features and are not part of the finding.

## Alternatives rejected

- **Rewrite the whole wizard for PFactory.** That is wider than the finding
  and would need product decisions about features.
- **Hide the feature cards.** That removes orientation instead of fixing it.

## Risks

- A test that matches the old text would fail. A search of
  `apps/frontend-web/src` and `e2e` outside the locale files found none.
- Translation quality: the fr and pt-BR strings follow the existing
  wording of the welcome subtitle in the same files.

## Verification

- O1: a check rebuilds each locale file from its `dev` merge base with
  exactly the table's edits and requires the working file to equal it
  byte for byte, then reads each key and requires its new value. Before
  the edit it fails.
- O2: the same byte comparison rules out any other edit inside the files;
  `git diff --name-only` against the merge base lists only the three
  locale files and the artifacts; `npm run typecheck`, `npm run lint` and
  `npm test` in apps/frontend-web pass.

