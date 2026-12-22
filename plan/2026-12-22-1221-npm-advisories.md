---
status: draft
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
- **O2.** The Trivy lockfile and image checks report no HIGH or CRITICAL finding.
- **O3.** The frontend builds and its tests pass, and the image's npm still works.

## Design

- Cap authlib at `<1.10`. Every published advisory is fixed by 1.9.1. Moving to 1.10 needs test changes and a check of real logins, so it is separate work.
- Force parse5 to `^8.1.1` with a root `overrides` entry. `hast-util-raw` asks for `^7.0.0`, so this crosses a major version. A trial in a throwaway copy built the frontend and passed all 550 frontend tests.
- Add `http-cache-semantics@4.3.0` to the Dockerfile loop that already replaces npm's bundled brace-expansion and undici.

Rejected: a Trivy ignore entry, because fixed versions exist and the vulnerable code would stay in the image. A newer base npm, because it would replace the reviewed tar compatibility patch.

Risks: `hast-util-raw` could behave differently on parse5 8 for unusual raw HTML that the tests do not cover. The frontend renders Markdown with it.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 The OIDC ID-token tests pass in CI with authlib 1.9.x | `backend (ruff + pytest)` on the PR head | pre-merge |
| O2 The Trivy lockfile and image checks report no HIGH or CRITICAL finding | `docker (P0 acceptance)` on the PR head | pre-merge |
| O3 The frontend builds and its tests pass, and the image's npm still works | frontend build and tests, and the npm checks in `tests/docker` | pre-merge |

## Steps

1. `apps/web-server/requirements.txt`: `authlib>=1.9.1,<1.10` → verify by `pytest apps/web-server/tests/test_oidc_id_token_hardening.py`
   Deps: none
   Traps: already committed on this branch as an exempt one-line change.
   Skills: none
2. `package.json` `overrides`: add `"parse5": "^8.1.1"`, then regenerate `package-lock.json` → verify by `npm ci`, the frontend build, typecheck and tests, and only parse5 8.1.1 in the lockfile
   Deps: none
   Traps: use the npm major that `package.json` `engines` and `.nvmrc` ask for. npm 10 strips the `libc` fields from the lockfile. The lockfile diff may touch only parse5 and entities.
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
- `pytest tests/docker/ -m docker -v`: all pass, including both Trivy checks

## Rollback

Revert the PR. No data or configuration changes.

## Deviations

None yet.

## Evidence

## Review triage
