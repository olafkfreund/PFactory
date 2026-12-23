---
status: approved
issue: 1244
tiers:
  1: "light — removes one unused function and updates its two test calls"
  2: "light — changelog line"
reviewers:
  - agy (plan)  # confirm no caller of the removed function is left
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-23-1244-plan-process-grant.md
  - apps/backend/plan/agent_api.py
  - tests/test_agent_api.py
  - CHANGELOG.md
dependencies: []
---

# Plan: remove `agent_api.plan_process`, which runs a plan without the row's grant (#1244)

## Why

`plan.agent_api.plan_process` calls `SERVICE.process` without taking the job row's grant. It only
checks once that no run holds the row. A run can be admitted right after that check. The agent
call then writes first, and the admitted run fails with `StaleSessionError` and loses its result.

Reproduced on this branch: with the agent call parked, a second run was admitted and then lost its
write ("session '001-refund-api' was changed by another replica").

Nothing in the product calls the function. The MCP tool of the same name goes through the HTTP
route since #694. The only callers are two lines in `tests/test_agent_api.py`. `routes/plan_meta.py`
imports `plan_categories` from the same module, so the module stays.

## Proposed outcome

- **O1.** There is no agent API call that runs the pipeline without the row's grant.
- **O2.** The rest of the agent API works as before.

## Design

Decided by the manager under the owner's delegation of 2026-12-23: remove the function rather than
guard it.

Delete the function and its `__all__` entry. In the two tests, run `agent_api.SERVICE.process(sid)`
and read the same dict with `agent_api.plan_get(sid)`.

Rejected: take the grant in the function (`SERVICE._holding_row`). It keeps a second, unused way to
start a run, outside the admission cap. Also rejected: take the grant inside `PlanService.process`.
It changes every direct caller in the tests for a path the product does not use.

Left as is: `PlanService.process` can still be called directly without admission. Its callers are
tests and `scripts/demo_code_aware_planning.py`; the product uses `process_async`.

Risk: a caller outside this repository would break with `AttributeError`. None was searched for;
the module is internal to the backend.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no ungranted run from the agent API | step 1 guard test and grep | pre-merge |
| O2 the rest works as before | the four test files under Tests pass | pre-merge |

## Steps

1. Remove the function.
   - `tests/test_agent_api.py`: add first, and see it fail:
     `def test_no_ungranted_run()` asserting `not hasattr(agent_api, "plan_process")` and
     `"SERVICE.process" not in inspect.getsource(agent_api)`, so the same run under another name
     also fails (add `import inspect`; a text check, so an alias of `SERVICE` would pass it). Give
     it a one-line docstring naming #1244. At lines 37 and 77 replace
     `processed = agent_api.plan_process(sid)` with `agent_api.SERVICE.process(sid)` and
     `processed = agent_api.plan_get(sid)`. Lines 3-4 of the module docstring say the MCP tools
     wrap these functions; say instead that a run goes through `PlanService.process` here.
   - `apps/backend/plan/agent_api.py`: delete `plan_process` (lines 60-65, with its blank lines) and
     `"plan_process",` in `__all__` (line 215). Lines 4-7 of the module docstring say the MCP tools
     wrap these functions; they use HTTP since #694, so say that.
   - Trap: do not touch `plan_process` in `agents/tools_pkg/tools/plan_control.py`,
     `server/mcp_stdio/router.py`, `tests/test_skills.py` or `guides/agent-handoff.md`. Those name
     the MCP tool, which stays.
   - `plan/service.py` is not changed, so there is no overlap there with #1245 or #1246.
   - Check: the tests below pass, and `grep -rnE "agent_api" apps scripts tests` shows no use or import of its `plan_process`,
     dotted or by name (`from plan.agent_api import ...`).
   Deps: none. Traps: above. Skills: none.
2. `CHANGELOG.md`, first bullet under Unreleased / Bug Fixes (line 7): "Removed the unused
   `plan.agent_api.plan_process`, which ran a plan without holding its row (#1244)." Check: the line
   is there. #1245 and #1246 may add lines at the same place; keep all of them.
   Deps: 1. Traps: none. Skills: none.

## Tests

`python -m pytest tests/test_agent_api.py tests/test_plan_docs_run_signature.py
tests/test_plan_completion.py tests/test_skills.py`, with a temporary HOME. They use no fake job
store, so they are safe under the CI PostgreSQL run.

## Rollback

Revert the merge commit. No data or schema change.

## Deviations

## Evidence

- 1 red: `pytest tests/test_agent_api.py` with the old agent_api.py → 1 failed (test_no_ungranted_run), 4 passed
- 1: `pytest tests/test_agent_api.py tests/test_plan_docs_run_signature.py tests/test_plan_completion.py tests/test_skills.py` → 122 passed
- 2: CHANGELOG.md
- O1: `grep -rnE "agent_api" apps scripts tests` → no use or import of plan_process
- O2: `pytest`, the four files above → 122 passed

## Review triage

- agy-plan r1: 1 finding
- agy-plan r1 F1 the caller search misses a direct import of the function => fixed (ca0b6522)
- agy-diff r1: 0 findings
