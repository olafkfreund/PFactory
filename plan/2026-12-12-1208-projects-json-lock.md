---
status: draft
issue: 1208
spec: spec/2026-12-12-1208-projects-json-lock.md
tiers:
  1: "heavy — concurrency: a file lock now spans load and write in eight web-server writers; nesting or awaiting inside it deadlocks"
  2: "heavy — concurrency: the backend writer gains the same lock and an atomic replace"
  3: "light — one CHANGELOG bullet, checked by grep"
reviewers:
  - claude (plan) # steps 1 and 2 are heavy, so the plan gets one review (the manager's)
  - claude (diff) # a fresh Opus agent reviews the diff against this plan, not the manager's own session
files:
  - apps/web-server/server/services/project_paths.py
  - apps/web-server/server/routes/projects.py
  - apps/web-server/server/routes/context.py
  - apps/web-server/server/services/auto_fix_service.py
  - apps/backend/agents/tools_pkg/tools/task_control.py
  - tests/test_projects_json_lock.py
  - CHANGELOG.md
  - plan/2026-12-12-1208-projects-json-lock.md
dependencies: []
---

# Plan: writers of projects.json no longer drop each other's updates

PFactory, branch `fix/1208-projects-json-lock` off `dev`. The PR says `Closes #1208`. No step is handed off: all three stay with the team lead.

## Decisions carried from the spec

- **D1 One helper** in `apps/web-server/server/services/project_paths.py`:
  ```python
  @contextmanager
  def updating_projects() -> Iterator[dict[str, dict[str, Any]]]:
      """Load the registry under its lock; write it back when the block ends."""
      path = get_projects_file()
      with locked_projects_file(path):
          projects = load_projects()
          yield projects
          write_project_registry(path, projects)
  ```
  - The write happens only when the block ends normally; a block that raises writes nothing.
  - An unchanged block rewrites the same content.
  - It never calls `save_projects` (the `flock` is not re-entrant).
  - `save_projects` stays; its docstring points to `updating_projects` for any change based on a load.
- **D2 The lossy web-server writers** put their load, change and save inside one `with updating_projects() as projects:` block:
  - `routes/projects.py` `ensure_tracked_project`: the lookup for an existing project and the insert.
  - `routes/projects.py` `create_project`: `_check_project_overlap` and the insert; directory checks and the clone stay before the block.
  - `routes/projects.py` `update_project`: the 404 check, the path checks and the field updates.
  - `routes/projects.py` `remove_project`: the 404 check and the delete.
  - `routes/projects.py` `initialize_project`: only the timestamp and `autoBuildPath` update; `mkdir` stays outside.
  - `routes/context.py` settings mirror: only the mirror block at the end; the early `load_projects()` (line 539) goes; the `.env` write stays outside.
  - `services/auto_fix_service.py` `save_config` and `_set_queue`: the whole body after the import.
  - Rules for every block: no `await` inside; no call that takes the lock again (`save_projects`, `save_disabled_sources`, `_update_checkout_settings`, another `updating_projects`); no file work other than the registry. `_check_project_overlap` only reads and is allowed.
