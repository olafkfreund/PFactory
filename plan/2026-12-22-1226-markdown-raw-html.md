---
status: approved
issue: 1226
tiers:
  1: "standard — bump of a transitive package on the raw HTML path, with a regression test and the sanitiser tests"
reviewers:
  - codex (diff) # The manager writes the code, so another provider reviews it.
files:
  - package.json
  - package-lock.json
  - apps/frontend-web/src/components/ui/MarkdownBody.test.tsx
  - plan/2026-12-22-1226-markdown-raw-html.md
dependencies:
  - package.json
  - package-lock.json
---

# Plan: MarkdownBody must not crash on raw HTML

## Why

`parse5` 8.1.1 (override) under `hast-util-raw` 9.1.0 makes `rehype-raw` throw
`Cannot read properties of null (reading 'chars')` on raw HTML that spans blank
lines, so `MarkdownBody` fails to render such a body.

## Proposed outcome

- **O1.** The failing shapes render.
- **O2.** Scripts, event handlers and `javascript:` links are still stripped.

## Design

Add the npm override `hast-util-raw` `^9.2.2`, which depends on `parse5`
`^8.1.0`, and update only that package in the lockfile with npm 11.19.1.
Rejected: dropping the parse5 override (reopens CVE-2026-133245). Risk: a
changed tree from raw HTML; covered by the MarkdownBody tests.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the shapes render | `vitest run MarkdownBody.test.tsx` | pre-merge |
| O2 sanitising unchanged | the existing sanitiser test | pre-merge |

## Steps

1. package.json override, package-lock.json, MarkdownBody.test.tsx cases → verify by the frontend tests, typecheck, lint and build
   Deps: none
   Traps: the lockfile keeps its `libc` fields; only hast-util-raw changes
   Skills: none

## Tests

`npm ci`, then in apps/frontend-web `npm run test`, `typecheck`, `lint`, `build`.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1 red: `npx vitest run src/components/ui/MarkdownBody.test.tsx` on the dev lockfile → div and nested div fail, TypeError reading 'chars'
- 1: `npm run test` → Tests 559 passed | 6 skipped (565)
- 1: `npm ci` (npm 11.19.1, Node 24.22.3) → exit 0
- 1: `npm run typecheck` → exit 0
- 1: `npm run lint` → ✖ 2868 problems (0 errors, 2868 warnings)
- 1: `npm run build` → exit 0
- O1: `npx vitest run src/components/ui/MarkdownBody.test.tsx` → 9 passed
- O2: `npx vitest run src/components/ui/MarkdownBody.test.tsx` → sanitiser test passes

## Review triage

- codex-diff r1: 0 findings
