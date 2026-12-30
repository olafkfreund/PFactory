---
status: approved
issue: 1251
spec: spec/2026-12-23-1251-route-guard-registry.md
tiers:
  1: "heavy — the authorization module gets the guard registry"
  2: "heavy — the test that enforces route authorization, and the declarations it reads"
  3: "light — changelog line"
reviewers:
  - codex (plan)  # check the allowlist reasons and declarations against the code
  - codex (diff)  # a second provider reads the authorization diff
files:
  - intent/2026-12-23-1251-route-guard-registry.md
  - spec/2026-12-23-1251-route-guard-registry.md
  - plan/2026-12-23-1251-route-guard-registry.md
  - CHANGELOG.md
  - apps/web-server/server/mcp_stdio/router.py
  - apps/web-server/server/pty/access.py
  - apps/web-server/server/rmux/bridge.py
  - apps/web-server/server/routes/execution.py
  - apps/web-server/server/routes/files.py
  - apps/web-server/server/routes/gdpr.py
  - apps/web-server/server/routes/git.py
  - apps/web-server/server/routes/github.py
  - apps/web-server/server/routes/pfactory_tasks.py
  - apps/web-server/server/routes/plan_meta.py
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/routes/project_authz.py
  - apps/web-server/server/routes/projects.py
  - apps/web-server/server/routes/settings.py
  - apps/web-server/server/routes/tasks.py
  - apps/web-server/server/routes/terminal.py
  - apps/web-server/server/websockets/events.py
  - apps/web-server/server/websockets/logs.py
  - apps/web-server/server/websockets/progress.py
  - apps/web-server/server/websockets/task_access.py
  - apps/web-server/server/websockets/terminal.py
  - apps/web-server/tests/test_project_authz_routes.py
dependencies: []
---

# Plan: route authorization test with a guard registry (#1251)

The route test can pass a route whose project or task nothing authorizes: its guard list is hand
written, a project dependency counts on a task route, any guard reached by any call counts, and a
listed route stays listed after it gets a guard. Guards now register themselves (AIFactory#2183's
names), a route needs a fitting dependency or a checked `@guarded_by`, and every exempt route has a
reason. Who may do what does not change: no dependency is added to or removed from any route.

Line numbers are those of `dev` at ca87b6af. Paths without a root are under
`apps/web-server/server/`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a new unguarded route fails the test | walk test; remove one declaration and it fails | pre-merge |
| O2 guard dependencies fit the route and declarations are real | detection test and idle-declaration check | pre-merge |
| O3 every exempt route has a reason, none has or runs a guard | allowlist hygiene and undeclared-guard asserts | pre-merge |
| O4 who may do what is unchanged | web-server tests and three refusal tests | pre-merge |

## Steps

1. `routes/project_authz.py` (and the guard definitions below): add the registry.
   - After `logger` (about line 30): `_PROJECT_GUARDS`, `ENDPOINT_GUARDS`,
     `project_guard(obj, path_params=())`, `project_guard_for(*params)`,
     `dependency_guard_params(obj)` (empty for a class), `is_project_guard`, `guarded_by(*guards)`
     (`ValueError` for none or unregistered). Export the public ones in `__all__`.
   - `@project_guard` in this file: `is_deployment_admin`:79, `require_deployment_admin`:124,
     `require_project_role`:208, `visible_project_ids`:273, `require_path_project_role`:302,
     `require_repo_project_role`:310, `authorize_project_for_user`:501, `authorize_project`:555,
     `authorize_plan_session`:725, `plan_session_filter`:763, `authorize_plan_ingest`:790, and the
     classes `BodyProjectAccessChecker`:577 and `PlanAccessChecker`:600.
     `project_guard_for`: `ProjectAccessChecker`:546 (`project_id`),
     `CamelProjectAccessChecker`:565 (`projectId`), `TaskAccessChecker`:591 (`task_id`).
   - Elsewhere: `routes/pfactory_tasks.py` `SpecAccessChecker`:137 (`project_guard_for("spec_id")`);
     `pty/access.py` `may_use`:40; `websockets/task_access.py` `TaskSocketAccess`:58 and
     `AllTaskSocketAccess`:129; `websockets/events.py` `_org_lookup_ok`:475.
   - Test first, in `apps/web-server/tests/test_project_authz_routes.py`:
     `test_guarded_by_rejects_unregistered_guards` (no argument and a plain function both raise
     `ValueError`; `require_deployment_admin` is registered). Red before: `AttributeError`.
   - Check: that test passes.
   Deps: none. Traps: no run-time change; `_T` needs `TypeVar` added to the `typing` import; import
   as `server.routes.project_authz` in websocket modules, not relatively. Skills: none.
