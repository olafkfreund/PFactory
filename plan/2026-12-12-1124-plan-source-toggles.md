---
status: draft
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
  - apps/web-server/server/main.py # resolver wiring, if the service is built there
  - apps/web-server/server/routes/plan*.py # resolver wiring where the PlanService is built
  - apps/backend/plan/service.py
  - apps/backend/agents/tools_pkg/tools/plan_control.py
  - apps/web-server/tests/test_project_authz_routes.py
  - apps/web-server/tests/test_plan_sources.py # new
  - tests/test_plan_source_filter.py # new
  - tests/test_plan_control_sources.py # new
  - apps/frontend-web/src/components/planning/ProvidersPanel.tsx
  - apps/frontend-web/src/components/planning/__tests__/ProvidersPanel.test.tsx # new
  - apps/frontend-web/src/lib/planning-api.ts
  - apps/frontend-web/src/i18n/**  # new strings, if the panel uses i18n
dependencies: []
---

# Plan: per-project plan source toggles

PFactory, branch `feat/1124-plan-source-toggles`, base `dev`.
- Codex does steps 1-3 in one session.
- agy does step 4 in parallel.
- The manager does step 5.

## Decisions carried from the spec

- **Storage.** The project entry in `projects.json` gets the key `disabledPlanSources: {"adapters": [str], "connectors": [str]}`. A missing key means nothing is disabled. It is written only through `PATCH /api/projects/{project_id}/settings` (admin), and it is not written to `.pfactory/.env`.
- **Validation.** Names must be registered adapters or connectors (the set `GET /api/plan/meta/adapters` returns); otherwise 422. Store the lists de-duplicated and sorted.
- **Audit.** A change calls `log_audit_event` (`apps/web-server/server/services/audit_service.py:117`) with the actor, the project id, and the `before` and `after` lists. No other settings values go in the event, and no event is written when the lists are unchanged.
- **Processing.**
  - The plan service takes an injectable resolver `disabled_sources_for(project_id: str) -> tuple[set[str], set[str]]`; the default returns empty sets.
  - The web server wires it to `load_projects()` (`apps/web-server/server/services/project_paths.py:37`).
  - The service resolves once per process from `session.project_id`, before `_enrich()` (`apps/backend/plan/service.py:2258`), then removes disabled names from the env-chosen adapter and connector lists.
  - The narrowing runs only that way: a disabled name never adds anything.
  - A session without `project_id` is unchanged.
  - If the resolver raises, log a warning and use empty sets.
  - Earlier enrichment findings of a source that is now disabled are kept, not re-run.
- **Read API.**
  - `GET /api/plan/meta/adapters` without a parameter keeps today's response.
  - With `?project_id=X` it adds `enabled: {"adapters": [...], "connectors": [...]}` (the env lists) and `disabled: {...}` (the project's lists).
  - That form requires viewer access to X through `require_project_access("viewer")`, applied to the request only when `project_id` is given.
- **MCP.**
  - `plan_sources_get(project_id)` calls the meta route with `project_id`.
  - `plan_sources_set(project_id, disabled_adapters, disabled_connectors)` calls the settings PATCH through `http_client`, like `plan_emit` (`plan_control.py:296`), so the server applies authz.
- **UI.**
  - `ProvidersPanel` shows each source as "on", "off for this project" or "not enabled in this deployment".
  - Admins get toggles for the enabled ones and a Save that calls the PATCH.
  - Others see the state read-only.
  - A note says changes apply from the next processing.

**API contract** (fixed here so step 4 can run in parallel):
- `GET /api/plan/meta/adapters?project_id=X` → `{"infra_adapters": [...], "knowledge_connectors": [...], "enabled": {"adapters": [...], "connectors": [...]}, "disabled": {"adapters": [...], "connectors": [...]}}`.
- `PATCH /api/projects/X/settings` with body `{"disabledPlanSources": {"adapters": [...], "connectors": [...]}}` → 200 with the saved settings, 403 for a non-admin, 422 for an unknown name.
- The panel learns admin rights from the existing project role the frontend already has. If none is available, it shows the toggles, and a 403 on save shows "Only project admins can change plan sources".

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Admin turns a deployment-enabled source off for one project; the next processing for that project skips it; other projects unaffected | tests/test_plan_source_filter.py two-project test; PATCH persistence test | pre-merge |
| O2 Plan sources shows per project what the deployment enables and what the project turned off | meta route test with project_id; ProvidersPanel component test of the three states | pre-merge |
| O3 Non-admin gets 403; each change is audited with actor, project, before and after | authz matrix row; audit payload test | pre-merge |
| O4 The same read and change through the PFactory MCP server | tests/test_plan_control_sources.py get, set, and server-refused set | pre-merge |

## Steps

1. Settings write. Add `disabledPlanSources` to `ProjectSettingsUpdate` and persist it in the route (`apps/web-server/server/routes/projects.py:969`). Put the validation, the persistence helper and the audit call in a new `apps/web-server/server/services/plan_sources.py`, and call it from the route.
   Tests in `apps/web-server/tests/test_plan_sources.py`:
   - admin PATCH persists sorted, de-duplicated lists;
   - an unknown name gives 422 and nothing is saved;
   - the audit event has exactly the actor, project, before and after;
   - no event is written when nothing changed.
   Also add a member 403 row for the field to `test_contract_matrix_roles_and_scope_ceiling` (`apps/web-server/tests/test_project_authz_routes.py:555`).
   Red first for the persistence test.
   → verify by `pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py`, all green.
   Deps: none
   Traps:
   - Do not write the key to `.pfactory/.env`.
   - The settings dict passed to the audit event must contain only this field.

2. Processing filter. Add the resolver to the plan service constructor (`apps/backend/plan/service.py:733`, keyword-only, default returns empty sets). Apply it before `_enrich()` as decided. Wire the web server's PlanService construction to a resolver in `plan_sources.py` that reads `load_projects()`.
   Tests in `tests/test_plan_source_filter.py`, with `PFACTORY_ENRICH_ADAPTERS=kubernetes,aws` and fake adapters registered:
   - project A, which disables `kubernetes`, runs only `aws`;
   - project B runs both;
   - no `project_id` runs both;
   - a raising resolver runs both and logs a warning;
   - a disabled connector is skipped the same way.
   Red first for the A case.
   → verify by `pytest -q tests/test_plan_source_filter.py tests/test_enrich*.py`, all green.
   Deps: none (the storage key is fixed above)
   Traps: the cloud-relevance gate stays as it is; the project filter is applied on top of it.

3. Read API and MCP.
   - Add `project_id` to `GET /api/plan/meta/adapters` as decided, checking viewer access only when it is given. Update the existing authz route table entry at `apps/web-server/tests/test_project_authz_routes.py:139` if it needs the new form.
   - Add `plan_sources_get` and `plan_sources_set` to `apps/backend/agents/tools_pkg/tools/plan_control.py`, after `plan_categories`, in the `plan_emit` style, with the same error handling.
   Tests:
   - in `apps/web-server/tests/test_plan_sources.py`, the meta route with and without `project_id`, and a viewer-less 403;
   - `tests/test_plan_control_sources.py` covers both tools with a mocked `http_client`, including an HTTP 403 surfaced as an error.
   → verify by `pytest -q apps/web-server/tests/test_plan_sources.py tests/test_plan_control_sources.py`, all green.
   Deps: 1

4. Frontend. In `apps/frontend-web/src/lib/planning-api.ts`, `getAdapters(projectId?)` passes `project_id`, and a new `setDisabledPlanSources(projectId, lists)` calls the PATCH. `ProvidersPanel.tsx` renders the three states, admin toggles, Save, and the next-processing note, per the API contract above. Component test `ProvidersPanel.test.tsx` covers:
   - the three states render;
   - Save sends the right body;
   - a 403 shows the admin message.
   → verify by `cd apps/frontend-web && npx vitest run src/components/planning/__tests__/ProvidersPanel.test.tsx && npx tsc --noEmit -p .`, all green.
   Deps: none (works against the contract)
   Traps: follow the panel's existing i18n and styling; no new dependency.

5. Whole-change check and PR notes. Run `## Tests` plus ruff and the ratchet on the changed Python files.
   → verify by all commands green.
   Deps: 1-4

## Post-merge

1. Open a PFactory follow-up issue: editing provider settings (URLs, credentials) with secrets kept outside the UI.
2. Release and deploy PFactory, then toggle one source off in a test project and confirm the next processed plan's enrichment has no entry for it.

## Tests

```bash
pytest -q apps/web-server/tests/test_plan_sources.py apps/web-server/tests/test_project_authz_routes.py tests/test_plan_source_filter.py tests/test_plan_control_sources.py tests/test_enrich*.py
cd apps/frontend-web && npx vitest run src/components/planning && npx tsc --noEmit -p .
```

## Rollback

Revert the merge. Saved `disabledPlanSources` keys are then ignored, which is today's behaviour.

## Deviations

None yet.

## Evidence

## Review triage
