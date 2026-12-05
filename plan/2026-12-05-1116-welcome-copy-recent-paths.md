---
status: approved
issue: 1116
spec: spec/2026-12-05-1116-welcome-copy-recent-paths.md
coders:        # this wave is Claude-only by owner decision; steps are sequential in one worktree
  1: claude    # wave rule: every step goes to the team's Claude implementer
  2: claude    # wave rule; needs step 1 for the subtitle assertion
  3: claude    # wave rule; independent of 1 and 2
  4: claude    # wave rule; runs after 1-3
tiers:
  1: "standard — mechanical string edits, but six JSON files; checked by git grep and the step 2 test"
  2: "light — delete three lines in one component and add one small test; vitest is the check"
  3: "light — delete three lines in one page and add one test case; vitest is the check"
  4: "light — run the existing checks, open the PR, update the issue; no code"
reviewers:
  - codex          # plan review before approval (draft review below)
  - codex (diff)   # diff review after step 3, given only this plan, git diff and the reviewer contract
files:
  - plan/2026-12-05-1116-welcome-copy-recent-paths.md   # Deviations, Evidence, Review triage
  - apps/frontend-web/src/shared/i18n/locales/en/welcome.json
  - apps/frontend-web/src/shared/i18n/locales/en/onboarding.json
  - apps/frontend-web/src/shared/i18n/locales/fr/welcome.json
  - apps/frontend-web/src/shared/i18n/locales/fr/onboarding.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/welcome.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/onboarding.json
  - apps/frontend-web/src/components/WelcomeScreen.tsx
  - apps/frontend-web/src/components/__tests__/WelcomeScreen.test.tsx   # new
  - apps/frontend-web/src/pages/ProjectsPage.tsx
  - apps/frontend-web/src/pages/__tests__/ProjectsPage.test.tsx
dependencies: []
---

# Plan: planning welcome copy and no pod paths in project lists (#1116)

Branch `fix/1116-welcome-copy-recent-paths`, base `dev`, PR to `dev`. Frontend only, all paths
below are under `apps/frontend-web/src` unless they start with another folder.

## Approved decisions (from the spec)

- **D1.** The welcome subtitle becomes planning copy in two keys in each of three locales. Key
  names do not change. Exact values:

  | Locale | Value |
  | ------ | ----- |
  | `en` | `Plan software with AI agents, then hand the approved plan to AIFactory` |
  | `fr` | `Planifiez des logiciels avec des agents IA, puis transmettez le plan approuvé à AIFactory` |
  | `pt-BR` | `Planeje software com agentes de IA e depois entregue o plano aprovado ao AIFactory` |

- **D2.** Recent Projects on the welcome screen no longer prints `project.path`. No replacement
  subtitle (`slug` is optional on `Project`, so it is not used).
- **D3.** The Projects page no longer prints `project.path` or sets it as a `title`. The slug line
  stays.
- **D4.** One new test file for `WelcomeScreen`, one added test case for `ProjectsPage`.
- Not in scope: any API field, renaming keys, other places that show a path (Add Project's folder
  list, context cards), other findings on the issue, anything outside `apps/frontend-web`.

## Steps

1. `shared/i18n/locales/{en,fr,pt-BR}/welcome.json:4` (`hero.subtitle`) and
   `shared/i18n/locales/{en,fr,pt-BR}/onboarding.json:9` (`welcome.subtitle`): replace the value
   with the D1 sentence for that locale. Six one-line edits.
   → verify by
   `git grep -i "autonomously\|de manière autonome\|forma autônoma" -- 'apps/frontend-web/src/shared/i18n/locales/*/welcome.json' 'apps/frontend-web/src/shared/i18n/locales/*/onboarding.json'`
   printing nothing, and this exact-value check printing `OK` (it also proves all six files parse):

   ```sh
   python3 -I - <<'PY'
   import json
   want = {
       "en": "Plan software with AI agents, then hand the approved plan to AIFactory",
       "fr": "Planifiez des logiciels avec des agents IA, puis transmettez le plan approuvé à AIFactory",
       "pt-BR": "Planeje software com agentes de IA e depois entregue o plano aprovado ao AIFactory",
   }
   base = "apps/frontend-web/src/shared/i18n/locales"
   for loc, text in want.items():
       for name, key in (("welcome", "hero"), ("onboarding", "welcome")):
           got = json.load(open(f"{base}/{loc}/{name}.json", encoding="utf-8"))[key]["subtitle"]
           assert got == text, (loc, name, got)
   print("OK")
   PY
   ```

   Run it again in step 4 before opening the PR.
   Deps: none
   Traps:
   - `onboarding.json` line 9 ends with a comma (more keys follow); `welcome.json` line 4 does not.
     Keep each as it is.
   - Keep the files UTF-8 with the accents as literal characters (`é`, `à`), as the files already
     are, and keep the final newline (the `end-of-file-fixer` hook).
   - `fr/settings.json`, `fr/tasks.json`, `fr/terminal.json` and `pt-BR/settings.json` also contain
     "autonome"/"autônomas". They are about other things. Do not touch them.
   - Do not rename keys: `components/WelcomeScreen.tsx:52` and
     `components/onboarding/WelcomeStep.tsx:77` read them.

