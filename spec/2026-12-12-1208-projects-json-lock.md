---
status: approved
issue: 1208
intent: intent/2026-12-12-1208-projects-json-lock.md
---

# Spec: writers of projects.json no longer drop each other's updates

## Design

### D1. One helper for read-modify-write (`apps/web-server/server/services/project_paths.py`)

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

- The lock is held from the load to the write, so the block always starts from the latest file.
- The file is written only when the block ends normally. A block that raises (a 404, a validation error) writes nothing.
- A block that changes nothing still rewrites the same content. That is harmless and keeps the helper to one rule.
- It writes with `write_project_registry`, never `save_projects`: `flock` on a fresh handle is not re-entrant.
- `save_projects` stays for callers that replace the registry wholesale (tests and fixtures); its docstring says to use `updating_projects` for any change based on a load.

### D2. The lossy web-server writers move onto the helper

Each site's load, change and save go inside one `with updating_projects() as projects:` block. Reads that only feed the response stay outside.

| Site | Inside the block |
|---|---|
| `routes/projects.py` `ensure_tracked_project` | not the helper: it takes `locked_projects_file` itself, looks the project up under the lock and calls `write_project_registry` only when it inserts. It runs on every pipeline call and almost always finds the project, so it must not rewrite and sync the file each time |
| `routes/projects.py` `create_project` | `_check_project_overlap` and the insert (the directory checks and the clone stay before it) |
| `routes/projects.py` `update_project` | the 404 check, path checks and field updates |
| `routes/projects.py` `remove_project` | the 404 check and the delete |
| `routes/projects.py` `initialize_project` | only the timestamp and `autoBuildPath` update; `mkdir` stays outside |
| `routes/context.py` settings mirror | only the mirror block at the end; the early `load_projects()` goes, and the `.env` write stays outside |
| `services/auto_fix_service.py` `save_config`, `_set_queue` | the whole body after the import |

Rules for every block:

- No `await` inside. Two requests in one event loop that both want the lock would otherwise deadlock: the second `flock` blocks the loop's only thread, so the first can never release.
- No call that takes the lock again (`save_projects`, `save_disabled_sources`, `_update_checkout_settings`, another `updating_projects`). `_check_project_overlap` only reads (`load_projects`), which is safe.
- Blocking file work other than the registry itself stays outside, so the lock is held for milliseconds.

### D3. The backend writer (`apps/backend/agents/tools_pkg/tools/task_control.py`, `_add_project`)

- `_add_project` takes an exclusive `flock` on `<projects file>.lock` (the same file the web-server locks: `path.with_suffix(".json.lock")`) around its re-read and its write.
- The write goes to a temporary file in the same directory, is flushed and synced, and replaces the registry with `os.replace`.
- The backend cannot import the web-server's helper (the dependency runs the other way), so these few lines are repeated in `task_control.py`, with a comment naming `project_paths.py` as the twin.
- A one-line comment at `_projects_file` says that `PFACTORY_WORKSPACE_ROOT` and the web-server's `APP_PROJECTS_DATA_DIR` must point at the same directory; the lock only helps when both sides open the same file.
- The `shape` argument is still decided by the caller's earlier, unlocked load. A file that changes shape between that load and the write (list to keyed, or back) is written in the old shape. That race exists today and is not part of this task.
- The duplicate-id check in `project_create` (the caller) stays as it is; `_add_project` already re-reads the file in the keyed shape, and now re-reads the list shape under the lock too.

### D4. Database backend

PFactory has no database backend for the registry: no `PROJECTS_BACKEND` setting and no project store exist in this repository (TFactory has both). Every PFactory deployment uses `projects.json`, so the fix applies everywhere and nothing bypasses it.

## Alternatives rejected

- **Make `save_projects` merge with the file on disk.** It cannot tell a deliberate delete from a stale copy, so `remove_project` would resurrect or drop entries.
- **Hold the lock inside `load_projects`.** Readers do not need it, and there are about ninety read sites.
- **A re-entrant lock** (per-process `RLock` in front of the `flock`). More state to get wrong across threads and the event loop; the rule "no nested writer" is checked by reading eight short blocks.
- **Run each block in a thread** so awaiting would be safe. None of the blocks needs to await.
- **Move the registry to the database.** A migration, not a bug fix.
- **Import the web-server helper from the backend.** It would invert the package dependency.

## Risks

- **Deadlock by nesting or awaiting.** The lock is not re-entrant. Each moved block is small and is checked for awaits and nested writers; a test takes the lock from a second thread while a block is open and sees it released afterwards.
- **A blocked event loop.** While one request holds the lock, another request in the same process that wants it blocks the loop for the length of a JSON load and write. That is the case today for the three safe writers.
- **Queue against queue.** Callers of `_set_queue` build the new queue from `get_queue()` before calling it, so two overlapping queue changes can still drop one. This task protects the rest of the file from a queue write and the queue from other writers; it does not make queue edits atomic.
- **More than one node.** `flock` does not reach across nodes; the chart keeps the registry on one ReadWriteOnce volume.
- **Shape drift in the backend copy.** The lock-file name is derived the same way in both places; a test locks through the web-server helper and checks that `_add_project` waits.

## Verification

Each test puts a competing, correctly locked write (the plan-source toggle's shape) between a writer's load and its save, by starting it in a thread at the read whose result the writer saves: the first read for the auto-fix writers and `_add_project`, the second for `initialize_project` and the env route, which resolve the project path first. Every case was run on `dev` at `fe961041` and fails there. Before the fix the competing write finishes at once and is then overwritten; after it, the thread waits for the lock and both changes are in the file.

- O1: one such test per site class: `initialize_project` (projects routes), the settings mirror in `routes/context.py`, `save_config` and `_set_queue` (auto-fix). `ensure_tracked_project` leaves the file's modification time unchanged when the project already exists. Plus `updating_projects` itself: a block that raises writes nothing, and the lock is free again after the block.
- O2: the same test against the backend's `_add_project` in the keyed shape, and one where the web-server helper holds the lock and `_add_project` waits.
- O3: `_add_project` with `os.replace` failing leaves the old file intact and no temporary file behind.
- O4: eleven named existing test files for projects, the env route, auto-fix, plan sources and the MCP project tools stay green (120 passed, 1 skipped on `dev`).
