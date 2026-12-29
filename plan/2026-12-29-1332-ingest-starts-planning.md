---
status: approved
issue: 1332
tiers:
  1: "standard - a new optional field on an existing route, with a regression check"
reviewers:
  - codex (diff)   # another provider than the implementer
files:
  - plan/2026-12-29-1332-ingest-starts-planning.md
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_plan_ingest_cfactory_channel.py
  - techdocs/api.md
dependencies: []
---

# Plan: ingest-text can start planning itself (#1332)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

A card run from CFactory leaves its session at `ingested` until somebody calls
`/process`. The card then looks as if it works, and nothing happens.

## Proposed outcome

- **O1.** `ingest-text` with `process: true` answers at once and plans the session in the background.
- **O2.** Without the field nothing changes, and no route approves a plan.

## Design

`IngestTextBody` gets `process: bool = False`. The route hands
`SERVICE.process_async` to the existing `spawn` helper, as `from-issue` does for
its stage setup. The admission cap and the row guard are in `process_async`, so a
second start of the same session is refused there. Rejected: a second call from
CFactory, because `/process` answers only after minutes, and a lost answer would
look like a failed plan.

Risk: a restart of the server ends the run, as it does for `/process` today.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 planning starts by itself | `tests/test_plan_ingest_cfactory_channel.py` | pre-merge |
| O2 nothing else changes | `tests/test_plan_ingest_cfactory_channel.py` | pre-merge |

## Steps

1. `apps/web-server/server/routes/plan_pipeline.py` `IngestTextBody`, `ingest_text`:
   the field and the background start → verify by `pytest tests/test_plan_ingest_cfactory_channel.py`
   Deps: none
   Traps: read `SERVICE` from the module, tests replace it.
   Skills: none

## Tests

`pytest tests/test_plan_ingest_cfactory_channel.py tests/test_tenant_scoping.py tests/test_plan_session_org_scope.py`

## Rollback

Revert the commit. CFactory must stop sending the field first: unknown fields are refused.

## Deviations

- `apps/web-server/server/mcp_stdio/router.py` and `tests/test_mcp_stdio_proxy.py` change too:
  the MCP intake writes a second audit entry for the run it starts (review r1 F3).

## Evidence

- 1: `pytest tests/test_plan_ingest_cfactory_channel.py tests/test_tenant_scoping.py tests/test_plan_session_org_scope.py` → 76 passed
- 1 red: `pytest tests/test_plan_ingest_cfactory_channel.py` → 1 failed: `process` extra inputs are not permitted
- O1: `test_process_starts_the_planning_and_approves_nothing` → passed
- O2: `test_without_process_the_session_waits` → passed

## Review triage

- codex-diff r1: 3 findings
- codex-diff r1 F1 [blocker] a refused start was only logged => fixed (tests/test_plan_ingest_cfactory_channel.py)
- codex-diff r1 F2 without a job store a second start runs the plan twice => rejected: `/process` called twice does the same today, and only a development setup has no job store
- codex-diff r1 F3 the MCP audit trail did not name the run => fixed (tests/test_mcp_stdio_proxy.py)
