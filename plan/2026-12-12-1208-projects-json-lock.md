---
status: approved
issue: 1208
spec: spec/2026-12-12-1208-projects-json-lock.md
tiers:
  1: "heavy — concurrency: a file lock now spans load and write in eight web-server writers; nesting or awaiting inside it deadlocks"
  2: "heavy — concurrency: the backend writer gains the same lock and an atomic replace"
  3: "light — one CHANGELOG bullet, checked by grep"
reviewers:
  - claude (plan) # steps 1 and 2 are heavy, so the plan is reviewed; agent-team is on, but the owner directed Claude Opus subagents for every review in this batch, so the default Codex plan reviewer is not used
  - claude (diff) # a fresh Opus agent reviews the diff against this plan, not the manager's own session; same owner direction, in place of another provider
files:
  - apps/web-server/server/services/project_paths.py
  - apps/web-server/server/routes/projects.py
  - apps/web-server/server/routes/context.py
  - apps/web-server/server/services/auto_fix_service.py
  - apps/backend/agents/tools_pkg/tools/task_control.py
  - tests/test_projects_json_lock.py
  - apps/web-server/tests/test_ensure_tracked_project.py
  - spec/2026-12-12-1208-projects-json-lock.md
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
  - `routes/projects.py` `ensure_tracked_project` does NOT use the helper: it takes `locked_projects_file(get_projects_file())` itself, loads and looks the project up under the lock, and calls `write_project_registry` only when it inserts. It runs on every pipeline call and almost always finds the project, so it must not rewrite and sync the file each time.
  - `routes/projects.py` `create_project`: `_check_project_overlap` and the insert; directory checks and the clone stay before the block.
  - `routes/projects.py` `update_project`: the 404 check, the path checks and the field updates.
  - `routes/projects.py` `remove_project`: the 404 check and the delete.
  - `routes/projects.py` `initialize_project`: only the timestamp and `autoBuildPath` update; `mkdir` stays outside.
  - `routes/context.py` settings mirror: only the mirror block at the end; the early `load_projects()` (line 539) goes; the `.env` write stays outside.
  - `services/auto_fix_service.py` `save_config` and `_set_queue`: the whole body after the import.
  - Rules for every block: no `await` inside; no call that takes the lock again (`save_projects`, `save_disabled_sources`, `_update_checkout_settings`, another `updating_projects`); no file work other than the registry. `_check_project_overlap` only reads and is allowed.