2. `components/WelcomeScreen.tsx:109-111`: delete the whole element

   ```tsx
   <p className="text-xs text-muted-foreground truncate mt-0.5">
     {project.path}
   </p>
   ```

   and nothing else. Then add `components/__tests__/WelcomeScreen.test.tsx`, modelled on
   `pages/__tests__/ProjectsPage.test.tsx` (`/** @vitest-environment jsdom */`, import
   `'../../shared/i18n'` for real English strings, `render`/`screen` from
   `@testing-library/react`). One test: render
   `<WelcomeScreen projects={[project]} onNewProject={vi.fn()} onOpenProject={vi.fn()} onSelectProject={vi.fn()} />`
   with
   `project = { id: 'p1', name: 'Alpha App', path: '/home/nonroot/.pfactory/workspaces/x', autoBuildPath: '', updatedAt: new Date() } as Project`
   and assert:
   - `screen.getByText('Alpha App')` is in the document;
   - `screen.queryByText(/\.pfactory\/workspaces/)` is null;
   - `screen.getByText('Plan software with AI agents, then hand the approved plan to AIFactory')`
     is in the document.

   → verify by `npm -w apps/frontend-web run test -- src/components/__tests__/WelcomeScreen.test.tsx`
   passing, and `git grep -n "project\.path" -- apps/frontend-web/src/components/WelcomeScreen.tsx`
   printing nothing.
   Deps: 1 (the subtitle assertion)
   Traps:
   - The surrounding `<div className="flex-1 min-w-0">` and the name row stay; the `Project` type
     import stays (the props use it).
   - `WelcomeScreen` renders Radix `ScrollArea`. `src/test/setup.ts` has no `ResizeObserver` stub.
     If the test throws `ResizeObserver is not defined`, stub it in this test file the way
     `components/task-detail/AgentConsole.test.tsx` does. Do not edit `setup.ts`.
   - `__tests__/project-routing.test.tsx:59` mocks `WelcomeScreen` whole; it needs no change.
   - The worktree has no `node_modules`, and the default shell has Node 22.23 while `package.json`
     requires Node 24 or newer and CI uses `.nvmrc` (26). Run every `npm` command in this plan
     under Node 26, for example `nix shell nixpkgs#nodejs_26 -c npm ci --include=dev` at the
     worktree root, then `nix shell nixpkgs#nodejs_26 -c npm -w apps/frontend-web run test -- ...`.
     Do not symlink or edit the main clone's `node_modules`.
   - The shell may export `NODE_ENV=production`; `vitest.config.ts` already pins test mode. Do not
     work around it elsewhere.

3. `pages/ProjectsPage.tsx:46-48`: delete the whole element

   ```tsx
   <div className="truncate text-sm text-muted-foreground" title={project.path}>
     {project.path}
   </div>
   ```

   and nothing else; the name `<div>` above and the slug `<div>` below stay. In
   `pages/__tests__/ProjectsPage.test.tsx` add one test case inside the existing `describe`, using
   the existing `props`: after `render(<ProjectsPage {...props} />)`,
   `screen.queryByText('/code/alpha')` is null, `screen.queryByTitle('/code/alpha')` is null and
   `screen.getByText('alpha-app')` is in the document.
   → verify by `npm -w apps/frontend-web run test -- src/pages/__tests__/ProjectsPage.test.tsx`
   passing, and `git grep -n "project\.path" -- apps/frontend-web/src/pages/ProjectsPage.tsx`
   printing nothing.
   Deps: none
   Traps:
   - Keep `path: '/code/alpha'` in the test fixture: the new assertion needs it.
   - `project.path` is still used elsewhere for behaviour (`Sidebar.tsx`, `GitHubSetupModal.tsx`,
     `GitSetupModal.tsx`, `AddProjectModal.tsx`). Do not touch those.

