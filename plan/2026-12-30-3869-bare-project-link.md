---
status: approved
issue: 3869
tiers:
  1: "standard - local routing logic: which project a link opens, with tests that fail first"
  2: "light - one changelog entry"
reviewers:
  - codex (plan)   # the change gives up one protection the browser memory gave
  - codex (diff)   # the implementer's blind spots
files:
  - plan/2026-12-30-3869-bare-project-link.md
  - apps/frontend-web/src/lib/project-route.ts
  - apps/frontend-web/src/lib/__tests__/project-route.test.ts
  - CHANGELOG.md
dependencies: []
---

# Plan: a project link opens the same project in every browser (Factory#3869, item 2)

## Why

`projectSlugs` keeps the owner of each slug in `localStorage`
(`pfactory-project-slug-owners`) and never changes it (`||=`). Remove a project
`Demo`, or one of two with that name, and `/p/demo` opens nothing in a browser
that saw the old list. A new browser opens the remaining project. The same
memory can also number a suffixed link (`-2`) differently per browser.

## Proposed outcome

- **O1.** A name held by exactly one listed project opens that project at
  `/p/<name>`, in every browser. A project id that equals the name still wins.
- **O2.** A `/p/<name>-<id8>` link made while two projects shared a name still
  opens its project in any browser after the other one is removed, unless the
  current list gives that text to something else (an id, a link, or two
  projects with that name, which are then offered as a choice).

## Design

Drop the browser memory. `projectSlugs` builds its table from the list the
server sends, every time, so every browser gets the same answer and there is
less code. PFactory's server sends no `slug`, so the slug is the one made from
the server's `name` (`base()`, which already prefers `p.slug` if the server
ever sends one).

`findProjectByRef` also reads `<base>-<first 8 of the id>` straight from the
list; without it the old suffixed link would stop working once the name is
free. It does so only when no two projects have the whole reference as their
name (they get the chooser, as today) and exactly one project matches.

Rejected: keeping the memory and overwriting only bare slugs (`||=` to `=`).
Numbered links would still differ per browser. Rejected: a new `slug` field on
the server. It would be the same text made from the same name, not stored and
not reserved.

