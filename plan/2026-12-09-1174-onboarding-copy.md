---
status: approved
issue: 1174
spec: spec/2026-12-09-1174-onboarding-copy.md
tiers:
  1: "standard — five string values in three locale files; checked by a JSON assertion, grep, and the frontend checks"
reviewers:
  - codex (plan) # agent-team default; step 1 is standard
  - codex (diff) # the manager (Claude) implements step 1
files:
  - apps/frontend-web/src/shared/i18n/locales/en/onboarding.json
  - apps/frontend-web/src/shared/i18n/locales/fr/onboarding.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/onboarding.json
  - intent/2026-12-09-1174-onboarding-copy.md
  - spec/2026-12-09-1174-onboarding-copy.md
  - plan/2026-12-09-1174-onboarding-copy.md
dependencies: []
---

# Plan: onboarding wizard copy says what PFactory is for

PFactory, branch `fix/1174-onboarding-copy`, base `dev`. The manager does
the one step in this session.

## Decisions carried from the spec

Replace exactly these values. Keys, every other value, and the files'
two-space JSON formatting stay as they are.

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

The same table, read by the step 1 check:

```json copy-table
{
 "en": [
  [
   "welcome.features.aiPowered.title",
   "AI-Powered Development",
   "AI-Powered Planning"
  ],
  [
   "welcome.features.aiPowered.description",
   "Generate code and build features using Claude Code agents",
   "Turn an issue into a draft intent, spec and plan for you to review"
  ],
  [
   "welcome.features.specDriven.description",
   "Define tasks with clear specifications and let PFactory handle the implementation",
   "Approve each stage, then hand the approved plan to AIFactory for implementation"
  ],
  [
   "completion.subtitle",
   "PFactory is ready to help you build amazing software",
   "PFactory is ready to help you plan your next change"
  ],
  [
   "completion.finish",
   "Finish & Start Building",
   "Finish & Start Planning"
  ]
 ],
 "fr": [
  [
   "welcome.features.aiPowered.title",
   "Développement assisté par IA",
   "Planification assistée par IA"
  ],
  [
   "welcome.features.aiPowered.description",
   "Générez du code et construisez des fonctionnalités avec les agents Claude Code",
   "Transformez un ticket en brouillon d'intention, de spécification et de plan à relire"
  ],
  [
   "welcome.features.specDriven.description",
   "Définissez des tâches avec des spécifications claires et laissez PFactory gérer l'implémentation",
   "Approuvez chaque étape, puis confiez la mise en œuvre du plan approuvé à AIFactory"
  ],
  [
   "completion.subtitle",
   "PFactory est prêt à vous aider à construire des logiciels incroyables",
   "PFactory est prêt à vous aider à planifier votre prochain changement"
  ],
  [
   "completion.finish",
   "Terminer et commencer à construire",
   "Terminer et commencer à planifier"
  ]
 ],
 "pt-BR": [
  [
   "welcome.features.aiPowered.title",
   "Desenvolvimento com IA",
   "Planejamento com IA"
  ],
  [
   "welcome.features.aiPowered.description",
   "Gere código e construa funcionalidades usando agentes Claude Code",
   "Transforme uma issue em um rascunho de intenção, especificação e plano para revisão"
  ],
  [
   "welcome.features.specDriven.description",
   "Defina tarefas com especificações claras e deixe o PFactory cuidar da implementação",
   "Aprove cada etapa e envie o plano aprovado ao AIFactory para implementação"
  ],
  [
   "completion.subtitle",
   "PFactory está pronto para ajudá-lo a construir software incrível",
   "PFactory está pronto para ajudá-lo a planejar sua próxima mudança"
  ],
  [
   "completion.finish",
   "Finalizar e Começar a Construir",
   "Finalizar e Começar a Planejar"
  ]
 ]
}
```

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Feature cards, completion subtitle and finish button describe the planning job in en, fr and pt-BR | step 1 check: each locale equals its dev base plus exactly the planned edits, and each key holds its new value | pre-merge |
| O2 Nothing else changes | the same byte comparison (no other edit inside the files); git diff --name-only against the merge base lists only the three locale files and the artifacts; typecheck, lint and vitest pass | pre-merge |

## Steps

1. `apps/frontend-web/src/shared/i18n/locales/{en,fr,pt-BR}/onboarding.json`: replace the five values per
   locale from the table, as exact string edits on the value text (no
   re-serialisation of the file). → verify by:
   ```bash
   python3 - <<'PY'
   import json, pathlib, re, subprocess
   plan = pathlib.Path("plan/2026-12-09-1174-onboarding-copy.md").read_text()
   table = json.loads(re.search(r"```json copy-table\n(.*?)\n```", plan, re.S).group(1))
   base_ref = subprocess.run(["git", "merge-base", "origin/dev", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
   for loc, edits in table.items():
       path = f"apps/frontend-web/src/shared/i18n/locales/{loc}/onboarding.json"
       want = subprocess.run(["git", "show", f"{base_ref}:{path}"], capture_output=True, text=True, check=True).stdout
       for key, old, new in edits:
           o, n = json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)
           assert want.count(o) == 1, (loc, key, "old value not found exactly once")
           want = want.replace(o, n)
       got = pathlib.Path(path).read_text()
       assert got == want, (loc, "file is not the base plus exactly the planned edits")
       data = json.loads(got)
       for key, _, new in edits:
           value = data
           for part in key.split("."):
               value = value[part]
           assert value == new, (loc, key)
   print("ok")
   PY
   git diff --name-only "$(git merge-base origin/dev HEAD)" HEAD
   cd apps/frontend-web && npm run typecheck && npm run lint && npm test
   ```
   Deps: none
   Traps: keep non-ASCII characters as UTF-8 (the files are not
   `\u`-escaped); every locale changes in the same commit.

## Tests

The commands in step 1. The JSON assertion compares each key to the table.

## Post-merge

None.

## Rollback

Revert the squash commit on `dev`.

## Deviations

None yet.

### Evidence

- 1: step 1 check (copy-table byte comparison) → `ok` (before the edit: AssertionError ('en', 'file is not the base plus exactly the planned edits'))
- 1: `git diff --stat` → 3 files changed, 15 insertions(+), 15 deletions(-)
- O1: step 1 check → ok for en, fr, pt-BR (five keys each)
- O2: `npm run typecheck` → ok; `npm run lint` → 0 errors; `npm test` → 544 passed, 6 skipped (46 files)

### Review triage

- codex-plan r1: 3 findings
- codex-plan r1 F1 [blocker] "Turn an idea or issue into an intent, spec and plan with Claude Code agents" overclaims: staged planning needs an issue and the default decomposer is deterministic => fixed (spec: "Turn an issue into a draft intent, spec and plan for you to review")
- codex-plan r1 F2 [blocker] the JSON-parse and grep checks pass with the old copy and miss edits inside allowed files => fixed (step 1 check rebuilds each file from the merge base plus the planned edits and compares byte for byte)
- codex-plan r1 F3 fr/pt-BR hand-off strings unclear about what AIFactory builds => fixed (spec: "confiez la mise en œuvre du plan approuvé à AIFactory", "envie o plano aprovado ao AIFactory para implementação")
- codex-plan r1 note: "Finish & Start Building" button beside the new copy => fixed (completion.finish added to the table)
- codex-diff r1: 1 finding
- codex-diff r1 F1 [blocker] the vitest pass is unverified: the reviewer's read-only sandbox could not write Vite's temp config (EROFS); step 1 check, scope, typecheck and lint confirmed => fixed (settled by the PR's CI frontend test job on the reviewed head; the manager's local run passed)
