---
status: approved
issue: 1124
intent: intent/2026-12-05-1124-plan-source-toggles.md
---

# Spec: project admins can turn plan sources on and off

## Design

### What can be switched

Only registry entries of kind `infra-adapter` and `knowledge-connector`. They are the only kinds
with a runtime consumer: `PlanService._enrich` (`apps/backend/plan/service.py:2148`). Entry ids are
the registry ids: `infra:<adapter name>` and `knowledge:<connector name>`.

`discover_builtins` (`apps/backend/plan/registry/loader.py:48`) does not import `best_practices`,
so `knowledge:best-practices` is missing from the registry although `_enrich` runs it. Add it to
that import tuple, so every source `_enrich` can run has a registry id.

### Narrow only

`PFACTORY_ENRICH_ADAPTERS` and `PFACTORY_ENRICH_CONNECTORS` stay the deployment allowlist. A
project override can only switch a source off. A source runs for a project when the deployment
lists it and the project has not switched it off. Switching a source "on" for a project removes the
override; it never adds a source the deployment has off.

### Storage

Projects live in `projects.json` (`apps/web-server/server/services/project_paths.py`), not in the
`projects` table: `Project.settings_json` has no reader or writer. The override is a new key on the
project record:

```json
"plan_sources": { "infra:aws": { "enabled": false } }
```

Only `enabled: false` is stored. Enabling deletes the entry's key. No migration. The write reads,
changes and writes inside `locked_projects_file` (a new `update_project` helper), so two toggles
cannot lose one another.

The existing writers (`routes/projects.py`, `routes/context.py`, `services/auto_fix_service.py`)
read the registry, change it and call `save_projects` with the whole snapshot, without holding the
lock in between. One of them could write an old `plan_sources` back and silently undo a disable.
So `save_projects` keeps the on-disk `plan_sources` of every project it writes: that key is owned
by `update_project` alone. If the registry cannot be read at that moment, `save_projects` raises
and writes nothing; treating an unreadable file as empty would erase every stored disable.

### REST (new file `apps/web-server/server/routes/project_plan_sources.py`, prefix `/api/projects`)

- `GET /api/projects/{project_id}/plan-sources`, guard `require_project_access("viewer")`:

  ```json
  { "can_edit": true,
    "entries": [ { "id": "infra:aws", "kind": "infra-adapter", "title": "aws", "version": "0.1.0",
                   "capabilities": ["enrich", "read-only"],
                   "toggleable": true, "deployment_enabled": true, "project_enabled": false,
                   "enabled": false } ] }
  ```

  `enabled` is `deployment_enabled and project_enabled` for a toggleable entry and the catalogue
  value otherwise (then `deployment_enabled` and `project_enabled` equal it). `can_edit` is whether
  the caller has the `admin` role on the project, computed the way `get_project` does it
  (`visible_project_ids(user, db, "admin")`), so the UI needs no role of its own.
- `PUT /api/projects/{project_id}/plan-sources/{entry_id}`, guard `require_project_access("admin")`,
  body `{"enabled": bool}` with `extra="forbid"`. Returns the entry row in the GET shape.
  - unknown project or entry id: 404; an entry that is not toggleable: 422; any other body key: 422.
  - writes one audit row in the request transaction: action `plan_source.update`, resource type
    `project`, resource id the project id, details `{"entry_id", "enabled"}`.
- `GET /api/plan/meta/registry` is unchanged.

### Enforcement

The planning backend cannot import the web server, and plans are processed from several entry
points (REST, GitHub intake, the stage poller, resumed jobs). So the override is looked up where it
is used, not passed in by each caller:

- `plan/service.py` gets a module attribute `plan_source_resolver` (`None` by default) and a helper
  `_disabled_plan_sources(session)`. The web server sets the resolver when
  `routes/project_plan_sources.py` is imported; it reads `plan_sources` from `projects.json` (a
  synchronous file read, safe in the worker thread `process` runs in).
- Many sessions carry no `project_id`, only the target `repo` (text, file and issue intake). The
  resolver therefore takes `(project_id, repo, provider, org_id)`: with a project id it uses that
  project; otherwise it uses the registered projects the repo matches, by the same rule
  `require_repo_project_role` uses (its nested matcher moves to a module-level pure function,
  `projects_matching_repo`), and only those whose `org_id` equals the session's `org_id`. Without
  that limit an admin of another organization could register the same repository and switch
  sources off for sessions that are not theirs. If several projects of the organization match, a
  source is off when any of them has it off. A session with neither, or a repo no project of its
  organization registers, has no project to hold a switch and runs deployment defaults.
- `_detect_and_plan_type` passes the disabled ids to `_enrich`, which drops disabled adapters and
  connectors from its two lists and also removes findings an earlier run stored for them.
- No resolver, no matching project or no override: behaviour is exactly as today.
- If the resolver raises, enrichment is skipped for that run and a warning is logged. A source the
  project switched off must not run because a file read failed.

### MCP

Two tools in `apps/backend/agents/tools_pkg/tools/plan_control.py`, each one HTTP call:

- `plan_sources_list {project_id}` → `GET /api/projects/{project_id}/plan-sources`
- `plan_source_set {project_id, entry_id, enabled}` → `PUT …/plan-sources/{entry_id}`

