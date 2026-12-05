---
status: approved
issue: 1124
spec: spec/2026-12-05-1124-plan-source-toggles.md
coders:        # this wave is Claude-only (owner's instruction for the 2026-12-05 run)
  1: claude    # independent: no Deps, passes its own pytest file alone
  2: claude    # heavy (authorization and audit); Deps 1 is done before it starts
  3: claude    # heavy (key-scope authorization); Deps 2 is done before it starts
  4: claude    # independent of 1 and 3 once step 2's response shape exists; own vitest file
  5: claude    # light documentation, after 2 and 3
tiers:
  1: "standard — local new logic in the enrich stage with a regression test file"
  2: "heavy — new write endpoint: project-role authorization, audit row, shared project store, a move inside project_authz.py"
  3: "heavy — MCP write behind key scopes and the role ceiling"
  4: "standard — one panel gains a fetch and a switch, with a vitest file"
  5: "light — openapi.yaml and one guide table, checked by scripts/validate-catalog.py"
reviewers:
  - codex (plan)   # plan review before approval; the wave's default plan reviewer
  - codex (diff)   # diff review after step 5; a provider other than the implementer
files:
  - plan/2026-12-05-1124-plan-source-toggles.md
  - apps/backend/plan/service.py
  - apps/backend/plan/registry/loader.py
  - apps/backend/agents/tools_pkg/tools/plan_control.py
  - apps/web-server/server/routes/project_plan_sources.py      # new
  - apps/web-server/server/services/project_paths.py
  - apps/web-server/server/services/audit_service.py
  - apps/web-server/server/routes/project_authz.py             # pure extraction of the repo matcher
  - apps/web-server/server/main.py
  - apps/web-server/server/mcp_stdio/router.py
  - apps/web-server/tests/test_project_authz_routes.py
  - apps/web-server/tests/test_project_plan_sources_store.py   # new
  - tests/test_plan_source_overrides.py                        # new
  - tests/test_mcp_plan_tools_use_http.py
  - tests/test_mcp_stdio_proxy.py
  - tests/test_registry_and_bases.py                           # only if an entry count changes
  - apps/frontend-web/src/components/planning/RegistryPanel.tsx
  - apps/frontend-web/src/components/planning/__tests__/RegistryPanel.test.tsx   # new
  - apps/frontend-web/src/components/settings/sections/SectionRouter.tsx
  - apps/frontend-web/src/lib/planning-api.ts
  - apps/frontend-web/src/shared/types/plan.ts
  - apps/frontend-web/src/shared/i18n/locales/en/settings.json
  - apps/frontend-web/src/shared/i18n/locales/fr/settings.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/settings.json
  - apps/frontend-web/src/__tests__/app-shell.test.tsx
  - openapi.yaml
  - guides/agent-handoff.md
dependencies: []
---

# Plan: project admins can turn plan sources on and off

Worktree: the team worktree on branch `feat/1124-plan-source-overrides`, base `dev`. Line numbers
are from `origin/dev` at `6fdf1d6d`; other teams edit `service.py` and `SectionRouter.tsx` in this
wave, so find the quoted text if a line moved.

## Approved decisions (from the spec)

- **Switchable:** only registry entries of kind `infra-adapter` and `knowledge-connector`. Ids are
  `infra:<adapter name>` and `knowledge:<connector name>`.
- **Narrow only:** `PFACTORY_ENRICH_ADAPTERS` and `PFACTORY_ENRICH_CONNECTORS` stay the deployment
  allowlist. A source runs for a project when the deployment lists it and the project has not
  switched it off. A project can never add a source.
- **Storage:** a `plan_sources` key on the project record in `projects.json`:
  `{"infra:aws": {"enabled": false}}`. Only `enabled: false` is stored; enabling deletes the key.
  No database change. `Project.settings_json` is not used.
- **One owner of the key:** only the new `update_project` helper changes `plan_sources`.
  `save_projects` keeps the on-disk `plan_sources` of every project it writes, so the nine existing
  read-then-save writers cannot undo a toggle. When the registry cannot be read, `save_projects`
  raises and writes nothing.
- **No settings editing.** The write body is exactly `{"enabled": bool}`. Any other key is a 422.
  Reason: source credentials are deployment-wide, so a project-chosen `base_url`, `space_id` or
  wiki `root` would point a deployment credential where the project admin chooses.
- **No toggles for templates or finding providers.** They have no registry-driven runtime consumer.
- **Enforcement by lookup:** `plan.service.plan_source_resolver` (module attribute, default `None`)
  is set by the web server and takes `(project_id, repo, provider, org_id)`. With a project id it
  uses that project; otherwise the registered projects the repo matches (the rule
  `require_repo_project_role` uses) whose `org_id` equals the session's `org_id`, so a project of
  another organization that registers the same repository has no effect; a source is off when any
  of those projects has it off.
  `_enrich` skips disabled sources and removes their earlier findings. No resolver, no matching
  project or no override: behaviour as today. A raising resolver: no enrichment for that run, one
  warning without the project id. `session.project_id` is not stamped at intake (it drives
  per-session authorization).
- **Audit failure:** as everywhere in this repository, a failed audit insert does not fail the
  request (`log_audit_event` swallows and logs it). The toggle still succeeds.
- **REST:** `GET /api/projects/{project_id}/plan-sources` (viewer) and
  `PUT /api/projects/{project_id}/plan-sources/{entry_id}` (admin). `GET /api/plan/meta/registry`
  is unchanged.
