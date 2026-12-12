---
status: approved
issue: 1124
spec: spec/2026-12-12-1124-plan-source-toggles.md
coders:
  1: codex # heavy (authz and audit on a settings write); owner asked for Codex and agy teams in parallel
  2: codex # same session as step 1; sequential with it
  3: codex # same session; needs step 1's storage and validation
  4: agy # independent: frontend only, against the API contract fixed in this plan; runs in parallel with steps 1-3
tiers:
  1: "heavy — admin-only settings write with validation and audit"
  2: "standard — filter in the enrichment step behind an injected resolver, with regression tests"
  3: "standard — read route option and two MCP wrappers over existing HTTP routes"
  4: "standard — one panel and its API client, with a component test"
  5: "light — runs the suites and writes PR notes"
reviewers:
  - codex (plan) # default plan reviewer; step 1 is heavy
  - claude (diff) # Codex and agy implement, so Claude reviews the diff
files:
  - plan/2026-12-12-1124-plan-source-toggles.md
  - apps/web-server/server/routes/projects.py
  - apps/web-server/server/routes/plan_meta.py
  - apps/web-server/server/services/plan_sources.py # new: validation, storage, audit, resolver
  - apps/web-server/server/main.py # resolver wiring onto the SERVICE singleton at startup
  - apps/web-server/server/mcp_stdio/router.py # MCP proxy routes for the two tools
  - apps/backend/plan/enrich/sources.py # new: one registration step and the known-source sets
  - apps/backend/plan/service.py
  - apps/backend/agents/tools_pkg/tools/plan_control.py
  - apps/web-server/tests/test_project_authz_routes.py
  - apps/web-server/tests/test_plan_sources.py # new
  - tests/test_plan_source_filter.py # new
  - tests/test_plan_control_sources.py # new
  - apps/frontend-web/src/components/planning/ProvidersPanel.tsx
  - apps/frontend-web/src/components/planning/__tests__/ProvidersPanel.test.tsx # new
  - apps/frontend-web/src/lib/planning-api.ts
  - apps/frontend-web/src/lib/__tests__/planning-api.test.ts
  - apps/frontend-web/src/components/settings/sections/SectionRouter.tsx # passes the project id
  - apps/frontend-web/src/shared/i18n/locales/en/settings.json
  - apps/frontend-web/src/shared/i18n/locales/fr/settings.json
  - apps/frontend-web/src/shared/i18n/locales/pt-BR/settings.json
  - tests/test_plan_mcp_proxy_sources.py # new, if proxy tests do not fit test_plan_sources.py
  - tests/test_mcp_stdio_proxy.py # route and scope inventory must list the two new proxy routes
dependencies: []
---

# Plan: per-project plan source toggles

PFactory, branch `feat/1124-plan-source-toggles`, base `dev`.
- Codex does steps 1-3 in one session.
- agy does step 4 in parallel, against the contract below.
- The manager does step 5.
- Revised after plan review r1 (10 findings, see `## Review triage`).

## Decisions carried from the spec

- **Known sources.** A new `apps/backend/plan/enrich/sources.py` holds the registration step for all built-in sources:
  - `register_builtin_sources()` imports every adapter module (kubernetes, openshift, azure, aws, gcp) and every connector module (git_markdown, backstage, confluence, gitbook, notion, best_practices), each in try/except as today;
  - `known_sources() -> tuple[list[str], list[str]]` returns the adapters and connectors after registration.
  - `GET /api/plan/meta/adapters`, the settings validation and `_enrich` all use them, so `best-practices` is listed, accepted and filtered consistently (review F7).
- **Storage.**
  - The key is `projects.json` → `projects[project_id]["settings"]["disabledPlanSources"] = {"adapters": [...], "connectors": [...]}`, both lists sorted and de-duplicated. A missing key means nothing is disabled.
  - The key is never written to `.pfactory/.env`.
  - A PATCH whose only field is `disabledPlanSources` takes a registry-only path. It does not read, create or write the checkout's `.pfactory/` (review F5).