2. The same test file and the handlers: replace the hand-written rules.
   - Also mount the remote MCP router in the walk (`app.include_router(mcp_remote_router)`).
   - Test first: `test_route_guard_detection_needs_a_guard_for_the_route` (replaces
     `test_route_guard_detection_ignores_source_text`:305, keeps its cases). A project dependency
     on `/tasks/{task_id}`, a constructor-only dependency, a scope-only dependency and a reference
     without a call are unguarded; a `require_deployment_admin` dependency guards
     `/tasks/{task_id}`. It also shows that a handler calling
     `require_project_role` without a declaration gives a non-empty `_runs_a_guard`, and that a
     built but never checked `PlanAccessChecker` does not count. Red before: the project guard on
     the task route is credited.
   - Replace `PUBLIC_SYSTEM_ALLOWLIST`:52, `ACTUAL_GUARDS`:250, `_calls_guard` and
     `_route_has_project_guard`:295 with the helpers below. Add the three refusal tests: a
     `viewer` with a `project:write` `acw_` key gets 403 on `POST /api/tasks`,
     `POST /api/projects` and `POST /api/mcp-stdio/projects` (their only fitting guard reads the
     raw request; use the `matrix_env` fixture).
   - `_dependency_guard(route, *, admin=True)`: walk `route.dependant`. With `admin`, a
     `require_deployment_admin` dependency counts on any route. A project guard counts when it
     authorizes a path parameter of the route (one of `project_id`, `projectId`, `task_id`,
     `spec_id` if the route has one); on a route with no path parameter, when it names a query or
     body field.
   - `_route_is_guarded`: `_dependency_guard(route)` or the handler is in `ENDPOINT_GUARDS`.
   - `_needs_dependency`: a REST route with a project, task or spec path parameter and no
     `_dependency_guard`. Such a route must be in `_IN_HANDLER_PARAM_ROUTES`.
   - `_runs(route, guard)`: a class guard is a dependency of the route, or the handler reaches a
     call of its check method on an instance (`connect` for the two socket classes, `check` for the
     rest); a function guard is one the handler reaches a call to. Follow calls into `server`
     functions by AST and `LOAD_GLOBAL`.
   - `_runs_a_guard(route)`: the names of the guards in `project_authz._PROJECT_GUARDS` for which
     `_runs` is true. The walk fails when a route with no `ENDPOINT_GUARDS` entry and no
     `_dependency_guard(route, admin=False)` has a non-empty result.
   - The walk also fails when a declared guard is not `_runs` for its route (idle declaration).
     Keep the existing asserts on the guarded WebSocket paths, require at least 200 guarded routes,
     and use `_route_is_guarded` in the mcp-stdio table test.
   - Walk every method in `route.methods` (do not drop `HEAD` or `OPTIONS`), and `WS` for
     WebSocket routes.
   - `_IN_HANDLER_PARAM_ROUTES`: the eleven `/api/mcp-stdio/.../{project_id|task_id}` routes and
     `POST /api/tasks/{spec_id}/agent-console/detach`.
   - `NON_PROJECT_ROUTES`, built from `_NON_PROJECT_GROUPS` (reason: routes). The walk also fails
     on a stale entry, a listed route that is guarded, an entry with a project, task or spec
     parameter, or one in two groups. There is no `KNOWN_UNGUARDED` set. On ca87b6af the groups are:
     - "public or pre-login: served without a session": `GET /.well-known/agent-skills/index.json`; `POST /api/auth/login`; `POST /api/auth/logout`; `GET /api/auth/oidc/callback`; `GET /api/auth/oidc/enabled`; `GET /api/auth/oidc/login`; `POST /api/auth/oidc/logout`; `POST /api/auth/oidc/refresh`; `POST /api/auth/refresh`; `POST /api/auth/register`; `GET /api/drain`; `GET /api/health`; `POST /api/logs/frontend`; `GET /api/ready`; `GET /metrics`
     - "plan MCP transport: mcp_rpc checks the PFACTORY_MCP_SECRET bearer; a service principal by design (#977)": `POST /mcp`
     - "caller's own account: rows are selected by the authenticated user's id": `GET /api/auth/me`; `GET /api/docs-targets`; `POST /api/docs-targets`; `DELETE /api/docs-targets/{target_id}`; `GET /api/docs-targets/{target_id}`; `PUT /api/docs-targets/{target_id}`; `GET /api/email/accounts`; `DELETE /api/email/accounts/{account_id}`; `GET /api/email/auth/gmail/start`; `GET /api/email/auth/outlook/start`; `POST /api/email/test/{account_id}`; `GET /api/keys`; `POST /api/keys`; `DELETE /api/keys/{key_id}`; `GET /api/llm-endpoints`; `POST /api/llm-endpoints`; `DELETE /api/llm-endpoints/{endpoint_id}`; `GET /api/llm-endpoints/{endpoint_id}`; `PUT /api/llm-endpoints/{endpoint_id}`; `GET /api/notifications`; `POST /api/notifications/read-all`; `GET /api/notifications/unread-count`; `POST /api/notifications/{notification_id}/read`
     - "gmail_oauth_callback consumes one-time state to identify the initiating user": `GET /api/email/auth/gmail/callback`
     - "outlook_oauth_callback consumes one-time state to identify the initiating user": `GET /api/email/auth/outlook/callback`
     - "org-scoped: uses the caller's org memberships or an org role; no project named": `GET /api/audit/export`; `GET /api/git-credentials`; `POST /api/git-credentials`; `DELETE /api/git-credentials/{cred_id}`; `GET /api/orgs`; `POST /api/orgs`; `DELETE /api/orgs/{org_id}`; `GET /api/orgs/{org_id}`; `PUT /api/orgs/{org_id}`; `GET /api/orgs/{org_id}/audit`; `GET /api/orgs/{org_id}/members`; `POST /api/orgs/{org_id}/members/invite`; `DELETE /api/orgs/{org_id}/members/{user_id}`; `PUT /api/orgs/{org_id}/members/{user_id}`; `GET /api/test-credentials`; `POST /api/test-credentials`; `DELETE /api/test-credentials/{cred_id}`
     - "returns a fixed body and reads nothing": `GET /api/memory/databases`; `POST /api/memory/test-connection`; `POST /api/memory/test-graphiti`; `POST /api/memory/validate-api-key`; `GET /api/settings/source-env`; `GET /api/settings/source-token-check`; `GET /api/updates/source/check`; `GET /api/updates/source/version`
     - "static catalog or feature flags; reads no stored row": `GET /api/capabilities`; `GET /api/mcp-stdio/plan/meta/categories`; `GET /api/plan/meta/categories`; `GET /api/plan/meta/providers`; `GET /api/plan/meta/registry`; `GET /api/plan/meta/templates`; `GET /api/skills/categories`; `GET /api/skills/list`; `GET /api/skills/search`; `GET /api/skills/suggest`; `GET /api/skills/{category}/{skill_name}`
     - "stateless parser: returns the parsed upload or text and stores nothing": `POST /api/plan/ingest`; `POST /api/plan/ingest-text`
     - "deployment settings and provider accounts: one store per deployment; names no project": `GET /api/email/credentials-status`; `GET /api/settings/auto-switch`; `GET /api/settings/claude-credentials-exist`; `GET /api/settings/tab-state`
     - "server host tools and runtimes: describes the server host; names no project": `GET /api/claude-code/version`; `GET /api/github/cli/check`; `GET /api/github/copilot/config`; `GET /api/github/models`; `GET /api/github/token`; `GET /api/ollama/installed`; `GET /api/provider-runtimes`
     - "deployment memory backend: reports its config or probes values given in the request": `GET /api/memory/infrastructure`
     - "deployment-wide cloud and visual-inspection run stores; names no project": `GET /api/cloud/assessment`; `GET /api/cloud/assessments`; `GET /api/cloud/assessments/{assessment_id}`; `GET /api/cloud/assessments/{assessment_id}/download/{kind}`; `GET /api/visual-inspections`; `GET /api/visual-inspections/{run_id}`; `GET /api/visual-inspections/{run_id}/download/{kind}`
     - "MCP transport: authenticates the acw key; authorization is per tool call": `POST /api/mcp-remote/messages/`; `GET /api/mcp-remote/sse`
   - For a route added after ca87b6af, add an entry only after reading its handler. If it has no
     check at all and is not plainly one of the reasons above, stop and tell the manager, and write
     nothing about it in the repository.
   - Add `@guarded_by(...)` directly above each handler (under the route decorator):
     - `mcp_stdio/router.py`
       - `visible_project_ids`: proxy_list_projects:238, proxy_get_running_tasks:273
       - `visible_project_ids, authorize_project_for_user, authorize_project`: proxy_list_tasks:251
       - `authorize_project_for_user, authorize_project`: proxy_get_task:288, proxy_get_task_status:300,
         proxy_get_task_logs:312, proxy_get_worktree_diff:325, proxy_create_and_run_task:379,
         proxy_start_task:405, proxy_stop_task:427, proxy_recover_task:448, proxy_approve_plan:470,
         proxy_create_pr:497, proxy_merge_worktree:522
       - `PlanAccessChecker`: proxy_add_project:342. Also add `PlanAccessChecker` to the decorators of
         proxy_list_plan_sessions, proxy_get_plan_session, proxy_plan_audit_pack,
         proxy_plan_ingest_text, proxy_plan_ingest_upload, proxy_plan_ingest_approved,
         proxy_plan_process, proxy_plan_approve, proxy_plan_reject and proxy_plan_emit_contract
         (listed below; one decorator per handler)
       - `visible_project_ids, plan_session_filter`: proxy_list_plan_sessions:652
       - `require_project_role, authorize_plan_session`: proxy_get_plan_session:663,
         proxy_plan_audit_pack:677, proxy_plan_process:883, proxy_plan_approve:899, proxy_plan_reject:930
       - `require_project_role, require_repo_project_role, authorize_plan_session`: proxy_plan_emit_contract:961
       - `require_project_role`: proxy_plan_adapters:698
       - `authorize_project`: proxy_set_plan_sources:714
       - `require_repo_project_role, authorize_plan_ingest`: proxy_plan_ingest_text:727, proxy_plan_ingest_upload:840
       - `require_repo_project_role`: proxy_plan_ingest_approved:758
     - `routes/plan_pipeline.py`
       - `visible_project_ids, plan_session_filter`: list_sessions:294
       - `require_repo_project_role, authorize_plan_ingest`: ingest_text:335, ingest_upload:536
       - `require_project_role, require_repo_project_role, authorize_plan_ingest`: ingest_from_issue:380
       - `require_project_role, authorize_plan_session`: get_session:574, audit_pack:600, process:686,
         apply_suggestions:771, re_gate:807, approve:833, approve_access:885, waive:916, reject:945,
         discard:970, delete_session:1016, poll_stage:1247
       - `require_project_role, require_repo_project_role, authorize_plan_session`: emit:1110, emit_contract:1164
     - `routes/terminal.py`
       - `may_use`: list_terminals:208, get_sessions:324, get_terminal:588, close_terminal:595,
         resize_terminal:607, save_terminal_buffer:619, check_terminal_alive:730
       - `authorize_project_for_user, may_use`: create_terminal:222
       - `require_project_role, may_use`: restore_session:342, invoke_claude_in_terminal:739,
         resume_claude_in_terminal:747
       - `require_project_role`: restore_sessions_from_date:350
       - `authorize_project_for_user`: clear_terminal_sessions:358, list_terminal_worktrees:469,
         create_terminal_worktree:489, remove_terminal_worktree:529
     - `routes/github.py`
       - `require_repo_project_role`: dispatch_to_copilot:439, find_copilot_pr:480, plan_review_pr:522,
         get_github_branches:1106
       - `require_path_project_role`: detect_github_repo:1090, add_git_remote:1143, get_fork_info:2308
       - `require_project_role`: auto_detect_github:773, persist_github_token:1029
     - `routes/git.py`
       - `require_path_project_role`: get_git_branches:49, get_current_git_branch:64,
         detect_main_branch:78, check_git_status:99
       - `require_project_role, PlanAccessChecker`: initialize_git:138
     - `routes/files.py`
       - `visible_project_ids`: discover_projects:158
       - `require_project_role, visible_project_ids`: list_directory_direct:259
       - `require_project_role`: read_file_direct:326, serve_project_file:459
     - `routes/projects.py`: list_projects:440 and scan_for_projects:496 `visible_project_ids`;
       add_project:644 `PlanAccessChecker`
     - `routes/tasks.py`: list_tasks:1114 `visible_project_ids`; create_task:1209
       `BodyProjectAccessChecker, require_project_role`; `require_path_project_role`:
       open_worktree_in_ide:4506, open_worktree_in_terminal:4565
     - `routes/execution.py`: get_running_tasks:113 `visible_project_ids`
     - `routes/pfactory_tasks.py`: list_tasks:238 `visible_project_ids`; websocket_logs:481
       `require_project_role, visible_project_ids`
     - `routes/plan_meta.py`: adapters:80 `require_project_role`
     - `routes/settings.py`: get_app_settings:423 `is_deployment_admin`
     - `routes/gdpr.py`: trigger_gdpr_erasure:41 `is_deployment_admin`
     - `rmux/bridge.py`: attach, detach:225 and agent_console_ws:278 `authorize_project`
     - `websockets/events.py`: events_websocket:491 `_org_lookup_ok`
     - `websockets/logs.py`: task_logs_websocket:21 `TaskSocketAccess`; all_logs_websocket:88 `AllTaskSocketAccess`
     - `websockets/progress.py`: task_progress_websocket:21 `TaskSocketAccess`;
       all_progress_websocket:102 `AllTaskSocketAccess`
     - `websockets/terminal.py`: terminal_websocket:51 `may_use`
   - Check: the whole test file passes; delete one declaration and the walk test fails.
   Deps: 1. Traps: no route's dependencies change; if a route added after ca87b6af is reported,
   declare the guard its handler calls. Skills: none.
