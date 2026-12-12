---
status: approved
issue: 1124
intent: intent/2026-12-12-1124-plan-source-toggles.md
---

# Spec: per-project plan source toggles

## Design

1. **Storage.** The project entry in `projects.json` gains `disabledPlanSources: {"adapters": [...], "connectors": [...]}`. It is written through the existing admin-only `PATCH /api/projects/{project_id}/settings` (`apps/web-server/server/routes/projects.py:969`). That route already mirrors settings into `projects.json` (`:1037-1068`). It is not written to `.pfactory/.env`. A missing key means nothing is disabled, so no migration is needed.
2. **Validation.** `ProjectSettingsUpdate` gains an optional `disabledPlanSources` field. Each name must be a registered adapter or connector, the same set `GET /api/plan/meta/adapters` returns; unknown names give 422. Lists are de-duplicated and sorted.
3. **Audit.** A change to `disabledPlanSources` calls `log_audit_event` (`apps/web-server/server/services/audit_service.py:117`). The event carries the actor, the project id and the before and after lists, and no other settings values.
4. **Plan processing.**
   - The plan service gets an injectable resolver, `disabled_sources_for(project_id) -> (set[str], set[str])`. The default returns empty sets.
   - The web server wires it to `load_projects()` (`apps/web-server/server/services/project_paths.py:37`).
   - The service resolves once from the session before `_enrich()` and removes disabled names from the env-chosen `PFACTORY_ENRICH_ADAPTERS` and `PFACTORY_ENRICH_CONNECTORS` lists (`apps/backend/plan/service.py:2280-2350`). A project can only narrow those lists.
   - A session without `project_id` is unchanged.
   - Because this lives in the service, it covers every caller: the HTTP route, `agent_api` and the internal reprocess paths.
5. **Read API.**
   - `GET /api/plan/meta/adapters` keeps its response.
   - With `?project_id=`, it also returns `enabled` (the deployment's env lists) and `disabled` (this project's lists). That form requires viewer access to the project, through the same `require_project_access` dependency the project routes use.
6. **UI.**
   - `ProvidersPanel` (`apps/frontend-web/src/components/planning/ProvidersPanel.tsx`) shows each source with its state: "on", "off for this project" or "not enabled in this deployment".
   - Project admins get a toggle on the sources the deployment enables. Saving calls the settings PATCH.
   - Non-admins see the state read-only.
   - The API client lives in `apps/frontend-web/src/lib/planning-api.ts`.
7. **MCP.** Two tools next to `plan_categories` in `apps/backend/agents/tools_pkg/tools/plan_control.py`: `plan_sources_get(project_id)` and `plan_sources_set(project_id, disabled_adapters, disabled_connectors)`. They use the same validation, storage and audit functions. `plan_sources_set` applies the same project-admin check that other project-scoped MCP writes in PFactory use. If none exists, it refuses unless the caller holds a project-admin grant through the existing MCP auth path. The plan names the exact check.

## Alternatives rejected

- **Store in `.pfactory/.env`.** The backend reads that file only for MCP keys. The cluster may not have the checkout, and the env file is meant for runtime settings, not for policy.
- **The unused `Project.settings_json` DB column.** Nothing reads or writes it today. Starting to use it means a second source of truth next to `projects.json`.
- **Let projects enable sources the deployment has not enabled.** Probes need operator-held credentials, so a project could start probes the operator did not plan for.
- **Edit provider settings (URLs, tokens) in this change.** Secrets would pass through the UI. Split into a follow-up issue.
- **Pass the disabled sets in from the HTTP process route.** That misses `agent_api` and the internal reprocess callers.

## Risks

- A reprocess of an old plan after a source is disabled drops that source's earlier findings. `_enrich` replaces snapshots only for the names it runs, so the old findings would stay. The design keeps old findings and does not re-run the disabled source. The UI says the setting applies to the next processing.
- If `projects.json` cannot be read during processing, the resolver returns empty sets. That keeps today's behaviour, and a warning is logged.

## Verification

- O1: a backend test where project A disables `kubernetes` and B does not. Processing a cloud-relevant plan for each with `PFACTORY_ENRICH_ADAPTERS=kubernetes,aws` runs only `aws` for A and both for B. A route test confirms that the PATCH persists the setting.
- O2: a meta route test with `?project_id=` returns `enabled` and `disabled`, and a frontend test renders the three states.
- O3: the authz matrix gets a member 403 case on the new field, and the audit test checks the event payload.
- O4: MCP tool tests for get and set, including a refusal for a non-admin.