- **Validation.** Names must be in `known_sources()`; an unknown name gives 422 and saves nothing.
- **PATCH response.** Unchanged: `{"success": true, "message": ...}`. The frontend refetches the scoped GET after a save (review F6).
- **Audit** (review F4).
  - The handler binds the principal that the existing `require_project_access("admin")` checker returns, plus a `get_db` session.
  - A change calls `log_audit_event` (`apps/web-server/server/services/audit_service.py:117`) with the actor (the user id, or `apikey:<key id>` for a key without a user), the project id, and the `before` and `after` lists. It then commits the session.
  - No event is written when the lists are unchanged.
  - No other settings values go into the event.
- **Processing** (review F2).
  - `PlanService` gains `set_disabled_sources_resolver(fn)`, where `fn(project_id) -> tuple[set[str], set[str]]`. With no resolver, nothing is disabled.
  - The web server sets it on the existing `plan.service.SERVICE` singleton at startup, in `apps/web-server/server/main.py` next to `attach_stores_after_migrations` (`:263-267`). No route constructs or replaces the service.
  - The resolver in `apps/web-server/server/services/plan_sources.py` reads `load_projects()` (`apps/web-server/server/services/project_paths.py:37`).
  - `process` resolves once from `session.project_id` before the `_enrich` call (`apps/backend/plan/service.py:2037`), and `_enrich` removes the disabled names from the env-chosen lists.
  - The narrowing runs only that way: disabling never adds a source.
  - A session without `project_id` is unchanged.
  - If the resolver raises, it logs a warning and nothing is disabled.
  - Earlier findings of a source that is now disabled are kept.
- **Read API** (review F3, F8).
  - `GET /api/plan/meta/adapters` without parameters keeps today's response.
  - With `?project_id=X`, the handler calls `authorize_project(user, X, db, "viewer")` (`project_authz.py:489`) only when the parameter is given. It is not a dependency, so the plain GET never answers 422.
  - The scoped response adds `enabled`, `disabled` and `can_edit`. `can_edit` is true when an admin-level check for X passes.
  - An outsider or an unknown project gets 404, matching the matrix at `test_project_authz_routes.py:558-573`.
- **MCP** (review F1).
  - `http_client` rewrites `/api/...` to `/api/mcp-stdio/...`, so `apps/web-server/server/mcp_stdio/router.py` gains two proxy routes:
    - `GET /plan/meta/adapters`: `_Read` scope, plus `authorize_project(principal, project_id, db, "viewer")` when `project_id` is given;
    - `PATCH /projects/{project_id}/plan-sources`: `_PlanWrite` scope, plus `authorize_project(principal, project_id, db, "admin")`. It accepts only `{"disabledPlanSources": ...}` and calls the same service function as the REST route, with the same audit.
  - `plan_sources_get(project_id)` and `plan_sources_set(project_id, disabled_adapters, disabled_connectors)` in `plan_control.py` call those routes in the `plan_emit` style.
- **UI** (review F3, F9, F10).
  - `SectionRouter.tsx:176` passes `projectId={project.id}` to `ProvidersPanel`.
  - The panel calls `getAdapters({ fetchFn, projectId })`, keeping the options-object signature.
  - It shows each source as "on", "off for this project" or "not enabled in this deployment".
  - When `can_edit` is true, it shows toggles for the enabled sources, Save (via `setDisabledPlanSources`), and the note that changes apply from the next processing. When it is false, everything is read-only with no toggles.
  - It refetches when `projectId` changes and after a save.
  - All new strings use translation keys in `shared/i18n/locales/{en,fr,pt-BR}/settings.json`.

**API contract** (fixed here so step 4 can run in parallel):
- `GET /api/plan/meta/adapters?project_id=X` → 200 `{"infra_adapters": [...], "knowledge_connectors": [...], "enabled": {"adapters": [...], "connectors": [...]}, "disabled": {"adapters": [...], "connectors": [...]}, "can_edit": bool}`. An outsider or unknown project gets 404.
- `PATCH /api/projects/X/settings` with body `{"disabledPlanSources": {"adapters": [...], "connectors": [...]}}` → 200 `{"success": true, "message": "..."}`. A member gets 403, and an unknown name gets 422.
- `getAdapters(options: FetchOptions & { projectId?: string })`; `setDisabledPlanSources(projectId, {adapters, connectors}, options?)`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Admin turns a deployment-enabled source off for one project; the next processing for that project skips it; other projects unaffected | tests/test_plan_source_filter.py: PATCH through the REST route, then process through the wired SERVICE for A and B, including best-practices on a cold registry | pre-merge |
| O2 Plan sources shows per project what the deployment enables and what the project turned off | scoped meta route test with best-practices listed; ProvidersPanel tests for admin, read-only viewer and project switch | pre-merge |
| O3 Non-admin gets 403; each change is audited with actor, project, before and after | member 403 and outsider 404 rows; audit row read from a fresh session | pre-merge |
| O4 The same read and change through the PFactory MCP server | proxy route tests through the rewritten URLs with an authorized key and a denied write; tool tests | pre-merge |