3. `CHANGELOG.md`, under `## Unreleased`, add `### Bug Fixes`: the route authorization test reads a
   guard registry and fails a new unguarded route (#1251); no change to who may do what.
   Check: `grep -n '#1251' CHANGELOG.md` prints one line (nothing before).
   Deps: 2. Traps: none. Skills: none.

## Tests

With a temporary HOME, from the repo root:
`python -m pytest apps/web-server/tests/test_project_authz_routes.py -o pythonpath=apps/backend`.
Expected: all pass. A throwaway copy of ca87b6af with the route rules, list and declarations above
passed this file (29 tests, 100 exempt routes). Also run the test files of any handler module that fails to import.

CI runs `pytest tests/ apps/web-server/tests/` and a blocking `scripts/ratchet_lint.py` (ruff and
`mypy --strict`). Both must pass on the PR.

## Rollback

Revert the merge commit. No data, schema or behaviour change.

## Deviations

- Step 2: the refusal tests also check the reply text "Requires member role on project". Two of the
  handlers answer 403 again further down, so the status alone does not prove that the guard ran.
- Step 2: the call walk does not see a guard called only inside a nested function (a comment in the
  test says so). No handler does this today; a probe that also read nested functions gave the same
  result.
- Step 2, after the diff review: the call walk also follows `module.guard(...)`, does not count a
  coroutine that nothing awaits, and looks for unguarded handlers per route, not per method and path.
- Manager, from the review of the same change in TFactory (#1875): `dependency_guard_params` credits the exact registered class, not a subclass that may override the check, and the walk names every mount and plain route it cannot look into.

## Evidence

Run on 2026-12-30 against dev at ca87b6af, with a temporary HOME.

- 1 red: `pytest apps/web-server/tests/test_project_authz_routes.py -o pythonpath=apps/backend` → 1 failed (`test_guarded_by_rejects_unregistered_guards`: `AttributeError`, no `guarded_by`), 26 passed
- 1: `pytest apps/web-server/tests/test_project_authz_routes.py -o pythonpath=apps/backend` → 27 passed (registry and declarations in place, old route rules still used)
- 2 red: the new detection test with the old rule as `_route_is_guarded` → `Credited without a guard for the route: ['/tasks/{task_id}']`
- 2: `pytest apps/web-server/tests/test_project_authz_routes.py -o pythonpath=apps/backend` → 30 passed
- 3 red: `grep -n '#1251' CHANGELOG.md` → no line (the changelog of ca87b6af has no such entry)
- 3: `grep -n '#1251' CHANGELOG.md` → one line
- O1: the walk test with one declaration removed (`trigger_gdpr_erasure`, then plan meta `adapters`) → fails, names the route
- O2: `test_route_guard_detection_needs_a_guard_for_the_route` → passed; `adapters` declared with a guard it never calls → the walk fails with "A declared guard is never run"
- O3: the walk test's list checks → passed (100 exempt routes under 14 reasons); `attach` without its declaration → the walk fails with "Handlers run a guard they do not declare"
- O4: a syntax-tree comparison of the 21 changed server files with ca87b6af, leaving out imports, the registry and its decorators → all the same
- O4: the three refusal tests → passed; with the plan guard taken off `POST /api/projects`, then off `POST /api/mcp-stdio/projects`, that route's refusal test fails
- lint: `ruff check` and `mypy --strict` counts per changed file, called as `scripts/ratchet_lint.py` does, before and after → no file gained one; `ruff format --check` → 22 files already formatted
- 2 red, after the diff review: the detection test with a never-awaited and a `module.guard(...)` handler → failed (`assert not ['PlanAccessChecker', 'require_project_role']`)
- 2, after the diff review: `pytest apps/web-server/tests/test_project_authz_routes.py -o pythonpath=apps/backend` → 30 passed
- O1: an unguarded second handler for `GET /api/projects` → the walk fails, names the route
- O2: `await` removed from `access.connect()` in `task_logs_websocket` → the walk fails with "A declared guard is never run"
- O4: the body guard taken off `POST /api/tasks` → its refusal test and the walk fail
- not run here: the full web-server test suite (CI runs it on the PR)
- after the manager's two additions, red: the test file with the old `project_authz.py` → 1 failed: a subclass that checks nothing was credited
- after them: the test file → all passed

## Review triage

- codex-plan r1: 8 findings
- codex-plan r1 F1 admin dependency called stricter than any project role; attach undeclared => fixed (`plan/2026-12-23-1251-route-guard-registry.md`)
- codex-plan r1 F2 mcp-stdio handlers that run PlanAccessChecker did not all declare it => fixed (`plan/2026-12-23-1251-route-guard-registry.md`)
- codex-plan r1 F3 a listed handler could start running a guard unseen => fixed (`plan/2026-12-23-1251-route-guard-registry.md`)
- codex-plan r1 F4 guard fit is not checked on WebSocket and in-handler routes => fixed (`intent/2026-12-23-1251-route-guard-registry.md`)
- codex-plan r1 F5 an in-handler is_deployment_admin declaration does not prove enforcement => rejected: behaviour tests exist in `tests/test_private_settings_access.py`
- codex-plan r1 F6 the walk dropped HEAD and OPTIONS => fixed (`plan/2026-12-23-1251-route-guard-registry.md`)
- codex-plan r1 F7 the plan named a local patch path => fixed (`plan/2026-12-23-1251-route-guard-registry.md`)
- codex-plan r1 F8 line numbers, declarations and route counts hold => rejected: confirmation only, no change asked
- codex-diff r1: 4 findings
- codex-diff r1 F1 [blocker] a guard call that is never awaited was credited => fixed (this change)
- codex-diff r1 F2 a guard called through its module on an exempt route was not seen => fixed (this change)
- codex-diff r1 F3 an unguarded handler was hidden by a guarded one with the same method and path => fixed (this change)
- codex-diff r1 F4 the `POST /api/tasks` refusal test did not tell the body guard from the handler's own check => fixed (this change)
