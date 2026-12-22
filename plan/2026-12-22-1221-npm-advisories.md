---
status: approved
issue: 1221
tiers:
  1: "light - one-line version cap, covered by the existing OIDC tests"
  2: "standard - lockfile change to a new major of a transitive package, covered by build, tests and the Trivy lockfile gate"
  3: "standard - one more package in the existing, version-asserted npm override loop, covered by the Trivy image gate"
reviewers:
  - codex (plan) # Independent check before approval.
  - codex (diff) # The manager writes the code, so another provider reviews it.
files:
  - plan/2026-12-22-1221-npm-advisories.md
  - apps/web-server/requirements.txt
  - package.json
  - package-lock.json
  - Dockerfile
  - apps/frontend-web/src/components/ui/MarkdownBody.test.tsx # new
dependencies:
  - apps/web-server/requirements.txt # authlib upper bound
  - package.json # parse5 override
  - package-lock.json # parse5 8.1.1, entities 9
  - Dockerfile # http-cache-semantics 4.3.0 inside npm
---

# Plan: Clear the authlib, parse5 and http-cache-semantics failures on PFactory dev

## Why

`dev` fails two required checks, so no PR can merge:

- `backend (ruff + pytest)`: authlib 1.10.0 (released 2026-12-21) makes the 9 tests in `test_oidc_id_token_hardening.py` fail with `MismatchingStateError`. The requirement has no upper bound.
- `docker (P0 acceptance)`: Trivy reports two HIGH findings, CVE-2026-133245 (parse5 7.3.0 in the frontend lockfile, fixed in 8.1.1) and CVE-2026-93750 (http-cache-semantics 4.2.0, bundled inside the image's npm, fixed in 4.3.0).

Either fix alone still leaves the other check red, so they ship in one PR.

## Proposed outcome

- **O1.** The OIDC ID-token tests pass in CI with authlib 1.9.x.
- **O2.** The Trivy lockfile and image checks report no fixable HIGH or CRITICAL finding.
- **O3.** The frontend builds and its tests pass, and the image's npm still works.

## Design

- Cap authlib at `<1.10`. Every published advisory is fixed by 1.9.1. Moving to 1.10 needs test changes and a check of real logins, so it is separate work.
- Force parse5 to exactly `8.1.1` with a root `overrides` entry. `hast-util-raw` asks for `^7.0.0`, so this crosses a major version. A trial in a throwaway copy built the frontend and passed all 550 frontend tests.
- Add `http-cache-semantics@4.3.0` to the Dockerfile loop that already replaces npm's bundled brace-expansion and undici.

Rejected: a Trivy ignore entry, because fixed versions exist and the vulnerable code would stay in the image. A newer base npm, because it would replace the reviewed tar compatibility patch.

The pinned Node 26 image holds one copy of http-cache-semantics (4.2.0), at `npm/node_modules/http-cache-semantics`, and npm's `make-fetch-happen` resolves that copy. Checked in the image on 2026-12-22; `npm install` still works after the swap.

Risks: `hast-util-raw` runs on parse5 8 just before sanitizing, and `MarkdownBody` had no test, so step 2 adds one.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 The OIDC ID-token tests pass in CI with authlib 1.9.x | `backend (ruff + pytest)` on the PR head | pre-merge |
| O2 The Trivy lockfile and image checks report no fixable HIGH or CRITICAL finding | `docker (P0 acceptance)` on the PR head | pre-merge |
| O3 The frontend builds and its tests pass, and the image's npm still works | frontend build and tests, and the npm checks in `tests/docker` | pre-merge |

## Steps

1. `apps/web-server/requirements.txt`: `authlib>=1.9.1,<1.10` → verify by `pytest apps/web-server/tests/test_oidc_id_token_hardening.py`
   Deps: none
   Traps: already committed on this branch as an exempt one-line change.
   Skills: none
2. `package.json` `overrides`: add `"parse5": "8.1.1"`, then regenerate `package-lock.json` with npm 11.19.1. Add `MarkdownBody.test.tsx`: `<details><summary>` survives, and `<script>`, `onerror` and `javascript:` links are stripped. Run the test on the old lockfile first, so any difference comes from parse5 → verify by `npm ci`, the frontend build, typecheck and tests, and only parse5 8.1.1 in the lockfile
   Deps: none
   Traps: use npm 11.19.1 from the pinned Node 26 image. npm 10 strips the `libc` fields from the lockfile. The lockfile diff may touch only parse5 and entities.
   Skills: none
3. `Dockerfile` lines 123, 130: add `http-cache-semantics@4.3.0` to the package loop and to its version assertion, and name the CVE in the comment above → verify by building the runtime image and running `pytest tests/docker/ -m docker -v`
   Deps: none
   Traps: keep the version assertion, because the loop does not fail by itself. Do not touch the tar compatibility step.
   Skills: none

## Post-merge

None.

## Tests

- `pytest apps/web-server/tests/test_oidc_id_token_hardening.py`: 9 passed
- `npm ci`, then in `apps/frontend-web`: `npm run build`, `npm run typecheck`, `npm test -- --run`: all pass
- `CI=true pytest tests/docker/ -m docker -v`: all pass, and `test_trivy_no_high_critical` and `test_frontend_lockfile_no_high_critical` ran. Without `CI=true` both are skipped. Baseline: both fail in the dev CI run of 2026-12-22 11:57

## Rollback

Revert the PR. No data or configuration changes.

## Deviations

- Step 2: npm 11.19.1 also moved the `dev` key ahead of `libc` in 13 optional Rollup entries of the lockfile. No value changed. Left as generated, because the next npm install would write it again.

## Evidence

- 1: `pytest tests/test_oidc_id_token_hardening.py` with authlib 1.9.12 → 9 passed
- 1 red: `pytest web-server suite` in the dev CI run of 2026-12-22 with authlib 1.10.0 → 9 failed
- 2: `npm ci, typecheck, build, vitest, eslint` in the pinned Node 26 image → all exit 0, 552 passed; the lockfile changed only parse5 and entities
- 2: `vitest run MarkdownBody.test.tsx` on the old lockfile (parse5 7.3.0 in hast-util-raw) → 2 passed, so the rendering is the same before and after
- 2 red: `test_frontend_lockfile_no_high_critical` in the same dev CI run → CVE-2026-133245
- 3 red: `test_trivy_no_high_critical` in the same dev CI run → CVE-2026-93750

## Review triage

- codex-plan r1: 5 findings
- codex-plan r1 F1 [blocker] The replaced http-cache-semantics path may not be the copy npm uses => rejected: the pinned image has one copy, at that path, and make-fetch-happen resolves it; Trivy scans the finished image, global CLIs included
- codex-plan r1 F2 [blocker] No rendering check for hast-util-raw on parse5 8 => fixed (plan step 2)
- codex-plan r1 F3 [blocker] A security change needs the heavy tier => rejected: the owner approved a single plan as a one-time exception (2026-12-22)
- codex-plan r1 F4 Trivy uses --ignore-unfixed and is skipped unless CI=true => fixed (O2 and Tests)
- codex-plan r1 F5 npm version and parse5 version not exact => fixed (plan step 2)
- codex-diff r1: 2 findings
- codex-diff r1 F1 The baseline MarkdownBody run was not recorded => fixed (Evidence, step 2)
- codex-diff r1 F2 Rollup keys reordered in the lockfile => rejected: generator output with no value change, recorded under Deviations