## Steps

1. Known sources and the settings write. Create `apps/backend/plan/enrich/sources.py` as decided, and use it in `plan_meta.py`'s adapters handler. In `apps/web-server/server/services/plan_sources.py`, add validation, the registry-only save and the audit call. Extend `ProjectSettingsUpdate` and the PATCH route (`projects.py:969`): bind the principal and `get_db`, take the registry-only path for a sources-only body, and keep the response shape.
   Tests in `apps/web-server/tests/test_plan_sources.py`:
   - admin PATCH persists sorted, de-duplicated lists under `settings.disabledPlanSources`;
   - a sources-only PATCH works with no checkout directory present;
   - an unknown name gives 422 and saves nothing;
   - `best-practices` is accepted on a fresh registry;
   - the audit row read from a fresh session has exactly the actor, project, before and after; an API-key actor is `apikey:<id>`;
   - no row is written when nothing changed.
   Add a member 403 case for the field to the matrix (`test_project_authz_routes.py:555`). Red first for the persistence test.
   → verify by `pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py`, all green.
   Deps: none
   Traps: the audit event holds only this field; a body with env-backed fields keeps today's `.env` behaviour.

2. Processing filter on the singleton. Add `set_disabled_sources_resolver` to `PlanService`. Apply it in `process` before the `_enrich` call (`service.py:2037`), and make `_enrich` take the disabled sets and use `register_builtin_sources()`. Wire the resolver onto `SERVICE` in `main.py` startup.
   Tests in `tests/test_plan_source_filter.py`, with `PFACTORY_ENRICH_ADAPTERS=kubernetes,aws`, `PFACTORY_ENRICH_CONNECTORS=best-practices` and fakes registered:
   - (a) through the wired production resolver: PATCH project A to disable `kubernetes` and `best-practices`, then process a cloud-relevant plan for A and for B. A runs only `aws`; B runs all three.
   - (b) no `project_id` runs all;
   - (c) a raising resolver runs all and logs a warning.
   Red first for (a).
   → verify by `pytest -q tests/test_plan_source_filter.py tests/test_enrich*.py`, all green.
   Deps: 1
   Traps: the cloud-relevance gate stays as it is, with the project filter applied on top.

3. Read API and MCP.
   - Add the scoped GET (`enabled`, `disabled`, `can_edit`) with in-handler authorization when `project_id` is given.
   - Add the two proxy routes in `mcp_stdio/router.py` and the two tools in `plan_control.py` after `plan_categories`.
   Tests:
   - plain GET unchanged;
   - scoped GET for a viewer has `can_edit: false`, and for an admin `true`;
   - an outsider and an unknown project get 404;
   - proxy GET and PATCH through the rewritten `/api/mcp-stdio/...` URLs with an authorized key, a viewer key's PATCH refused, and an audit row written;
   - tool tests with a mocked `http_client`, including an HTTP 403 surfaced as an error.
   → verify by `pytest -q apps/web-server/tests/test_plan_sources.py tests/test_plan_control_sources.py tests/test_plan_mcp_proxy_sources.py`, all green.
   Deps: 1

4. Frontend.
   - `planning-api.ts`: `getAdapters` accepts `projectId` in its options and adds `?project_id=`; add `setDisabledPlanSources`.
   - Extend `lib/__tests__/planning-api.test.ts` for the scoped and unscoped URLs and the PATCH body.
   - `ProvidersPanel.tsx` takes `projectId`; `SectionRouter.tsx:176` passes it.
   - Render per the UI decisions, with i18n keys in all three locales.
   - `components/planning/__tests__/ProvidersPanel.test.tsx` covers: three states; admin toggles and Save body, with a refetch after save; a read-only viewer sees no toggles; changing `projectId` refetches.
   → verify by `cd apps/frontend-web && npx vitest run src/components/planning src/lib/__tests__/planning-api.test.ts && npx tsc --noEmit -p .`, all green.
   Deps: none (works against the contract)
   Traps: no new dependency; the existing `getAdapters({ fetchFn })` callers keep working.