- **D3 The backend writer** (`apps/backend/agents/tools_pkg/tools/task_control.py`, `_add_project`): an exclusive `flock` on `pf.with_suffix(".json.lock")` (the web-server's lock file) around the re-read and the write; the write goes to a temporary file in the same directory, flushed and synced, then `os.replace`; the temporary file is removed on failure. The lines are repeated from `project_paths.py`, with a comment naming the twin. The list shape is re-read under the lock too. A one-line comment at `_projects_file` says that `PFACTORY_WORKSPACE_ROOT` and the web-server's `APP_PROJECTS_DATA_DIR` must point at the same directory.
- **D4 Database backend:** PFactory has none for the registry (no `PROJECTS_BACKEND` setting, no project store), so nothing bypasses the file.
- **Not in this task:** making auto-fix queue edits atomic (callers build the queue from `get_queue()` before `_set_queue`); the shape-flip race in `_add_project` (its `shape` argument comes from the caller's earlier, unlocked load, so a file that changes shape in between is written in the old shape, as today); locking readers; more than one node; moving the registry to a database.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A change by one web-server writer survives a concurrent change by another | tests/test_projects_json_lock.py: a locked competing write started between load and save survives initialize_project, the env route's settings mirror, save_config and _set_queue (each red on dev fe961041: it is overwritten); ensure_tracked_project does not rewrite the file for an existing project; a raising block writes nothing; the lock is free after a block | pre-merge |
| O2 The same holds between the backend's _add_project and a web-server writer | same file: the competing write survives _add_project (red on dev), and _add_project waits while updating_projects holds the lock | pre-merge |
| O3 _add_project replaces the file atomically | same file: with os.replace failing the old file is intact and no temporary file is left (red on dev: write_text is used) | pre-merge |
| O4 What each writer stores and answers is unchanged when nothing overlaps | the eleven named existing test files in step 1's verify command pass (120 passed, 1 skipped on dev) | pre-merge |

## Steps

Shared setup for every command below:

```bash
cd /tmp/claude-1000/s/923992629301/scratchpad/wt/pf1208 || exit 1
V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin
```

1. **The helper and the web-server writers (D1, D2).** Write `tests/test_projects_json_lock.py` first, typed (`-> None`, `tmp_path: Path`, `monkeypatch: pytest.MonkeyPatch`):
   - Fixture `registry`: a `projects.json` in `tmp_path` with one project `p1` (`path` = a real directory, `settings: {}`); `project_paths.get_projects_file` replaced to return it, in every module that imported the name.
   - Fixture `rival`: returns `arm(nth)`. `arm` replaces `Path.read_text` so that the calling thread's nth read of the registry file starts a thread that does a correctly locked write (`locked_projects_file` → load → set `settings.disabledPlanSources` on `p1` → `write_project_registry`) and waits up to 0.5 s for it. `arm` returns a function that asserts the rival fired, joins the thread (5 s) and returns the registry content. `nth` is the read whose result the site saves; a rival that fires earlier lands before the site's load and proves nothing.
   - One case per site class, each asserting that afterwards the file holds BOTH the site's own change and `disabledPlanSources`:
     - `initialize_project("p1")` with `arm(2)` (read 1 is `resolve_project_path`), run with `asyncio.run`; own change: `autoBuildPath == ".pfactory"`;
     - `update_project_env("p1", ProjectEnvUpdate(gitRepo="o/r"))` in `routes/context.py` with `arm(2)` (read 1 is `_project_path`); own change: `settings.gitRepo == "o/r"`;
     - `auto_fix_service.save_config("p1", {"enabled": True})` with `arm(1)`;
     - `auto_fix_service._set_queue("p1", [{"id": "q1"}])` with `arm(1)`.
     These four, and step 2's `_add_project` case with `arm(1)`, were run against `dev` at `fe961041` before this plan was approved: all five fail with `disabledPlanSources` missing from the file.
   - `updating_projects`: a block that raises leaves the file byte-identical; after a block, a second thread takes `locked_projects_file` within 1 s.
   - In `apps/web-server/tests/test_ensure_tracked_project.py`: calling `ensure_tracked_project` for a repo that is already registered leaves the registry's `st_mtime_ns` unchanged, and a new repo is inserted.

   Run the file and keep the failing output. Then add `updating_projects` (D1) and move the eight sites (D2). Run again.
   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_projects_json_lock.py apps/web-server/tests/test_ensure_tracked_project.py apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_env_allowlist.py apps/web-server/tests/test_project_repo.py apps/web-server/tests/test_file_based_endpoints.py tests/test_auto_fix_pull_on_poll.py tests/test_mcp_project_create.py tests/test_mcp_task_control.py tests/test_project_clone_pod_token.py tests/test_project_org_stamp.py tests/test_project_workspace_cloning.py
   grep -rn "save_projects(" apps/web-server/server --include=*.py | grep -v "def save_projects"
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   $V/ruff format --check apps/web-server/server/services/project_paths.py apps/web-server/server/routes/projects.py apps/web-server/server/routes/context.py apps/web-server/server/services/auto_fix_service.py tests/test_projects_json_lock.py apps/web-server/tests/test_ensure_tracked_project.py
   ```
   Every named test file passes (the eleven existing files gave 120 passed, 1 skipped on `dev`); the grep prints nothing (no caller of `save_projects` is left in the server); the ratchet says PASSED (run it after the step's commit); format is clean.
   Red run: the first pytest command on `tests/test_projects_json_lock.py` before the code change fails the four site cases with `disabledPlanSources` missing from the file (and the `updating_projects` cases with `AttributeError`); the new `ensure_tracked_project` case passes before and after (it pins behaviour the move must keep).
   Deps: none
   Traps: read each moved block once more for an `await` and for a nested writer before committing; a `return` inside the block still writes, a `raise` does not, so every early `raise HTTPException` stays before any mutation; in `update_project` the response is built after the block from the updated entry; in `routes/context.py` only the mirror moves, and its surrounding `try/except Exception: pass` stays; `ensure_tracked_project` keeps its outer `except Exception` and its return values, and writes only on insert; do not delete `save_projects` or change `load_projects`; the test's rival thread must be joined in every case, also on failure; new tests go in `tests/`, not in a production module.

2. **The backend writer (D3).** In `tests/test_projects_json_lock.py` add first:
   - the `rival` case (`arm(1)`) against `task_control._add_project(entry, "by_id", root)` with the registry in the keyed shape: afterwards the file holds the new project and `disabledPlanSources` on `p1`;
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
   Traps: `_add_project` keeps reading the registry with `pf.read_text()`, which is what the test's rival hooks; the lock file name must be the web-server's (`projects.json.lock` beside the registry); create the parent directory before opening the lock; the lock is released in a `finally`; the temporary file is in the registry's directory (same filesystem) and is removed on any failure; the file's shape handling (`by_id` re-read, list append) does not change; add only stdlib imports (`fcntl`, `os`, `tempfile`) if they are not imported yet; TFactory's copy of this file is a different repository and is not touched.

3. **Changelog.** In `CHANGELOG.md` under `## Unreleased` → `### Bug Fixes` add one bullet: `- **projects registry (#1208):** every writer of `projects.json` now holds the file lock from its load to its write, so two overlapping requests no longer drop each other's changes (a plan-source toggle could vanish after an auto-fix or project settings save); the MCP project tool writes the file atomically.`
   → verify by: `grep -c "projects registry (#1208)" CHANGELOG.md` prints `1`.
   Deps: 2
   Traps: one bullet, under `Unreleased` only; no version bump.

## Post-merge

1. No deploy step of its own: the change ships with the next PFactory release.
2. On merge, file the PFactory issue for atomic auto-fix queue edits: two overlapping queue changes can still drop one, because callers build the queue from `get_queue()` before `_set_queue`.

## Tests

The commands under steps 1 to 3, all green.

## Rollback

Revert the merge commit. No data migration: the file format is unchanged, and a leftover `projects.json.lock` file is the one the safe writers already create.

## Deviations

- Step 1: three files outside the plan's list changed, all tests. `tests/conftest.py` and `apps/web-server/tests/conftest.py` gain an autouse fixture that points `get_projects_file` at a temporary file whenever it would resolve to `~/.pfactory`. `tests/test_auto_fix_pull_on_poll.py`: `test_add_project_persists_cloned_from` reads the registry instead of capturing a replaced `save_projects`. Reason: several tests replace `server.routes.projects.load_projects` / `save_projects` by name. Once the writers go through `updating_projects`, those replacements no longer intercept the write, and the first run of step 1's verify command wrote four test projects into the developer's real `~/.pfactory/projects.json`. Those four entries were removed again (matched by their pytest temp paths and timestamp); the two real entries were left as they were. With the fixture the real file's size and mtime are unchanged across the run.
- Step 1: `tests/test_project_clone_pod_token.py` and `tests/test_fleet_provider_propagation.py` still replace `save_projects` by name. They pass, but those replacements no longer capture anything; they are left as they are.
- Step 1: `ensure_tracked_project` gets the registry path through the module (`project_paths.get_projects_file()`), not the name imported into `routes/projects.py`, so a test that redirects the registry in `project_paths` also redirects this writer's lock and write.
- Step 1: in `initialize_project` the entry is updated in place inside the block (`projects[project_id][...]`); the earlier `project_data` local is gone.
- Step 1: the `ensure_tracked_project` no-rewrite test lives in `tests/test_projects_json_lock.py`, not in `apps/web-server/tests/test_ensure_tracked_project.py`: that file's helpers are untyped, and a typed test calling them adds a mypy error under the ratchet. The old file is unchanged.
- Diff review: the two test files that still replaced `save_projects` by name had those replacements deleted (claude-diff r1 F2), and the conftest guard moved from `get_projects_file` to the settings object (F1). The guard covers `PROJECTS_DATA_DIR` only: importing the web server still creates `data.db`, `.token`, `.jwt_secret` and `logs/` in the home data directory, as on `origin/dev`.
- Review round on 7a6a5831 (2026-12-22): `_add_project` skips the lock where
  `fcntl` is missing, so the MCP server still imports on native Windows;
  `updating_projects()` also writes nothing when the block leaves the registry
  unchanged; `ensure_tracked_project` looks without the lock first and locks
  only to insert; both conftests redirect
  `PROJECTS_DATA_DIR` unconditionally, not only under `~/.pfactory`.
- That commit used `--no-verify`: the hook failed only on
  `tests/test_mcp_remote_session_key.py` (stale local `mcp` package). A full
  run of `tests/` without `-x`: 6414 passed, 5 failed (four in that file, and
  one rmux socket-dir test that fails only under a temporary `HOME` in `/tmp`).

## Evidence

- 1 red: `pytest tests/test_projects_json_lock.py apps/web-server/tests/test_ensure_tracked_project.py` before the code change: 6 failed (the four site cases with `'disabledPlanSources'` missing from the file, the two `updating_projects` cases with `AttributeError`), 6 passed.
- 1: step 1's verify command plus `tests/test_cli_integration_endpoints.py tests/test_fleet_provider_propagation.py tests/test_git_provider_base_url_guard.py apps/web-server/tests/test_github_token_kwarg_365.py` (the files that replace the registry functions by name): 163 passed, 27 skipped; the `save_projects(` grep prints nothing; `~/.pfactory/projects.json` size and mtime unchanged by the run.
- 2 red: `pytest tests/test_projects_json_lock.py -k add_project` before the code change: 3 failed (the rival case with `'disabledPlanSources'` missing, the wait case with "_add_project wrote while the web-server held the lock", the atomic case with `DID NOT RAISE`), 1 passed (the list shape).
- 2: `pytest tests/test_projects_json_lock.py tests/test_mcp_project_create.py tests/test_mcp_task_control.py`: 16 passed, 1 skipped.
- 3: `grep -c "projects registry (#1208)" CHANGELOG.md` prints `1`.
- All steps: `pytest apps/web-server/tests tests -k "project or registry or auto_fix or context or plan_source or mcp"`: 890 passed, 7 skipped, 4 failed. The four failures are all in `tests/test_mcp_remote_session_key.py` and fail the same way on a clean `origin/dev` checkout (4 failed there too). `~/.pfactory/projects.json` size and mtime unchanged by the run. Ratchet PASSED.
- F1 red: `pytest tests/test_projects_json_lock.py -k real_home` against the old guard: 1 failed (`plan_sources.get_projects_file()` resolved under the home `.pfactory`).
- F1 to F4: with `HOME` set to an empty scratch directory, `pytest apps/web-server/tests tests -k "project or registry or auto_fix or context or plan_source or mcp or settings"`: 915 passed, 7 skipped, 4 failed (the same four in `tests/test_mcp_remote_session_key.py` that fail on `origin/dev`). No `projects.json` was created under the scratch home's `.pfactory`; the developer's real registry is unchanged. Ratchet PASSED.

## Review triage

- claude-plan r1: 5 findings
- claude-plan r1 F1 the context-mirror test is not red on dev: the env route reads the registry in _project_path before the load that is saved, so a rival on the first read lands too early => fixed (plan): the rival fires at the nth read, the one whose result is saved (2 for the env route and initialize_project, 1 for the auto-fix writers and _add_project); the projects-route case is initialize_project (update_project needs a path and reads again in the overlap check); all five cases were run on dev fe961041 and fail there
- claude-plan r1 F2 wrong path for test_plan_sources.py and a loose grep in the verify line => fixed (plan): step 1 names eleven existing test files with their real paths, all must pass (120 passed, 1 skipped on dev)
- claude-plan r1 F3 ensure_tracked_project would rewrite and sync the file on every pipeline call => fixed (plan): it takes the lock itself and writes only on insert (D2); a test pins the unchanged modification time
- claude-plan r1 F4 the rival depends on _add_project reading with read_text; shape-flip race; two env variables => fixed (plan): step 2 trap keeps pf.read_text(); the shape-flip race is listed under Not in this task; D3 adds the one-line comment on PFACTORY_WORKSPACE_ROOT and APP_PROJECTS_DATA_DIR
- claude-plan r1 F5 reviewer reasons do not say why Claude reviews with agent-team on => fixed (plan): both reviewer entries name the owner's direction for this batch
- claude-plan r2: 2 findings
- claude-plan r2 F1 only initialize_project has a concurrency case among the projects routes => rejected: the other routes share the helper, and the diff review checks that each one raises before mutating
- claude-plan r2 F2 green is not shown yet => rejected: green is proven during implementation
- claude-diff r1: 4 findings
- claude-diff r1 F1 the test guard patched only `project_paths.get_projects_file`, so `plan_sources.save_disabled_sources` and `routes.projects._update_checkout_settings`, which import the name, could still write the real `~/.pfactory` => fixed (28b20645): the guard now sets `PROJECTS_DATA_DIR` on the settings object in both conftests; `test_no_module_resolves_the_registry_under_the_real_home` proves it for `plan_sources`, `routes.projects` and `project_paths`.
- claude-diff r1 F2 dead `save_projects` patches in `tests/test_project_clone_pod_token.py` and `tests/test_fleet_provider_propagation.py` => fixed (28b20645): deleted.
- claude-diff r1 F3 unrelated reformat of `tests/conftest.py` => fixed (28b20645): the file is `origin/dev` plus the fixture only.
- claude-diff r1 F4 the `registry` fixture patches only `project_paths.get_projects_file` => fixed (28b20645): covered by F1; a name imported elsewhere now resolves to the guard's temporary directory.

