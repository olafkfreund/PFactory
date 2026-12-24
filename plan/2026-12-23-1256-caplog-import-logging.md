---
status: approved
issue: 1256
tiers:
  1: "light — one test file, a few lines, checked by existing tests that fail today"
reviewers:
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-23-1256-caplog-import-logging.md
  - tests/test_project_org_stamp.py
dependencies: []
---

# Plan: a caplog test in `test_project_org_stamp.py` must not be the first import of `server.main` (#1256)

## Why

The three tests in `tests/test_project_org_stamp.py` that use `caplog` can see empty log text.

The cause is the first import of `server.main`. Line 730 of
`apps/web-server/server/main.py` is `app = create_app()`. `create_app()` calls `setup_logging()`,
which runs `root_logger.handlers.clear()`. That removes the handler `caplog` uses.

The file imports `server.main` inside each test. So the first such test in a process loses its
log text. In a plain run of the file, a test without `caplog` comes first, so the file passes.
With more files and xdist, a `caplog` test can be the first one a worker runs.

This needs a selection where no collected file imports `server.main` at module level. Such an
import runs at collection, before any `caplog` handler exists. With
`tests/test_plan_source_filter.py` in the selection, the old code passes.

The shortest failing order is one test, on `origin/dev` at 6fcd6f90:

```
pytest tests/test_project_org_stamp.py::test_backfill_skips_missing_registry_and_unavailable_db
→ 1 failed: assert 'project.org_backfill_db_unavailable error=RuntimeError' in ''
```

`test_backfill_repairs_legacy_default_and_logs` and
`test_backfill_zero_orgs_and_invalid_registry_continue` fail alone in the same way.

A full run of `tests/` and `apps/web-server/tests/` (`-n 4`, not slow) with a probe found no test
that leaves a `server.*` logger disabled, non-propagating or re-levelled, apart from the private
`server.tests.logsafe` logger, and none that changes `logging.disable`. The probe did not check
root handlers, so it does not rule out every kind of logging leak.

## Proposed outcome

- **O1.** Each `caplog` test in the file passes when it runs alone.
- **O2.** The file still passes as a whole and next to other files that import `server.main`.

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23: fix the test file, not the
product.

Import `main` once at the top of the file, so `setup_logging()` runs at collection, before
`caplog` attaches a handler for a test. Delete the four imports inside the tests.
`tests/test_plan_source_filter.py` already imports it at the top.

Rejected:

- A shared fixture or an import in `tests/conftest.py`. No other file with `caplog` imports
  `server.main` inside a test, and the import would add global logging setup to every run.
- Changing `main.py` so that importing it does not configure logging. In production the import by
  uvicorn is where logging is meant to be set up, so this is not a product defect. The comment at
  `main.py` lines 81-86 says the import is pure, which is no longer true. That is left as is.

Known limits:

- A future test file that uses `caplog` and is first to import `server.main` inside a test has
  the same problem. A product path can do that import too: `_call_internal` in
  `server/mcp_remote/tools.py` imports `server.main` lazily. The false comment in `main.py` can be
  corrected in a separate docs-only change.
- A run of the whole file does not detect a revert: with the imports back inside the tests, the
  file still passes (14 passed). Only the single-test runs under Tests fail. The comment on the
  top import is the guard.

No guide, API description or changelog changes: no behaviour changes, and the repo adds no
changelog line for test-only fixes.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 each caplog test passes alone | the three single-test runs under Tests | pre-merge |
| O2 the file passes whole and next to other files | the file run under Tests | pre-merge |

## Steps

1. `tests/test_project_org_stamp.py`
   - First run the three single-test commands under Tests and see them fail.
   - Above `from server.database.models import ...` (line 23) add:
     `from server import main  # noqa: E402`, with the comment
     "Import here, not in a test: the first import runs setup_logging(), which removes the root
     handlers, caplog's among them (#1256)."
   - Delete the four `from server import main` lines inside the `test_backfill_*` tests, and the
     blank line each leaves behind.
   - Check: the commands under Tests pass and `ruff format --check` passes on the file.
   Deps: none. Traps: keep the `from server.services import project_paths` import inside
   `test_backfill_zero_orgs_and_invalid_registry_continue`. Skills: none.

## Tests

With a temporary HOME. No new test: the three existing tests run alone are the failing check.
The last command checks O2 only; it also passes on the old code.

```
pytest tests/test_project_org_stamp.py::test_backfill_skips_missing_registry_and_unavailable_db
pytest tests/test_project_org_stamp.py::test_backfill_repairs_legacy_default_and_logs
pytest tests/test_project_org_stamp.py::test_backfill_zero_orgs_and_invalid_registry_continue
pytest tests/test_project_org_stamp.py tests/test_plan_source_filter.py -n 4
```

## Rollback

Revert the merge commit. Test-only change.

## Deviations

## Evidence

- 1 red: `pytest tests/test_project_org_stamp.py::<name>`, the three log tests each alone, on the old code → 3 of 3 failed
- 1: `pytest tests/test_project_org_stamp.py::test_backfill_*`, the three log tests each alone → 3 of 3 passed
- 1: `ruff format --check tests/test_project_org_stamp.py` → clean
- O1: the three single-test runs, `pytest tests/test_project_org_stamp.py::<name>` → 3 of 3 passed
- O2: `pytest tests/test_project_org_stamp.py tests/test_plan_source_filter.py -n 4` → 17 passed

## Review triage
- agy-diff r1: 0 findings