- **Audit:** `plan_source.update` (REST, in the request transaction) and `mcp.plan_source.update`
  (MCP), resource type `project`, resource id the project id, details `{"entry_id", "enabled"}`.
- **MCP:** tools `plan_sources_list` and `plan_source_set`; proxy read on `mcp:read`, proxy write on
  `project:write` plus the project `admin` role. `scope_role_ceiling` caps `project:write` at
  `member`, so a minted key writes only if it also holds `task:merge`; the legacy admin token can
  where `LEGACY_SHARED_TOKEN_FULL_ACCESS` still accepts it. No new scope.
- **UI:** `RegistryPanel` takes an optional `projectId`; the switch shows only when the server says
  `can_edit`. Templates and Providers tabs unchanged.
- **Not built:** a factory-cli command (this repo has none), a `project_id` parameter on the meta
  registry route, a new key scope.

Response shape of the GET (the PUT returns one entry in the same shape):

```json
{ "can_edit": true,
  "entries": [ { "id": "infra:aws", "kind": "infra-adapter", "title": "aws", "version": "0.1.0",
                 "capabilities": ["enrich", "read-only"], "config": {},
                 "toggleable": true, "deployment_enabled": true, "project_enabled": false,
                 "enabled": false } ] }
```

For a toggleable entry `enabled = deployment_enabled and project_enabled`. For any other entry
`toggleable` is false and the three flags all equal the catalogue's `enabled`.

## Steps

1. **Enforcement in the enrich stage.** `apps/backend/plan/service.py`,
   `apps/backend/plan/registry/loader.py`, new `tests/test_plan_source_overrides.py`.

   - `service.py`, right after `logger = logging.getLogger(__name__)` (line 376; `Callable` is
     already imported on line 22; `PlanSession` is defined above, line 108):

     ```python
     # Set by the web server (routes/project_plan_sources.py):
     # (project_id, repo, provider, org_id) -> {entry_id: {"enabled": bool}} (#1124).
     plan_source_resolver: Callable[[str | None, str | None, str, str | None], dict] | None = None


     def _disabled_plan_sources(session: PlanSession) -> frozenset[str] | None:
         """Registry ids the session's project switched off; None when the lookup failed."""
         if plan_source_resolver is None or not (session.project_id or session.repo):
             return frozenset()
         try:
             overrides = (
                 plan_source_resolver(
                     session.project_id, session.repo, session.provider, session.org_id
                 )
                 or {}
             )
         except Exception:  # noqa: BLE001 - a switched-off source must not run on a failed read
             logger.warning("plan-source overrides unreadable; enrichment skipped for this run")
             return None
         return frozenset(
             k for k, v in overrides.items() if isinstance(v, dict) and v.get("enabled") is False
         )
     ```

   - `service.py:1927`: `plan = self._enrich(plan_type_apply(detected))` becomes
     `plan = self._enrich(plan_type_apply(detected), _disabled_plan_sources(session))`.
   - `service.py:2148` `_enrich`: signature
     `def _enrich(self, plan: NormalizedPlan, disabled: frozenset[str] | None = frozenset()) -> NormalizedPlan:`.
     First statement after the docstring: `if disabled is None: return plan`.
     Right after `enrichment = plan.enrichment.model_copy(deep=True)`, when `disabled` is not
     empty, drop stored findings of disabled sources: keep an `infra` item unless it is a dict with
     `f"infra:{item.get('adapter')}" in disabled`, and a `knowledge` item unless it is a dict with
     `f"knowledge:{item.get('connector')}" in disabled`.
     In the `adapters = [...]` comprehension (line 2175) add the condition
     `and f"infra:{n.strip()}" not in disabled`; in the `connectors = [...]` comprehension
     (line 2213) add `and f"knowledge:{n.strip()}" not in disabled`. Nothing else in `_enrich`
     changes.
   - `loader.py:48`: add `"best_practices"` to the tuple
     `("git_markdown", "backstage", "confluence", "gitbook", "notion")`, so the registry has
     `knowledge:best-practices`, which `_enrich` already runs.
   - `tests/test_plan_source_overrides.py` (model it on `tests/test_knowledge_wiring.py:131`, which
     calls `PlanService._enrich(None, plan)` with env set by `monkeypatch.setenv`). Both source
     kinds are tested with the deployment flag ON and with a call recorder, so the test fails if
     the invocation filter is missing:
     - Fake adapter: `monkeypatch.setitem(plan.enrich.base._REGISTRY, "fakeinfra", FakeAdapter)`
       where `FakeAdapter(**kw).to_enrichment()` appends to a `calls` list and returns
       `{"adapter": "fakeinfra", "available": True}`; `PFACTORY_ENRICH_ADAPTERS=fakeinfra` (not a
       cloud adapter name, so the cloud-relevance gate at line 2182 does not drop it).
     - Fake connector: `monkeypatch.setitem(plan.enrich.knowledge.base._REGISTRY, "fakewiki", FakeConnector)`
       where `to_enrichment(text, limit=8)` appends to `calls` and returns
       `[{"connector": "fakewiki", "title": "t"}]`; `PFACTORY_ENRICH_CONNECTORS=fakewiki`.
     - The plan under test is pre-seeded with earlier findings of both:
       `enrichment.infra = [{"adapter": "fakeinfra", "stale": True}]` and
       `enrichment.knowledge = [{"connector": "fakewiki", "stale": True}]`.
     - Disabled (`frozenset({"infra:fakeinfra", "knowledge:fakewiki"})`): `calls` is empty and the
       result has no `fakeinfra` infra item and no `fakewiki` knowledge item (the stale ones are
       gone).
     - The other project (`frozenset()`, and also the one-argument call): both fakes were called
       once and the result holds their fresh items, not the stale ones.
     - Only one disabled (`frozenset({"infra:fakeinfra"})`): the connector still runs.
     - `_enrich(None, plan, None)` returns the plan unchanged and calls nothing.
     - `_disabled_plan_sources`: with `monkeypatch.setattr(plan.service, "plan_source_resolver", fn)`
       where `fn(project_id, repo, provider, org_id)` records its arguments and returns
       `{"infra:aws": {"enabled": False}, "infra:gcp": {"enabled": True}}` for project `"p1"` and
       `{}` otherwise. Sessions are
       `SimpleNamespace(project_id=..., repo=..., provider="github", org_id="org-a")`:
       `p1` gives `{"infra:aws"}`; `p2` gives empty; a session with only `repo="o/r"` calls `fn`
       with `(None, "o/r", "github", "org-a")`; a session with neither does not call `fn` and gives
       empty; a raising `fn` gives `None`; resolver `None` gives empty.
     - Wiring, through the pipeline entry point (this is the test that fails if line 1927 keeps
       its one-argument call): build `PlanService()`, `ingest_text` a small plan with
       `repo="o/r"` and no `project_id`, replace `PlanService._reconnoiter` with a function that
       returns the plan it is given (no clone), set `PFACTORY_ENRICH_CONNECTORS=fakewiki` with the
       fake connector registered, and set the resolver to return
       `{"knowledge:fakewiki": {"enabled": False}}` when `repo == "o/r"`. Call
       `service._detect_and_plan_type(session)`: the fake connector was not called and the
       returned plan has no `fakewiki` item. With the resolver returning `{}` the fake is called
       once.
     - `load_registry().get("knowledge:best-practices")` is not `None`.

   → verify by `apps/backend/.venv/bin/pytest tests/test_plan_source_overrides.py tests/test_knowledge_wiring.py tests/test_registry_and_bases.py tests/test_registry_skill_entries.py -q`
   Deps: none
   Traps: `tests/test_knowledge_wiring.py` calls `_enrich(None, plan)` with one argument and
   `self=None`: keep the default and do not touch `self` in `_enrich`. The fake registries are
   module dicts named `_REGISTRY` in `plan/enrich/base.py` and `plan/enrich/knowledge/base.py`;
   `_enrich` instantiates with `get_adapter(name)` and `get_connector(name, **kw)`.
   `_disabled_plan_sources` must read the module global at call time (no `from plan.service import plan_source_resolver` in
   tests or callers), or `monkeypatch.setattr` has no effect. Do not log the project id: `plan/`
   has no log sanitizer. If a registry test counts entries, raise its number by one and say so
   under Deviations. The worktree has no venv: the pre-commit hook uses the main clone's; to run
   pytest by hand, symlink it as the ground rules say. Never skip hooks.