- **D3 The backend writer** (`apps/backend/agents/tools_pkg/tools/task_control.py`, `_add_project`): an exclusive `flock` on `pf.with_suffix(".json.lock")` (the web-server's lock file) around the re-read and the write; the write goes to a temporary file in the same directory, flushed and synced, then `os.replace`; the temporary file is removed on failure. The lines are repeated from `project_paths.py`, with a comment naming the twin. The list shape is re-read under the lock too.
- **D4 Database backend:** PFactory has none for the registry (no `PROJECTS_BACKEND` setting, no project store), so nothing bypasses the file.
- **Not in this task:** making auto-fix queue edits atomic (callers build the queue from `get_queue()` before `_set_queue`); locking readers; more than one node; moving the registry to a database.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A change by one web-server writer survives a concurrent change by another | tests/test_projects_json_lock.py: a locked competing write started between load and save survives update_project, the context settings mirror, save_config and _set_queue (red on dev: it is overwritten); a raising block writes nothing; the lock is free after a block | pre-merge |
| O2 The same holds between the backend's _add_project and a web-server writer | same file: the competing write survives _add_project (red on dev), and _add_project waits while updating_projects holds the lock | pre-merge |
| O3 _add_project replaces the file atomically | same file: with os.replace failing the old file is intact and no temporary file is left (red on dev: write_text is used) | pre-merge |
| O4 What each writer stores and answers is unchanged when nothing overlaps | existing suites for projects, context, auto-fix, plan sources and the MCP project tools stay green | pre-merge |

## Steps

Shared setup for every command below:

```bash
cd /tmp/claude-1000/s/923992629301/scratchpad/wt/pf1208 || exit 1
V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin
```

1. **The helper and the web-server writers (D1, D2).** Write `tests/test_projects_json_lock.py` first, typed (`-> None`, `tmp_path: Path`, `monkeypatch: pytest.MonkeyPatch`):
   - Fixture `registry`: a `projects.json` in `tmp_path` with one project `p1` (`path` = a real directory, `settings: {}`); `project_paths.get_projects_file` replaced to return it, in every module that imported the name.
   - Fixture `rival`: replaces `Path.read_text` so that the first read of the registry file starts a thread that does a correctly locked write (`locked_projects_file` → `load_projects` → set `settings.disabledPlanSources` on `p1` → `write_project_registry`) and waits up to 0.5 s for it. It returns a function that joins the thread (5 s) and returns the registry content.
   - One case per site class, each asserting that afterwards the file holds BOTH the site's own change and `disabledPlanSources`:
     - `update_project("p1", ProjectCreate(name="renamed"))` (run with `asyncio.run`);
     - the context settings mirror: the env-config update route in `routes/context.py` with a `gitRepo` value;
     - `auto_fix_service.save_config("p1", {"enabled": True})`;
     - `auto_fix_service._set_queue("p1", [{"id": "q1"}])`.
   - `updating_projects`: a block that raises leaves the file byte-identical; after a block, a second thread takes `locked_projects_file` within 1 s.

   Run the file and keep the failing output. Then add `updating_projects` (D1) and move the eight sites (D2). Run again.
   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_projects_json_lock.py tests/test_plan_sources.py tests/test_auto_fix_pull_on_poll.py tests/test_project_org_stamp.py tests/test_project_workspace_cloning.py tests/test_project_clone_pod_token.py
   grep -rn "save_projects(" apps/web-server/server --include=*.py | grep -v "def save_projects"
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   $V/ruff format --check apps/web-server/server/services/project_paths.py apps/web-server/server/routes/projects.py apps/web-server/server/routes/context.py apps/web-server/server/services/auto_fix_service.py tests/test_projects_json_lock.py
   ```
   Tests pass; the grep prints nothing (no caller of `save_projects` is left in the server); the ratchet says PASSED (run it after the step's commit); format is clean. Also run every test file that `grep -rln "context\b.*env\|update_project\|remove_project\|initialize_project\|ensure_tracked_project" tests apps/web-server/tests` lists and record which.
   Red run: the first pytest command on `tests/test_projects_json_lock.py` before the code change fails the four site cases with `disabledPlanSources` missing from the file (and the `updating_projects` cases with `AttributeError`).
   Deps: none
   Traps: read each moved block once more for an `await` and for a nested writer before committing; a `return` inside the block still writes, a `raise` does not, so every early `raise HTTPException` stays before any mutation; in `update_project` the response is built after the block from the updated entry; in `routes/context.py` only the mirror moves, and its surrounding `try/except Exception: pass` stays; `ensure_tracked_project` keeps its outer `except Exception` and its return values; do not delete `save_projects` or change `load_projects`; the test's rival thread must be joined in every case, also on failure; new tests go in `tests/`, not in a production module.

2. **The backend writer (D3).** In `tests/test_projects_json_lock.py` add first:
   - the `rival` case against `task_control._add_project(entry, "by_id", root)` with the registry in the keyed shape: afterwards the file holds the new project and `disabledPlanSources` on `p1`;
   - `_add_project` waits for the web-server lock: a thread holds `locked_projects_file` for 0.3 s; `_add_project` called meanwhile returns only after it is released, and both changes are in the file;
   - atomic write: with `os.replace` replaced to raise `OSError`, `_add_project` raises, the registry is byte-identical to before, and the directory holds no `.projects.json.*` temporary file;
   - the list shape still works: `_add_project(entry, "list", root)` appends the entry.

   Run and keep the failing output. Then change `_add_project` as D3 says.
   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_projects_json_lock.py tests/test_mcp_project_create.py tests/test_mcp_task_control.py
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   $V/ruff format --check apps/backend/agents/tools_pkg/tools/task_control.py tests/test_projects_json_lock.py
   ```
   Tests pass; the ratchet says PASSED (after the step's commit); format is clean.
   Red run: the same pytest command restricted to the new cases (`-k add_project`) before the code change fails the rival case (`disabledPlanSources` missing), the wait case and the atomic case.
   Deps: 1
   Traps: the lock file name must be the web-server's (`projects.json.lock` beside the registry); create the parent directory before opening the lock; the lock is released in a `finally`; the temporary file is in the registry's directory (same filesystem) and is removed on any failure; the file's shape handling (`by_id` re-read, list append) does not change; add only stdlib imports (`fcntl`, `os`, `tempfile`) if they are not imported yet; TFactory's copy of this file is a different repository and is not touched.

3. **Changelog.** In `CHANGELOG.md` under `## Unreleased` → `### Bug Fixes` add one bullet: `- **projects registry (#1208):** every writer of `projects.json` now holds the file lock from its load to its write, so two overlapping requests no longer drop each other's changes (a plan-source toggle could vanish after an auto-fix or project settings save); the MCP project tool writes the file atomically.`
   → verify by: `grep -c "projects registry (#1208)" CHANGELOG.md` prints `1`.
   Deps: 2
   Traps: one bullet, under `Unreleased` only; no version bump.

## Post-merge

1. No deploy step of its own: the change ships with the next PFactory release.
2. If atomic auto-fix queue edits are wanted (two overlapping queue changes can still drop one), file a PFactory issue; this plan leaves that as it is.

## Tests

The commands under steps 1 to 3, all green.

## Rollback

Revert the merge commit. No data migration: the file format is unchanged, and a leftover `projects.json.lock` file is the one the safe writers already create.

## Deviations

None yet.

## Evidence

## Review triage
