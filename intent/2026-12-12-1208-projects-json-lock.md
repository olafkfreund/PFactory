---
status: approved
issue: 1208
author: olafkfreund
---

# Intent: writers of projects.json no longer drop each other's updates

## Problem

`projects.json` is PFactory's project registry: one file holding every project and its settings. Each writer reads the whole file, changes one part and writes the whole file back.

`save_projects` (`apps/web-server/server/services/project_paths.py`) takes the file lock only around the write. Most callers load before that, outside the lock. Two requests that overlap therefore both start from the same old content, and the one that saves last silently removes what the other wrote.

Reproduced on `dev` at `fe961041`: a plan-source toggle (`disabledPlanSources`) that had answered success and was on disk is gone after `auto_fix_service.save_config`, which had loaded before the toggle, saves.

- **Safe today** (lock held across load and write): `plan_sources.save_disabled_sources`, `_update_checkout_settings` in `routes/projects.py`, `_stamp_legacy_projects` in `main.py`.
- **Lossy** (load unlocked, then `save_projects`): in `routes/projects.py` `ensure_tracked_project`, `create_project`, `update_project`, `remove_project` and `initialize_project`; the settings mirror in `routes/context.py`; `save_config` and `_set_queue` in `services/auto_fix_service.py`.
- **No lock, not atomic:** `_add_project` in `apps/backend/agents/tools_pkg/tools/task_control.py` re-reads the file and writes it with `write_text`. A reader can also see a half-written file.

## Proposed outcome

- **O1.** A change made by one web-server writer of `projects.json` survives a concurrent change by any other web-server writer: both are in the file afterwards.
- **O2.** The same holds between the backend's `_add_project` and a web-server writer.
- **O3.** `_add_project` replaces the file atomically; no reader sees a partial file.
- **O4.** What each writer stores, and what each route answers, is unchanged when nothing overlaps.

## Affected users and systems

- PFactory web-server: project create, update, remove and initialize; project env settings; auto-fix config and queue; plan-source toggles.
- PFactory backend MCP tools that register a project.
- Anyone whose project settings were saved while another request wrote the registry.

## Constraints

- The lock is `flock` on a freshly opened handle: taking it twice in one process blocks for good. No code that holds it may call `save_projects`, and in an `async` route nothing may be awaited while it is held.
- The file format and both of its shapes (keyed by id; the tools' list form) stay as they are.
- The lock is per node; the chart keeps the registry on one ReadWriteOnce volume. More than one node is out of scope.
- No new dependency.

## Open questions

None. PFactory has no database backend for the registry (there is no `PROJECTS_BACKEND` switch in this repository), so every deployment uses the file and is affected.