5. Whole-change check and PR notes. Run `## Tests` plus ruff and the ratchet on the changed Python files.
   → verify by all commands green.
   Deps: 1-4

## Post-merge

1. Open a PFactory follow-up issue: editing provider settings (URLs, credentials) with secrets kept outside the UI.
2. Release and deploy PFactory, then turn one source off in a test project and confirm that the next processed plan's enrichment has no entry for it.

## Tests

```bash
pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py tests/test_plan_source_filter.py tests/test_plan_control_sources.py tests/test_plan_mcp_proxy_sources.py tests/test_enrich*.py
cd apps/frontend-web && npx vitest run src/components/planning src/lib/__tests__/planning-api.test.ts && npx tsc --noEmit -p .
```

## Rollback

Revert the merge. Saved `disabledPlanSources` keys are then ignored, which is today's behaviour.

## Deviations

- Verification for steps 1–3 also used the ratchet's comparisons on the working-tree files. Its normal discovery checks the committed range, which excludes these unstaged implementation edits.

- CI: `tests/test_mcp_stdio_proxy.py` keeps an inventory of every plan proxy route and its scope. The two new routes are added to it: `GET /plan/meta/adapters` as a read gated by `mcp:read`, and `PATCH /projects/{project_id}/plan-sources` as a write gated by `plan:write`. The file was added to `files:` and the plan re-approved.

## Evidence

- 1 red: `pytest -q apps/web-server/tests/test_plan_sources.py -k sources_persist` → 2 failed. The admin PATCH returned 200 but the registry lookup raised KeyError for disabledPlanSources. The initial service-key fixture also returned 403 with its member-level project:write scope.
- 1: `pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py` → 32 passed. Includes an admin-scoped service key, a committed audit row, no-op and mixed PATCHes, and cold registration of best-practices.
- 2 red: `pytest -q tests/test_plan_source_filter.py -k test_project_filter` → 1 failed. Project A ran kubernetes, aws and best-practices after its PATCH. The test expected only aws.
- 2: `pytest -q tests/test_plan_source_filter.py tests/test_enrich*.py` → 9 passed, including singleton startup wiring, project isolation, unbound sessions and registry failure.
- 3: `pytest -q apps/web-server/tests/test_plan_sources.py tests/test_plan_control_sources.py tests/test_plan_mcp_proxy_sources.py` → 8 passed, including unscoped and scoped reads, MCP scopes, project roles, audit and tool-level HTTP 403 reporting.
- 3: `ruff format --check $(git ls-files -mo --exclude-standard | rg '\.py$')` → 13 files already formatted.
- 3: `ruff check $(git ls-files -mo --exclude-standard | rg '\.py$')` → 211 findings. The same files at origin/dev have 225. All six new Python files are clean.
- 3: `PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → no changed Python files in the committed range.
- 3: Working-tree comparison against origin/dev using the ratchet helpers → no per-file Ruff or mypy regression in the ten changed Python files under the requested packages.
- O1: tests/test_plan_source_filter.py
- O3: apps/web-server/tests/test_plan_sources.py
- O4: tests/test_plan_mcp_proxy_sources.py

- 4: 8d2974c7
- 4: `npx vitest run src/components/planning src/lib/__tests__/planning-api.test.ts` → 11 files, 106 passed (manager rerun)
- 4: `npx tsc --noEmit -p .` → 0 errors
- 5: `pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py tests/test_plan_source_filter.py tests/test_plan_control_sources.py tests/test_plan_mcp_proxy_sources.py tests/test_enrich*.py` → 43 passed
- 5: `scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → ratchet PASSED, no new violations
- O2: apps/frontend-web/src/components/planning/__tests__/ProvidersPanel.test.tsx