4. Run the whole frontend gate, commit, push, open the PR to `dev`, update the issue.
   → verify by `npm -w apps/frontend-web run typecheck && npm -w apps/frontend-web run test && npm -w apps/frontend-web run lint`
   exiting 0 under Node 26 (step 2's trap), the step 1 exact-value check printing `OK`, and the PR's `frontend (typecheck)`, `frontend (vitest)` and
   `frontend (eslint, blocking)` checks passing.
   Deps: 1, 2, 3
   Traps:
   - Lint runs `eslint . --max-warnings 3004`: the new test must add no warning.
   - Commit with hooks on. The pre-commit hook uses the main clone's backend venv by itself; if it
     asks for `apps/backend/.venv`, symlink it from the main clone. Never `--no-verify`.
   - Commit trailers are the two lines the wave rules give (Co-Authored-By, Claude-Session).
   - The PR description links `intent/`, `spec/` and `plan/` for this slug and says who did which
     step. Write `Refs #1116`, not `Closes`: the issue stays open until the owner's live re-test.
   - After the PR is open: tick PF-5 on issue #1116 and add a comment that Recent Projects and the
     Projects page no longer show pod paths, with the PR link.
   - Never merge the PR. No cluster, gitops or secret access. `gh` watch commands use
     `--interval 60`; a failure shared by every PR (for example a base-image CVE) means stop and
     report blocked.
   - Record the Codex diff review in `## Review triage`, and any deviation under `## Deviations` in
     the same commit as the code.

## Post-merge

1. Owner: after the next PFactory release, re-test the prod portal (welcome subtitle, Recent
   Projects, Projects page) and close #1116 if it is clean.

## Tests

- `npm -w apps/frontend-web run test`: all pass, including the new `WelcomeScreen.test.tsx` and the
  added `ProjectsPage` case.
- `npm -w apps/frontend-web run typecheck` and `npm -w apps/frontend-web run lint`: exit 0.
- The two `git grep` checks in steps 1 to 3 print nothing.

## Rollback

Revert the PR on `dev`. No data, API or deployment state is involved.

## Draft review

Codex plan review (`codex exec --sandbox read-only`, 2026-12-05), one round. Verdict on the first
draft: NOT READY, two findings, both confirmed and fixed in this plan before approval. No second
round was run.

- **F1, confirmed, blocker.** Step 1's check passed with five of the six subtitles wrong: the
  old-copy grep and a JSON parse do not prove the new values, the component test checks only the
  English welcome key, and `OnboardingWizard.test.tsx:25` mocks its subtitle. Fixed: step 1 now has
  an exact-value check of both keys in all three locales, run again in step 4.
- **F2, confirmed, not blocking.** The install trap left out Node: the shell has 22.23,
  `package.json:27` requires 24 or newer, CI uses `.nvmrc` (26). Fixed: step 2's trap now says to
  run every `npm` command under Node 26, with the command.
- **Confirmed by the reviewer, no change needed.** Both components read the two keys and all three
  locales register both namespaces; the old sentence has exactly six matches; the two deletions
  cover every `project.path` in the two components; the slug line and the test fixture are as the
  plan says; the three frontend scripts and CI jobs exist.
- **Unverified by the reviewer.** Frontend test results, CI results and production behaviour: the
  implementation does not exist yet and the worktree has no `node_modules`.

## Deviations

None yet.

## Evidence

Local run on 2026-12-05 under Node 26 (`nix shell nixpkgs#nodejs_26`), at commit `ee1b0367`:

- Step 1 (`5ee7c1d9`): the old-copy `git grep` printed nothing; the exact-value check printed `OK`.
- Step 2 (`7a27a1fc`) and step 3 (`ee1b0367`): `npm -w apps/frontend-web run test --
  src/components/__tests__/WelcomeScreen.test.tsx src/pages/__tests__/ProjectsPage.test.tsx`
  exit 0, 2 files and 4 tests passed; `git grep "project\.path"` on the two components printed
  nothing. No `ResizeObserver` stub was needed.
- Step 4: `npm -w apps/frontend-web run typecheck` exit 0; `npm -w apps/frontend-web run test`
  exit 0, 46 files, 544 passed and 6 skipped; `npm -w apps/frontend-web run lint` exit 0, 2981
  warnings against the limit of 3004, 0 errors.

## Review triage

Codex diff review (read-only): NOT READY on one blocker, all step claims CONFIRMED.
- Docker P0 acceptance failed (`tests/docker/test_p0_supply_chain.py:83,137`): CVEs in the base, files this diff does not touch. dev fixed them in #1164 after this branch forked; resolved by merging origin/dev, not by a change here.
- Intent and spec appear in the diff outside the plan's `files:`: committed before plan approval, nonblocking.

