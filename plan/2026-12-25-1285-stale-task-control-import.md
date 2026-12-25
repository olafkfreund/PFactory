---
status: approved
issue: 1285
tiers:
  1: "light — two test files, a few lines each, with an existing check"
reviewers:
  - agy (plan)    # independent read of the design
  - agy (diff)    # a provider other than the one that implements
files:
  - plan/2026-12-25-1285-stale-task-control-import.md
  - tests/test_pfactory_mcp_tools.py
  - tests/test_mcp_project_create.py
dependencies: []
---

# Plan: the MCP tool tests do not depend on which files ran before them (#1285)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

`tests/test_pfactory_mcp_tools.py` fails in some mixed runs: 34 tests, mostly with
`KeyError: 'project_create'`. It passes alone. The product code is not at fault.

The cause is a stale entry in `sys.modules`:

1. `tests/conftest.py` puts a mock `claude_agent_sdk` in `sys.modules`.
2. A test file imports `agents.tools_pkg` while the mock is there (for example
   `test_visual_inspection_p5.py` or `test_projects_json_lock.py`). So
   `task_control` is cached with a mocked `tool` decorator.
3. A later file removes the SDK mock but not `task_control` (for example
   `test_mcp_plan_tools_use_http.py`, which only removes `plan_control`).
4. `test_pfactory_mcp_tools.py` removes `task_control` only `if` the SDK is still a
   mock. It is not, so the stale module stays. Every tool name is then a `MagicMock`.

`tests/test_mcp_project_create.py` has the same guard and fails the same way
(5 tests).

The same file has a second gap. When it runs before a file that installs its own
SDK mock (`if "claude_agent_sdk" not in sys.modules`, for example
`test_openai_compatible_providers.py`), the guard has dropped the mock but loaded
nothing in its place. The new mock goes in, and the lazy import of `task_control`
binds to it (5 tests).

The first fault shows when an importer is passed before the victims on the command
line. The known importers sort after the victims by file name, so list them by hand.

The manager's `-n 4` log on dev has 35 failures: 34 are the ones above. The other,
`test_deploy_trigger_covers_baked_files.py` (`git ls-files` exit 128), is out of
scope.

## Proposed outcome

- **O1.** Both files pass after any importer under the mock and any file that
  removes the mock.
- **O2.** `test_mcp_project_create.py` passes before a file that installs its own
  SDK mock.

## Design

In the two files, `sys.modules.pop("agents.tools_pkg.tools.task_control", None)`
moves out of the `if`, so each file always imports the module itself, after the
SDK mock is gone. A two-line comment says why.

`test_mcp_project_create.py` also gets `import claude_agent_sdk` after the pop, so
the real SDK is loaded and a later file cannot install its mock. It is a plain
import, not `importorskip`: the manager asked for no skip. Without the SDK the
file is a collection error, which stops the run. CI installs the SDK from
`apps/backend/requirements.txt`.

The manager asked for a fix in the file that changes shared state. This plan
departs from that on purpose and fixes the two files that fail, for the first
reason below.

Rejected:

- Change the file that removes the mock. Several files remove it, and each would
  need to know every module that was imported under it. A new one would break the
  victims again.
- Change `conftest.py` to mock the SDK only when it cannot be imported. It changes
  which SDK the whole suite runs against.
- A retry or a skip of the failing tests. It hides the fault.
- Import `task_control` at the top of `test_mcp_project_create.py`.
  `test_pfactory_mcp_tools.py` pops the module later, so the fixture could patch
  another module object than the tool uses.
- `test_mcp_task_control.py` has the same guard, but the file is skipped as a whole
  (quarantined, #3), so the guard never runs.
- `test_mcp_plan_tools_use_http.py` has the same guard for `plan_control`. No other
  file imports `plan_control` under the mock, and no order made it fail.

Risk: a file collected earlier keeps the old module object. Its functions still
work. `test_projects_json_lock.py` followed by the changed file passes.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the two files pass in the bad order | the first two commands under Tests | pre-merge |
| O2 a later mock does not reach `project_create` | the third command under Tests | pre-merge |

## Steps

1. `tests/test_pfactory_mcp_tools.py` (module top, about line 33) and
   `tests/test_mcp_project_create.py` (about line 31): move the `task_control` pop
   out of the `if` and add the comment. In the second file, add the
   `import claude_agent_sdk  # noqa: F401` line after it. → verify by the commands under Tests
   Deps: none
   Traps: product code does not change. No retry, no skip.
   Skills: none

## Post-merge

1. Nothing.

## Tests

Each must pass. On dev the first fails with 34 tests, the second and third with 5
each. Run them as separate commands: in one run, the pop in one file hides a
revert in the other.

```
pytest tests/test_visual_inspection_p5.py tests/test_mcp_plan_tools_use_http.py tests/test_pfactory_mcp_tools.py
pytest tests/test_visual_inspection_p5.py tests/test_mcp_plan_tools_use_http.py tests/test_mcp_project_create.py
pytest tests/test_mcp_project_create.py tests/test_openai_compatible_providers.py
```

No new test file. A test for import order would have to start a second pytest run,
and the commands above already show the fault. CI does not run these orders, so
it would not catch a revert.

No changelog entry: only tests change.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

Trial on a throwaway copy, not the branch:

| Command | Without the patch | With it |
|---|---|---|
| 1 | 34 failed, 22 passed | 56 passed |
| 2 | 5 failed, 21 passed | 26 passed |
| 3 | 5 failed, 15 passed | 20 passed |

The failing dev run, with `-n 4` over the 218 files in `tests/` whose text matches
`secret|review|lens|rules|gate`. The dev log does not record its file order. In
sorted order the group passes even without the patch (the one failure is the
unrelated test), so that order proves nothing. With
`tests/test_visual_inspection_p5.py` moved to the front of the same list:

| Patch | Result |
|---|---|
| without | 35 failed, 3872 passed: 34 in `test_pfactory_mcp_tools.py`, as in the dev log, and `test_deploy_trigger_covers_baked_files.py` (that copy had no `.git`) |
| with | 3907 passed, 0 failed |

`ruff check` on the two files: 57 findings before and after. `ruff format` wants to
reformat one of them both before and after.

## Review triage

Draft review by three reviewers, checked against the code:

- Fixed: `project_create` still failed before a later mock installer.
- Recorded: the fix is at the victims; the order needed; no CI guard; the 35th
  failure.
- Fixed after the trial check: `importorskip` would have hidden a missing SDK; the
  `-n 4` evidence now uses an order that fails without the patch.
- Not taken: dropping `agy (plan)`. The manager keeps both reviews.

- agy-plan r1: 2 findings
- agy-plan r1 F1 the import after code needs an E402 exception => fixed (tests/test_mcp_project_create.py)
- agy-plan r1 F2 the fix is in the failing files, not in the one that changes shared state => rejected: the plan gives the reason; several files drop the mock, and changing the shared test setup would change the SDK for the whole suite