Risk, accepted as in AIFactory (AIFactory#2439): a bookmark `/p/demo` made for
a removed project now opens the new project of that name in every browser.
Today only a new browser does that. A numbered link (`demo-<id8>-2`, which
needs a project named like another's suffixed link) is no longer remembered
when the list changes.

Left for epic Factory#3857 phase 3 (not here): PFactory reading stored, unique
slugs and renames from the shared registry. Until then a renamed project's old
link does not open.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 one holder opens at the bare name | tests `removed twin` and `old collision` | pre-merge |
| O2 the suffixed link opens in a new browser | test `opens a collision link in a new browser after the twin is removed` | pre-merge |

## Steps

1. Tests first, then the fix.
   - `apps/frontend-web/src/lib/__tests__/project-route.test.ts`: add this block
     before `describe('parseRoute'` (line 77). The first three tests fail today;
     the last guards the new fallback.

     ```ts
     // #3869: an old browser and a new one open the same project for the same address.
     describe('the current list wins over browser memory (#3869)', () => {
       const a = proj('aaaaaaaa-1', 'Demo', '2026-01-01');
       const b = proj('bbbbbbbb-2', 'Demo', '2026-02-01');
       it.each([['removed twin', [a]], ['old collision', [a, b]]])('%s', (_label, before) => {
         projectSlugs(before);
         expect(findProjectByRef([b], 'demo')?.id).toBe(b.id);
         expect(projectSlugs([b]).get(b.id)).toBe('demo');
       });
       it('opens a collision link in a new browser after the twin is removed', () => {
         expect(findProjectByRef([b], 'demo-bbbbbbbb')?.id).toBe(b.id);
       });
       it('does not guess when two projects are named like the link', () => {
         const named = [proj('c1', 'Demo bbbbbbbb', '2026-01-01'), proj('c2', 'Demo bbbbbbbb', '2026-01-01')];
         expect(findProjectByRef([b, ...named], 'demo-bbbbbbbb')).toBeUndefined();
       });
     });
     ```

   - Same file, line 66: this expected the old behaviour. Change
     `expect(findProjectByRef([b], 'demo')).toBeUndefined();` to
     `expect(findProjectByRef([b], 'demo')?.id).toBe(b.id);`.
   - `apps/frontend-web/src/lib/project-route.ts`: delete `const key` (line 21)
     and `owners()` (lines 25-32), and the `localStorage.setItem` line at the
     end of `projectSlugs` (line 54). Line 35 becomes:

     ```ts
     // Built from the current list only, so every browser agrees (#3869).
     const reserved: Record<string, string> = Object.create(null);
     ```

     Keep `Object.create(null)`: a slug such as `constructor` must not look
     taken. Line 40 stays.
   - Same file, `findProjectByRef` (lines 66-71) becomes:

     ```ts
     export function findProjectByRef(projects: Project[], ref: string): Project | undefined {
       const r = norm(ref);
       const slugs = projectSlugs(projects);
       const found = projects.find((p) => norm(p.id) === r) ??
         projects.find((p) => norm(slugs.get(p.id) || '') === r);
       if (found || collisionProjects(projects, ref).length) return found;
       // A link made while two projects shared a name.
       const suffixed = projects.filter((p) => norm(`${base(p)}-${p.id.slice(0, 8)}`) === r);
       return suffixed.length === 1 ? suffixed[0] : undefined;
     }
     ```

   → verify by `npx vitest run src/lib/__tests__/project-route.test.ts` and
   `npm run typecheck` in `apps/frontend-web`.
   Deps: none
   Traps: a worktree has no `node_modules`; link them from the main clone for
   the run and remove the links before committing. Do not touch
   `components/factory-ui/` (vendored from the hub).
   Skills: none
2. `CHANGELOG.md`, under `## Unreleased`, a `### Bug Fixes` entry: "A project
   link such as `/p/demo` opens the same project in every browser, also after a
   project with the same name was removed (Factory#3869)."
   Deps: 1
   Traps: none
   Skills: none

## Tests

`cd apps/frontend-web && npx vitest run src/lib/__tests__/project-route.test.ts`
passes. Before the fix, the first three new tests and the changed line 66 fail.

## Rollback

Revert the commit. Browsers still hold the old `localStorage` key, unread and
unchanged, so the old code picks it up again.

## Deviations

- The hoisted dependencies live in the main clone's root `node_modules`, not in `apps/frontend-web/node_modules` (caches only), so the root directory was linked for the run and the link removed afterwards. Vitest was run through that binary; the command is otherwise the plan's.
- After the diff review, new suffixed links hold eight characters of the id only when the id starts like a uuid, else the whole id. Ids made from a repo name (`gitlab-group-one-api`) share their first eight characters, so the link of a removed project opened another one. Existing eight-character links still open when exactly one listed project matches. For repo-named ids that match can still be a different project than the one the old link was made for, if that one was removed; such links are no longer made.

## Evidence

- 1: `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → 15 passed (15)
- 1: `npm run typecheck` → exit 0
- 1 red: `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → 4 failed, 11 passed: `removed twin`, `old collision`, the new-browser collision test and the changed suffixed-slug test
- 2: `git diff --stat` → `CHANGELOG.md` 4 lines added, entry under `## Unreleased` / `### Bug Fixes`
- O1: `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → `removed twin` and `old collision` pass
- O1 red: `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → both fail
- O2: `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → `opens a collision link in a new browser after the twin is removed` passes
- O2 red: `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → fails, `expected undefined to be 'bbbbbbbb-2'`
- 1 (after review): `../../node_modules/.bin/vitest run src/lib/__tests__/project-route.test.ts` → 16 passed (16); `npm run typecheck` → exit 0; `eslint` on both files → 0 errors
- 1 red (after review): same vitest command before the id change → 1 failed: `never passes a suffixed link on to a project whose id starts the same`

## Review triage

- codex-plan r1: 8 findings
- codex-plan r1 F1 [major] the `<base>-<id8>` fallback bypassed the name chooser and took the first match => fixed (draft: skipped on a name collision, one match only, test added)
- codex-plan r1 F5 [minor] numbered links could still differ per browser => fixed (draft: browser memory dropped)
- codex-plan r1 F6 [minor] O1 too broad: an exact project id wins over a name => fixed (draft: O1 and O2 qualified)
- codex-plan r1 F8 [minor] test claims hold; AIFactory needs no change => no change; vitest, typecheck and a browser were not run in review
- F2, F3, F4 and F7 concern TFactory and are recorded in its plan
- codex-diff r1: 1 finding
- codex-diff r1 F1 [major] ids made from repo names can share eight characters, so the suffixed link of a removed project opened another project => fixed (this change)
