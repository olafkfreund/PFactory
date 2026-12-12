---
status: approved
issue: 1198
author: olafkfreund
---

# Intent: the decompose prompt can carry the repository's org context pack

## Problem

PFactory's planning stage does not see how the target repository wants work done. The decompose prompt (`apps/backend/plan/decompose/planner.py`) carries the plan, the constitution and the outcome history. It does not carry `CONTRIBUTING`, `CODEOWNERS`, `AGENTS.md`, `CLAUDE.md`, the PR and issue templates or the ADRs.

The hub now ships `factory_common.org_context.build_org_context` (Factory#3866, merged in Factory#4002). It renders these files as one bounded, redacted prompt section. PFactory's vendored `factory_common` (`apps/web-server/factory_common`, pin `b3844b8`) predates it. This is the PFactory adoption slice of Factory#3866; AIFactory#2331 is the sibling.

## Proposed outcome

- **O1.** With `PFACTORY_ORG_CONTEXT` unset, the decompose prompt is byte-identical to today's and no extra checkout is made.
- **O2.** With the flag on and `CONTRIBUTING.md` plus `CODEOWNERS` in the target repository, the decompose prompt holds the pack with both files.
- **O3.** With the flag on, a repository with none of the pack's files, an unreachable repository, or a process that cannot import the builder leaves the prompt unchanged and the plan run unbroken.
- **O4.** The vendored `factory_common` holds `org_context.py` byte-identical to the hub, at a pin on hub `main`.
- **O5.** With the flag on, a `CLAUDE.md` larger than 16,000 bytes is cut at 16,000 bytes and the prompt says so.

## Affected users and systems

PFactory plan pipeline (the Decompose stage, LLM path only) and the vendored `apps/web-server/factory_common`. Backend and web-server code only. No API, schema, chart or deploy change; the flag is off by default.

## Constraints

- Opt-in: on only when `PFACTORY_ORG_CONTEXT` is `true`.
- The target repository is read statically from the existing read-only reconnaissance checkout. Nothing in it is executed.
- The pack is reference material for the planner. Approvals, CI choice and secret bindings stay enforced in code.
- The vendored file is a byte copy; the `factory_common drift` gate must stay green.
- Reading the pack must never break a plan run.

## Open questions

None.