2. **REST endpoints, store helper, repo matcher, audit.** New
   `apps/web-server/server/routes/project_plan_sources.py`; `services/project_paths.py`;
   `routes/project_authz.py`; `services/audit_service.py`; `main.py`; tests in
   `apps/web-server/tests/test_project_authz_routes.py` and new
   `apps/web-server/tests/test_project_plan_sources_store.py`.

   - `project_paths.py`, after `save_projects` (line 50): a locked read-modify-write helper.

     ```python
     def update_project(project_id: str, mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any] | None:
         """Change one project record under the registry lock; None when it does not exist."""
         path = get_projects_file()
         with locked_projects_file(path):
             projects = load_projects()
             if project_id not in projects:
                 return None
             mutate(projects[project_id])
             write_project_registry(path, projects)
             return projects[project_id]
     ```

     (`Callable` from `collections.abc`, next to the existing `Iterator` import.)

     And `save_projects` (line 46) keeps the key for every whole-registry writer:

     ```python
     def save_projects(projects: dict[str, dict[str, Any]]) -> None:
         """Save projects to disk."""
         projects_file = get_projects_file()
         with locked_projects_file(projects_file):
             # plan_sources belongs to update_project: a writer that read the registry
             # before a toggle must not write the old value back (#1124). An unreadable
             # registry raises here on purpose: saving over it would erase every disable.
             on_disk = load_projects()
             for project_id, record in projects.items():
                 current = (on_disk.get(project_id) or {}).get("plan_sources")
                 if current is None:
                     record.pop("plan_sources", None)
                 else:
                     record["plan_sources"] = current
             write_project_registry(projects_file, projects)
     ```
   - `project_authz.py:252-302` `require_repo_project_role`: move the nested `matches_project`
     and the `matches = [...]` line (302) into a module-level pure function placed just above it,
     unchanged in logic:

     ```python
     def projects_matching_repo(
         projects: dict[str, dict[str, Any]], repo: str | None, provider: str = "github"
     ) -> list[str]:
         """Ids of the registered projects whose repository is ``repo`` on ``provider``."""
         target = canonical_repo_ref(repo, provider) if repo else None
         if target is None:
             return []
         ...  # the body of matches_project, with `target`, `repo`, `provider` from the arguments
         return [pid for pid, project in projects.items() if matches_project(project)]
     ```

     `require_repo_project_role` keeps its own `target is None → 404` check and its registry
     `try/except`, then does `matches = projects_matching_repo(projects, repo, provider)`.
     Nothing after line 302 changes.
   - `audit_service.py`: next to `ACTION_PLAN_SESSION_DELETE` (line 70) add
     `ACTION_PLAN_SOURCE_UPDATE = "plan_source.update"`; next to `ACTION_MCP_PROJECT_CREATE`
     (line 85) add `ACTION_MCP_PLAN_SOURCE_UPDATE = "mcp.plan_source.update"`.
   - `project_plan_sources.py`: `router = APIRouter(prefix="/api/projects", tags=["Projects"])`.
     Reach the store through the module (`from server.services import project_paths`, then
     `project_paths.load_projects()` / `project_paths.update_project(...)`) so tests can patch it.
     Put the `sys.path` insert for `apps/backend` at the top exactly as
     `routes/plan_meta.py:13-15` does, before importing `plan.*`.
     - `_TOGGLEABLE = {"infra-adapter": "PFACTORY_ENRICH_ADAPTERS", "knowledge-connector": "PFACTORY_ENRICH_CONNECTORS"}`.
     - `_deployment_names(env_var) -> set[str]`: the comma-split, stripped, non-empty names of the
       variable (same parsing as `service.py:2175-2179`).
     - `_row(entry, overrides) -> dict`: `entry.model_dump()` plus `toggleable`,
       `deployment_enabled`, `project_enabled`, `enabled` per the shape above. The name is
       `entry.id.split(":", 1)[1]`; `project_enabled` is
       `(overrides.get(entry.id) or {}).get("enabled") is not False`.
     - `plan_sources_view(project_id) -> list[dict]`: 404 `Project not found` when the id is not
       in `project_paths.load_projects()`; else one `_row` per `load_registry().entries` with the
       project's `plan_sources` (a non-dict value counts as `{}`).
     - `set_plan_source(project_id, entry_id, enabled) -> dict`: `load_registry().get(entry_id)`
       is `None` → 404 `Unknown plan source`; kind not in `_TOGGLEABLE` → 422
       `This plan source cannot be switched per project`; then `project_paths.update_project`
       with a mutate that sets `plan_sources[entry_id] = {"enabled": False}` when disabling and
       pops the key when enabling (and removes an empty `plan_sources`); `None` back → 404
       `Project not found`; return `_row(entry, record.get("plan_sources") or {})`.
     - `class PlanSourceUpdate(BaseModel)`: `model_config = ConfigDict(extra="forbid")`,
       `enabled: StrictBool`.
     - `GET /{project_id}/plan-sources`, `dependencies=[Depends(require_project_access("viewer"))]`,
       parameters `project_id, request, db`: returns
       `{"can_edit": project_id in await visible_project_ids(getattr(request.state, "user", None), db, "admin"), "entries": plan_sources_view(project_id)}`
       (the same `can_edit` rule as `routes/projects.py:802`).
     - `PUT /{project_id}/plan-sources/{entry_id}`,
       `dependencies=[Depends(require_project_access("admin"))]`, parameters
       `project_id, entry_id, body: PlanSourceUpdate, request, db`: call `set_plan_source`, then
       `await log_audit_event(db, user_id=(user or {}).get("id"), org_id=<the project's "org_id" from the record>, ip=request.client.host if request.client else None, action=ACTION_PLAN_SOURCE_UPDATE, resource_type="project", resource_id=project_id, details={"entry_id": entry_id, "enabled": body.enabled})`
       and `await db.commit()` (the pattern at `routes/plan_pipeline.py:768-778`); return the row.
     - At module end, register the resolver:

       ```python
       def _resolve_plan_sources(
           project_id: str | None, repo: str | None, provider: str, org_id: str | None
       ) -> dict:
           projects = project_paths.load_projects()
           if project_id:
               ids = [project_id]
           else:
               # Same organization only: another org registering this repo must not
               # be able to switch sources off for sessions that are not its own.
               ids = [
                   pid
                   for pid in projects_matching_repo(projects, repo, provider)
                   if projects[pid].get("org_id") == org_id
               ]
           merged: dict = {}
           for pid in ids:
               sources = (projects.get(pid) or {}).get("plan_sources")
               if isinstance(sources, dict):
                   merged.update(sources)  # only {"enabled": False} is ever stored
           return merged


       import plan.service as _plan_service  # noqa: E402

       _plan_service.plan_source_resolver = _resolve_plan_sources
       ```

       Import the module, not `SERVICE`: reading `plan.service.SERVICE` builds the service.
   - `main.py`: in the import block that names `plan_meta as plan_meta_routes` (line 534) add
     `project_plan_sources as project_plan_sources_routes`, and after
     `app.include_router(plan_meta_routes.router)` (line 540) add
     `app.include_router(project_plan_sources_routes.router)`.
   - Tests, in `test_project_authz_routes.py` (it has the `matrix_env` fixture with users
     `owner-a`, `admin-a`, `member-a`, `viewer-a` on project `proj-a`, selected by the
     `X-Principal` header). In the fixture add
     `app.include_router(project_plan_sources_routes.router)` after line 497. `matrix_env` patches
     `project_paths.load_projects` with an in-memory dict, so in the new tests patch
     `project_paths.update_project` with a function that mutates that dict (take it from
     `project_paths.load_projects()` once, as `test_project_settings_redacted_for_viewer` at
     line 824 does) and returns the record. Cases:
     - GET as `viewer-a`: 200, `can_edit` false, an `infra:aws` entry with `toggleable` true; GET as
       `admin-a`: `can_edit` true. With `PFACTORY_ENRICH_ADAPTERS=aws` set, `infra:aws` has
       `deployment_enabled` true and `enabled` true; `infra:gcp` has `deployment_enabled` false.
     - PUT `infra:aws` `{"enabled": false}` as `admin-a`: 200, `project_enabled` false, `enabled`
       false; the record has `plan_sources == {"infra:aws": {"enabled": False}}`; a following GET
       agrees. PUT `{"enabled": true}`: the record has no `plan_sources` key.
     - PUT as `member-a`: 403. PUT `infra:nope`: 404. PUT `provider:aws`: 422.
       PUT with `{"enabled": false, "config": {"base_url": "x"}}` and with
       `{"enabled": false, "token": "x"}`: 422 and the record is unchanged. PUT `{"enabled": "no"}`: 422.
     - Audit: after the admin PUT, the committed row is read back from the database, not from a
       recorder: open a session with the fixture's own override
       (`client.app.dependency_overrides[get_db]` is an async generator function; drive it with
       `asyncio.run`) and `select(AuditLog)` where action is `plan_source.update`: exactly one row,
       `resource_type == "project"`, `resource_id == "proj-a"`, user `admin-a`, details holding
       `entry_id` and `enabled`. The refused calls (403, 404, 422) leave no such row.
     - Resolver: after the PUT,
       `plan.service.plan_source_resolver("proj-a", None, "github", "org-a")` returns the stored
       override; called with `(None, <proj-a's repo as the fixture registers it>, "github", "org-a")`
       it returns the same; with the same repo and `org_id="org-b"` or `None` it returns `{}`; an
       unknown project id and an unregistered repo give `{}`. Read how
       `_seed_workspace_and_projects` registers the repo and use that value.
     - Organization boundary: add to the registry a project of `org-b` that registers proj-a's
       repository and has `plan_sources = {"infra:aws": {"enabled": False}}`, while proj-a has no
       override: the resolver for `(None, <that repo>, "github", "org-a")` returns `{}`.
     - `projects_matching_repo`: for the fixture's registry it returns `["proj-a"]` for proj-a's
       repo and `[]` for `None` and for an unregistered repo. The existing repo-authorization tests
       in this file (`test_plan_intake_hides_foreign_and_unknown_repo_equally`,
       `test_from_issue_accepts_gitlab_repo_on_configured_host`, the clone and emit tests) must pass
       unchanged: they are the regression check for the extraction.
     - `test_project_plan_sources_store.py`, real file, no `matrix_env`: point
       `project_paths.get_projects_file` (monkeypatch) at `tmp_path / "projects.json"` holding
       `{"p": {"name": "p", "path": "/x"}}`.
       - `update_project("p", fn)` writes the change; an unknown id returns `None` and leaves the
         file byte-identical.
       - Interleaving, disable: `stale = load_projects()`; then `update_project` stores
         `plan_sources = {"infra:aws": {"enabled": False}}`; then `stale["p"]["name"] = "renamed"`
         and `save_projects(stale)`. On disk: the name is `renamed` and `plan_sources` is still the
         disable.
       - Interleaving, enable: start with the disable on disk; `stale = load_projects()`;
         `update_project` pops the key; `save_projects(stale)`. On disk: no `plan_sources`.
       - `save_projects` with a project that is new (not on disk) and with no file on disk still
         writes.
       - Unreadable registry: with a disable on disk, replace the file's content with `{not json`;
         `save_projects({...})` raises and the file is byte-identical afterwards.

   → verify by `apps/backend/.venv/bin/pytest apps/web-server/tests/test_project_authz_routes.py apps/web-server/tests/test_project_plan_sources_store.py apps/web-server/tests/test_project_repo.py apps/web-server/tests/test_ensure_tracked_project.py -q`
   (it includes `test_every_non_public_route_and_websocket_wires_project_authorization`, which
   fails if either new route lacks its guard)
   Deps: 1
   Traps: do not add the routes to `routes/projects.py` (other teams edit it) and do not add them
   to `PUBLIC_SYSTEM_ALLOWLIST`: they must pass the inventory test by their guard. The matcher
   extraction is a move, not a rewrite: `project_authz.py` is the authorization core, so change
   no condition in it and do not stamp `session.project_id` anywhere. `session.repo` may be bare
   (`owner/repo`) or provider-qualified (`gitlab:group/project`, `plan/repo_ref.py:80`);
   `canonical_repo_ref` already handles both, so pass it through untouched. The repo fallback
   compares `project["org_id"]` with `session.org_id`: a session without an org (created before
   #968 stamped it at intake) matches no project and runs deployment defaults. In local mode
   (`DISABLE_AUTH`) check once that the org `_ingest_org` stamps on a session equals the `org_id`
   `backfill_project_orgs` gives the project; if they differ, stop and report rather than
   loosening the comparison. `matrix_env` replaces
   `projects_routes.save_projects`, so the `save_projects` change is only exercised by the
   real-file test. `save_projects` mutates the records it is given (it always did serialize
   them); callers do not reuse them after saving. Never return or
   accept `config` values from a request: `extra="forbid"` is the control that keeps settings and
   secrets out. `log_audit_event` swallows its own errors; the caller still commits. `entry_id`
   holds a colon; it is one path segment, no converter needed. The resolver runs in a worker
   thread: keep it a plain synchronous file read, no `db`. The route-count assertion
   `project_scoped_count >= 150` only grows.

3. **MCP tools and proxy.** `apps/web-server/server/mcp_stdio/router.py`,
   `apps/backend/agents/tools_pkg/tools/plan_control.py`, `tests/test_mcp_plan_tools_use_http.py`,
   `tests/test_mcp_stdio_proxy.py`.

   - `router.py`, after `proxy_plan_categories` (line 685-687). Import `plan_sources_view` and
     `set_plan_source` and `PlanSourceUpdate` from `..routes.project_plan_sources`, and
     `ACTION_MCP_PLAN_SOURCE_UPDATE` in the existing `audit_service` import (line 80-97).

     ```python
     @router.get("/projects/{project_id}/plan-sources")
     async def proxy_plan_sources_list(
         project_id: str, key: _Read, db: Annotated[AsyncSession, Depends(get_db)]
     ) -> dict[str, Any]:
         await _authorize_key(key, project_id, db)
         return {"can_edit": False, "entries": plan_sources_view(project_id)}


     @router.put("/projects/{project_id}/plan-sources/{entry_id}")
     async def proxy_plan_source_set(
         project_id: str,
         entry_id: str,
         request: FastAPIRequest,
         db: Annotated[AsyncSession, Depends(get_db)],
         key=Depends(require_acw_scope(PROJECT_WRITE_SCOPE)),
     ) -> dict[str, Any]:
         await _authorize_key(key, project_id, db, "admin")
         body = PlanSourceUpdate(**await _read_json_body(request))
         row = set_plan_source(project_id, entry_id, body.enabled)
         await _audit_mcp_write(
             key, ACTION_MCP_PLAN_SOURCE_UPDATE, "project", project_id, request,
             {"entry_id": entry_id, "enabled": body.enabled},
         )
         return row
     ```

     `can_edit` is `False` on the proxy read on purpose: it describes the browser user, and an MCP
     caller learns its right from the write. The audit row here is written by
     `log_audit_event_bg` in its own session after the store write, fire-and-forget like every
     other MCP write. A `pydantic.ValidationError` from `PlanSourceUpdate`
     must become a 422: wrap it the way `proxy_plan_ingest_text` (line 690-705) wraps
     `IngestTextBody(**body)`.
   - `plan_control.py`, after `tools.append(plan_categories)` (line 248), two tools in the style of
     `plan_categories` and `plan_approve`:
     - `plan_sources_list`, required `project_id` →
       `http_client.request("GET", f"/api/projects/{args['project_id']}/plan-sources")`.
       Description: lists the infra adapters and knowledge connectors and whether each runs for
       this project.
     - `plan_source_set`, required `project_id`, `entry_id`, `enabled` (boolean) →
       `http_client.request("PUT", f"/api/projects/{args['project_id']}/plan-sources/{args['entry_id']}", json={"enabled": args["enabled"]})`.
       Description: switches one source off or on for a project; a project can only switch off
       what the deployment allows; needs the project admin role (a key with `project:write` and an
       admin-level scope such as `task:merge`).
   - `tests/test_mcp_plan_tools_use_http.py:105-123`: add both tools to the
     `test_every_tool_goes_over_http` table with their method and path.
   - `tests/test_mcp_stdio_proxy.py`, existing inventory tests (both pick routes by the substring
     `"/plan"`, which the new paths contain):
     - `test_every_plan_tool_has_a_proxy_route` (line 441): add
       `("GET", "/api/mcp-stdio/projects/{project_id}/plan-sources")` and
       `("PUT", "/api/mcp-stdio/projects/{project_id}/plan-sources/{entry_id}")` to the set.
     - `test_plan_writes_need_plan_write_and_reads_need_mcp_read` (line 458): the PUT path is
       gated by `project:write`, not `plan:write`. Make the expectation a mapping: the seven
       existing writes → `plan:write`, the new PUT path → `project:write`, everything else →
       `mcp:read`.
   - `tests/test_mcp_stdio_proxy.py`, behaviour of the two routes, through the real scope
     dependency and the real project-role check (seed users, an org and a project registry the way
     `apps/web-server/tests/test_project_authz_routes.py::matrix_env` does; that fixture already
     has minted-key principals with `api_key_id`, `org_id` and `scopes`). If that is simpler to do
     in `test_project_authz_routes.py`, put these cases there with the proxy router mounted:
     - a minted key of an org admin with scopes `project:write` + `task:merge`: PUT returns the
       row and the override is stored;
     - the same user with only `project:write`: 403 (ceiling `member`), nothing stored;
     - a key with only `mcp:read`: the PUT is refused by the scope dependency; the GET returns
       `entries` with `can_edit` false;
     - a key of another org: 404 or 403 exactly as the other proxies answer, nothing stored;
     - a body with `config` is a 422, nothing stored;
     - audit: for the successful PUT the real `log_audit_event_bg` runs against a fixture database
       (set up as `tests/audit/test_audit_bg_chain.py:21` does) and the committed row is read
       back: action `mcp.plan_source.update`, `resource_type="project"`, the project id, details
       holding `entry_id`, `enabled` and `mcp_key_id`. For a refused PUT there is no such row.

   → verify by `apps/backend/.venv/bin/pytest tests/test_mcp_plan_tools_use_http.py tests/test_mcp_stdio_proxy.py apps/web-server/tests/test_project_authz_routes.py -q`
   (`test_mcp_stdio_and_remote_tool_tables_enforce_project_authorization` checks that each proxy
   route calls a project guard and has a scoped-key dependency)
   Deps: 2
   Traps: `http_client.request` rewrites `/api/...` to `/api/mcp-stdio/...`
   (`tools_pkg/http_client.py:168`), so the tool paths are the REST paths and the proxy paths have
   no `/api` prefix inside the router. AuthMiddleware skips `/api/mcp-stdio/`, so the proxy must
   call `_authorize_key` itself; calling the REST handler functions would skip the role check.
   Do not use `_Read` for the write. Do not add a scope to `ALL_SCOPES`. A `_LegacyAdminKey`
   success case alone does not prove the role path: the minted-key cases above are the check. The remote MCP table
   (`mcp_remote_tools`) is not part of this change. Check that `http_client.request` passes `PUT`
   through (it takes the method as a string; `plan_approve` already sends `json=`).

4. **UI.** `apps/frontend-web/src/`: `shared/types/plan.ts`, `lib/planning-api.ts`,
   `components/planning/RegistryPanel.tsx`, `components/settings/sections/SectionRouter.tsx`,
   the three `shared/i18n/locales/*/settings.json`, new
   `components/planning/__tests__/RegistryPanel.test.tsx`, `__tests__/app-shell.test.tsx`.

   - `plan.ts:351` `RegistryEntry`: add optional `toggleable?: boolean`,
     `deployment_enabled?: boolean`, `project_enabled?: boolean`.
   - `planning-api.ts`, after `getRegistry` (line 343-347):
     `export interface ProjectPlanSourcesResponse { can_edit: boolean; entries: RegistryEntry[] }`,
     `getProjectPlanSources(projectId, options)` → GET
     `${API_BASE}/projects/${encodeURIComponent(projectId)}/plan-sources` through `_request`, and
     `setProjectPlanSource(projectId, entryId, enabled, options)` → PUT
     `…/plan-sources/${encodeURIComponent(entryId)}` with body `{ enabled }`, returning
     `RegistryEntry`. The file has `_request` (GET) and `_post` (line 89); add a `method`
     parameter to `_post` with default `'POST'` rather than a third helper. Add the two endpoints
     to the header comment list (line 13-16).
   - `RegistryPanel.tsx`: `Props` gains `projectId?: string`. In the effect, when `projectId` is
     set call `getProjectPlanSources(projectId, opts)` and keep `can_edit` in state; otherwise
     `getRegistry(opts)` as now; add `projectId` to the dependency list. In each row, when
     `projectId` is set and `entry.toggleable`:
     - `entry.deployment_enabled === false`: replace the enabled badge with a muted badge
       `t('projectSections.planSources.deploymentOff')`; when `canEdit`, also the `Switch`
       described next, unchecked and `disabled`.
     - otherwise, when `canEdit`: a `Switch` from `../ui/switch` (used the same way in
       `components/project-settings/GitHubIntegrationSection.tsx:85`) with
       `checked={entry.project_enabled !== false}`,
       `aria-label={t('projectSections.planSources.toggle', { name: entry.title })}`, disabled
       while its request runs; `onCheckedChange` calls `setProjectPlanSource`, replaces that entry
       in state with the returned row, and on failure shows the message in the panel's existing
       `role="alert"` style above the list without dropping the list.
     - when not `canEdit`: the badge as today (it shows `entry.enabled`).
     Use `useTranslation('settings')` for the new strings only; leave the existing literals.
   - `SectionRouter.tsx:170`: `<RegistryPanel />` becomes `<RegistryPanel projectId={project.id} />`.
     Nothing else in that file.
   - i18n, under `projectSections.planSources` in en (line 372), fr (line 372), pt-BR (line 288):
     `"toggle": "Use {{name}} for this project"`, `"deploymentOff": "Off for this deployment"`,
     `"saveFailed": "Could not save the change"`, with French and Brazilian Portuguese
     translations.
   - `RegistryPanel.test.tsx` (pass `fetchFn`; mock `react-i18next` as
     `components/planning/ReadinessPanel.test.tsx:18` does): without `projectId` it requests
     `/plan/meta/registry` and renders no switch; with `projectId` and `can_edit: true` a
     toggleable entry has a switch, clicking it sends `PUT …/projects/p1/plan-sources/infra%3Aaws`
     with `{"enabled":false}` and the switch ends unchecked; with `can_edit: false` there is no
     switch; a `deployment_enabled: false` entry shows the "off for this deployment" text and, for
     an admin, a switch that is present, unchecked and disabled (clicking it sends nothing); a
     non-toggleable entry has no switch.
   - `app-shell.test.tsx:228`: the fetch stub matches `/meta/registry`; the panel now requests
     `/projects/<id>/plan-sources` on that page. Make the same stub branch also match
     `/plan-sources` on an `/api/` URL and add `can_edit: false` to its JSON.

   → verify by `cd apps/frontend-web && npx vitest run src/components/planning/__tests__/RegistryPanel.test.tsx src/__tests__/app-shell.test.tsx && npm run typecheck && npm run lint`
   Deps: 2 (response shape only; the tests stub fetch)
   Traps: the page URL is `/p/:slug/settings/plan-sources`; match the API call by `/api/` or
   `/projects/`, not by `plan-sources` alone, in stubs. `encodeURIComponent` the entry id (it has
   a colon). The lint budget is `--max-warnings 3004`: add no warnings. All three locale files
   need the same keys (a parity test may exist; run the whole `npm test` once before the PR).
   `SectionRouter.tsx` is edited by other teams: one line only.

5. **Docs.** `openapi.yaml`, `guides/agent-handoff.md`.

   - `openapi.yaml`, next to `/api/plan/meta/registry` (line 209): add
     `/api/projects/{project_id}/plan-sources` (get) and
     `/api/projects/{project_id}/plan-sources/{entry_id}` (put) in the same short style, saying
     "project admin" on the put and listing 403, 404, 422.
   - `guides/agent-handoff.md:18-24`: add `plan_sources_list` and `plan_source_set` rows to the
     MCP tools table.

   → verify by `python3 scripts/validate-catalog.py` (the file still parses as OpenAPI 3.x) and,
   because that script checks no content,
   `grep -c "plan-sources" openapi.yaml` → 2 and
   `grep -c "plan_sources_list\|plan_source_set" guides/agent-handoff.md` → 2
   Deps: 2, 3
   Traps: none

## Post-merge

1. The PR author files two follow-up issues and links them in the PR: "Per-project plan-source
   settings need per-project credentials" (owner decision) and "Per-project toggles for templates
   and finding providers need their own enforcement point". The PR body says `Closes #1124` for the
   enable/disable outcome and names the first follow-up for the "edit settings" part.
2. No deploy step is owned by this plan. After the next release, an operator can confirm on a
   project with `PFACTORY_ENRICH_CONNECTORS` set: switch a connector off, process a plan, and see
   no knowledge items from it in the session's enrichment.

## Tests

- `apps/backend/.venv/bin/pytest tests/test_plan_source_overrides.py tests/test_knowledge_wiring.py tests/test_mcp_plan_tools_use_http.py tests/test_mcp_stdio_proxy.py apps/web-server/tests/test_project_authz_routes.py apps/web-server/tests/test_project_plan_sources_store.py -q` → all pass.
- `apps/backend/.venv/bin/pytest tests/ apps/web-server/tests/ -m "not slow" -q` (the CI lane) → no new failure.
- `cd apps/frontend-web && npm test && npm run typecheck && npm run lint` → pass.

## Rollback

Revert the PR. Stored `plan_sources` keys in `projects.json` are then ignored by every reader and
can stay. No migration to undo.

## Draft review

Codex plan review (`codex exec --sandbox read-only`, reviewer contract), two rounds on 2026-12-05.
Review output is advice; it approves nothing.

Round 1: NOT READY, 6 findings, all confirmed against the code and fixed in this plan (and in the
spec where the cause was there).

1. [blocker] Lookup by `session.project_id` alone misses sessions that carry only a repo
   (`routes/plan_pipeline.py:311`, `:379`). Fixed: the resolver also matches by repo
   (`projects_matching_repo`).
2. [blocker] Existing read-then-`save_projects` writers could write an old `plan_sources` back
   (`routes/projects.py:843`, `services/auto_fix_service.py:95`). Fixed: `save_projects` keeps the
   on-disk key; interleaving tests added.
3. [blocker] Two inventory tests in `tests/test_mcp_stdio_proxy.py` (`:441`, `:458`) select routes
   by `"/plan"` and would fail. Fixed: both updated in step 3; minted-key cases added.
4. [high] Audit checks could pass without a persisted row. Fixed: REST reads the committed row;
   the audit-failure rule is stated.
5. [high] Step 1 tests could pass without the invocation filter. Fixed: fake adapter and
   connector with the deployment flag on, call recorders, stale findings seeded, control project.
6. [medium] The spec asks for a disabled switch on deployment-off rows; the plan removed it.
   Fixed: the plan matches the spec.

Also corrected in round 1: "the legacy admin token can always write" was refuted
(`mcp_stdio/auth.py:125`; it needs `LEGACY_SHARED_TOKEN_FULL_ACCESS`), and step 5's check gained a
content grep because `scripts/validate-catalog.py` checks no content.

Round 2: NOT READY. Round-1 items 1, 2, 3, 5 and 6 were confirmed resolved. Three new blockers and
one open item, all confirmed and fixed here. No third round was run (the cap is two), so these
last four fixes have not been reviewed.

1. [blocker] The repo fallback merged overrides across organizations. Fixed: the fallback is
   limited to projects whose `org_id` equals the session's; boundary test added.
2. [blocker] `save_projects` treated an unreadable registry as empty and would erase disables.
   Fixed: it raises and writes nothing; test added.
3. [blocker] The wiring at `service.py:1927` could be left out with all tests green. Fixed: a test
   through `_detect_and_plan_type` with a repo-only session.
4. Round-1 item 4, MCP half: the audit row was only asserted through a recorder. Fixed: the real
   `log_audit_event_bg` against a fixture database, row read back.

## Deviations

- Step 1: the "drop stored findings of disabled sources" filter is a module function
  `_without_disabled_sources(enrichment, disabled)` in `service.py`, called from `_enrich`, not
  inline code. Inline it took `_enrich` to 13 branches and the lint ratchet (PLR0912, limit 12)
  refused the commit. Same logic, same place in the flow.

## Evidence

## Review triage