- 1 red: `pytest -q apps/web-server/tests/test_plan_sources.py -k 'general_settings or missing_actor or can_edit_with_auth_disabled or lock_before_registry_read'` → 4 failed. F1 returned disabledPlanSources in general settings. F2 changed the registry before failing attribution. F3 reported can_edit false for a caller permitted to PATCH. F4 allowed a second exclusive lock at the registry read.
- 1: `pytest -q apps/web-server/tests/test_plan_sources.py -k 'general_settings or missing_actor or can_edit_with_auth_disabled or lock_before_registry_read'` → 4 passed.
- 4 red: `npx vitest run src/components/planning/__tests__/ProvidersPanel.test.tsx src/lib/__tests__/planning-api.test.ts` → 2 failed, 23 passed. F5 returned “422 OK” for a validation error list. F6 sent stale gcp and confluence entries.
- 4: `npx vitest run src/components/planning src/lib/__tests__/planning-api.test.ts && npx tsc --noEmit -p .` → 108 tests passed in 11 files, TypeScript exited 0.
- 5: `env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/python -m pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py tests/test_plan_source_filter.py tests/test_plan_control_sources.py tests/test_plan_mcp_proxy_sources.py tests/test_enrich*.py` → 47 passed, 1 deprecation warning.
- 5: `ruff format --check $(git diff --name-only origin/dev -- '*.py')` → 13 files already formatted.
- 5: `ruff check --statistics $(git diff --name-only origin/dev -- '*.py')` → 209 findings across the PR. The four Python files touched in r1 have the same findings by rule and message as their committed versions (90 total).

- 3 red: `pytest -q apps/web-server/tests/test_plan_sources.py -k scoped_read_does_not_audit_denial` → 1 failed. The successful viewer-a GET recorded one gate.rejected event for the admin role.
- 3: `env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/python -m pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py tests/test_plan_source_filter.py tests/test_plan_control_sources.py tests/test_plan_mcp_proxy_sources.py tests/test_enrich*.py` → 48 passed, 1 deprecation warning. Viewer and admin reads return their expected edit capability without recording a denial.

## Review triage

- codex-plan r1: 10 findings
- codex-plan r1 F1 [blocker] the MCP tools hit /api/mcp-stdio/ routes that do not exist => fixed (MCP decision and step 3 proxy routes with authz tests)
- codex-plan r1 F2 [blocker] no route constructs PlanService; the resolver must go on the SERVICE singleton, with an end-to-end test => fixed (Processing decision, step 2 test a)
- codex-plan r1 F3 [blocker] the panel has no project id or edit capability => fixed (can_edit in the scoped GET, SectionRouter passes projectId)
- codex-plan r1 F4 the audit actor and the session commit are unbound => fixed (Audit decision; fresh-session row test)
- codex-plan r1 F5 a sources-only PATCH still writes the checkout .env => fixed (registry-only path and its test)
- codex-plan r1 F6 returning saved settings would leak gitToken => fixed (response unchanged, frontend refetches)
- codex-plan r1 F7 best-practices is not registered for listing or validation => fixed (plan/enrich/sources.py)
- codex-plan r1 F8 a query guard as a dependency makes the plain GET 422, and outsiders get 404 => fixed (in-handler authorize_project; 404 tests)
- codex-plan r1 F9 getAdapters takes an options object => fixed (projectId added to the options)
- codex-plan r1 F10 locale files are outside the files list => fixed (three settings.json files listed; i18n keys required)

- claude-diff r1: 6 findings
- claude-diff r1 F1 general project responses exposed disabledPlanSources to stale page saves => fixed (apps/web-server/server/routes/projects.py)
- claude-diff r1 F2 source changes could precede audit attribution => fixed (apps/web-server/server/services/plan_sources.py)
- claude-diff r1 F3 scoped can_edit used a different rule from the PATCH gate => fixed (apps/web-server/server/routes/plan_meta.py)
- claude-diff r1 F4 checkout settings read the registry before taking the writer lock => fixed (apps/web-server/server/routes/projects.py)
- claude-diff r1 F5 PATCH errors lost FastAPI validation messages => fixed (apps/frontend-web/src/lib/planning-api.ts)
- claude-diff r1 F6 panel saves retained deployment-disabled sources => fixed (apps/frontend-web/src/components/planning/ProvidersPanel.tsx)

- claude-diff r2: 1 findings
- claude-diff r2 F1 scoped reads recorded a false admin gate rejection when computing can_edit => fixed (apps/web-server/server/routes/plan_meta.py)
- claude-diff r3: 0 findings