and two proxy routes in `apps/web-server/server/mcp_stdio/router.py`: the read on `mcp:read` with
`_authorize_key(key, project_id, db)`, the write on `project:write` with
`_authorize_key(key, project_id, db, "admin")` and an `mcp.plan_source.update` audit row.
`scope_role_ceiling` caps `project:write` at `member`, so a minted key can write only when it also
holds a scope with an `admin` ceiling (`task:merge` today). The legacy admin token can write where
the deployment still accepts it as a full-access key (`LEGACY_SHARED_TOKEN_FULL_ACCESS`). No new
scope is added.

### UI

`RegistryPanel` gets an optional `projectId`. With it, the panel reads the project endpoint instead
of `/api/plan/meta/registry`, shows a `Switch` on each toggleable entry when `can_edit` is true, and
shows "off for this deployment" (switch disabled) when `deployment_enabled` is false. Without
`projectId` it behaves as today. `SectionRouter` passes `project.id`. The Templates and Providers
tabs are unchanged. New strings go under `projectSections.planSources` in en, fr and pt-BR.

## Alternatives rejected

- **Editing a source's settings per project (base URL, space id, wiki root).** Not in this change.
  Credentials are deployment-wide (`PFACTORY_CONFLUENCE_TOKEN` and the like,
  `plan/service_helpers.py:48`). A project-chosen `base_url` would send the deployment token to a
  host the project admin picks; a project-chosen `space_id` or wiki `root` would read another
  team's space or the server's disk with it. Safe per-project settings need per-project
  credentials first. That is a separate issue and an owner decision; the PR files it.
- **Letting a project switch on a source the deployment has off.** It would make a project admin
  able to start cloud probes with deployment credentials the operator did not offer.
- **Toggles for templates and finding providers (`plan.providers`).** Neither is read from the
  registry at run time, so each needs its own enforcement point. A switch that changes nothing is
  worse than no switch. Follow-up issue.
- **`Project.settings_json` in the database.** Nothing reads or writes that column; project
  settings live in `projects.json`. Using the column would create a second store.
- **A `project_id` parameter on `GET /api/plan/meta/registry`.** That route is global and
  unguarded by project; a project-scoped route under `/api/projects/{project_id}` gets the
  existing access checker and passes the route inventory test without an exception.
- **Passing overrides into `process()` from each caller.** Four call sites today, and a resumed job
  on another replica has no caller to pass them.
- **Stamping the authorized project id on every session at intake.** `session.project_id` also
  drives per-session authorization in `routes/plan_pipeline.py`, so stamping it changes who can
  read existing kinds of session. Matching by repo at lookup time changes no access rule.
- **Taking the lock in each of the nine existing registry writers.** Larger and in files other
  teams edit; keeping the key in `save_projects` covers all of them in one place.
- **A new `project:admin` key scope.** It changes key minting and its UI; out of scope.
- **A factory-cli command.** This repository has no `shared/factory-cli`; the MCP tools are the
  CLI surface here.

## Risks

- `projects.json` is on one RWO volume (see `locked_projects_file`). A replica without that volume
  would see no overrides and run deployment defaults. That is the existing limit of every project
  setting, not new.
- Adding `knowledge:best-practices` to the registry adds one entry to `/api/plan/meta/registry`;
  a test that counts entries would need its number changed.
- The audit insert follows the repository rule that an audit failure never fails the business
  request (`audit_service.log_audit_event`): a toggle can succeed without its row if the audit
  table is unavailable. The failure is logged by the audit service.
- `save_projects` now fails on an unreadable or corrupt `projects.json` where it used to overwrite
  it. Every reader of that file already fails in that state, so the registry was unusable anyway.
- A resolver failure skips enrichment for the run, so the plan has fewer findings until the file is
  readable again. The warning carries no project id: `plan/` has no log sanitizer and the id is
  caller-supplied.
- Other teams edit `_enrich` and `SectionRouter.tsx` in this wave; the change there is a few lines
  to keep the conflict small.
- MCP writes need an admin-ceiling key, which only `task:merge` gives today. Operators may find
  that surprising; the tool description says it.

## Verification

- pytest, web server: GET as viewer (200, `can_edit` false) and admin (`can_edit` true); PUT as
  admin 200 and the override is in `projects.json`; member 403; unknown entry 404; non-toggleable
  entry 422; extra body key (`config`, `token`) 422; one `plan_source.update` audit row; enabling
  removes the key; the route inventory test still passes.
- pytest, web server: a whole-registry `save_projects` that read before a toggle does not undo it;
  the resolver finds a project by repo when the session has no project id, and ignores a matching
  project of another organization; `save_projects` on an unreadable registry raises and leaves the
  file as it was.
- pytest, backend: through `_detect_and_plan_type`, a repo-only session of a project that switched
  a deployment-enabled source off does not call it.
- pytest, backend: `_enrich` does not call a disabled adapter or connector that the deployment has
  on, and removes their earlier findings; another project still gets both; a raising resolver yields no enrichment;
  `tests/test_knowledge_wiring.py` passes unchanged.
- pytest, MCP: both tools make the expected HTTP call; the proxy write refuses a `project:write`
  key without an admin ceiling and accepts a key with `project:write` and `task:merge` held by a
  project admin.
- vitest: `RegistryPanel` with `projectId` shows the switch only when `can_edit`, sends the PUT,
  and disables the switch for a deployment-off entry; the app-shell plan-sources test passes.
- `npm run typecheck` and `npm run lint` in `apps/frontend-web`.
