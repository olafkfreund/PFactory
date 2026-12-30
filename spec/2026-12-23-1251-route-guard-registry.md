---
status: approved
issue: 1251
intent: intent/2026-12-23-1251-route-guard-registry.md
---

# Spec: guard registry for the route authorization test

## Design

Decided by the manager on the owner's pre-approval.

- `routes/project_authz.py` gets AIFactory's registry: `project_guard`, `project_guard_for`,
  `dependency_guard_params`, `is_project_guard`, `guarded_by`, `ENDPOINT_GUARDS`. Plain dicts.
  Nothing reads them on a request.
- Each guard registers where it is defined, `require_deployment_admin` and `is_deployment_admin`
  included. Checker classes name the path parameter they authorize (`project_id`, `projectId`,
  `task_id`, `spec_id`). `BodyProjectAccessChecker` and `PlanAccessChecker` read the raw request
  and name none.
- A route is guarded by a dependency that fits its path parameters, or by `@guarded_by` on the
  handler. The test checks each declared guard: it is a dependency of the route, or the handler
  reaches a call to it.
- A `require_deployment_admin` dependency counts on every route. It is a deployment-level gate, not
  a project check. Those routes need no list entry, and removing the dependency fails the test.
  AIFactory lists them instead.
- A handler with no fitting project dependency that runs a registered guard must declare one. This
  covers listed routes and admin-only routes that also check the project in the handler (for
  example agent-console attach).
- A REST route with a project, task or spec path parameter needs a dependency. The routes that
  authorize inside the handler today (the `mcp_stdio` ones and agent-console detach) are listed
  by name.
- `NON_PROJECT_ROUTES`: each entry sits under one reason. A listed route that is guarded, or whose
  handler runs a guard, fails.

## Alternatives rejected

- Keep the automatic call walk as the credit: nothing states which guard a route relies on.
- Add guard dependencies to the in-handler routes: it changes run-time order and replies.
- Keep admin-only routes on the list, as AIFactory does: longer, and it does not notice a removed
  dependency.
- A `KNOWN_UNGUARDED` set (in the earlier draft): every route in it has a check on today's `dev`,
  so it would be empty.
- A new test file, as in AIFactory: the existing file already holds the walk and its fixtures.

## Risks

- Not every guard a declared handler calls must be declared; only the listed ones are checked.
- A declaration is checked for "the handler can reach this call", not "on every branch", "with the
  right argument" or "the result is used". The role matrix tests cover behaviour.
- Fit between guard and path parameter is checked for dependencies only. On WebSocket routes and
  the listed in-handler routes a declared project guard would also satisfy a task route.
- Importing a handler with a wrong name in `guarded_by` raises at start. The test imports every
  router, so CI catches it.

## Verification

- O1: the walk test; removing one declaration makes it fail.
- O2: `test_route_guard_detection_needs_a_guard_for_the_route`; the walk test's idle-declaration check.
- O3: the allowlist hygiene and undeclared-guard asserts in the walk test.
- O4: the source diff adds decorators, imports and the registry only; the web-server tests; three
  refusal tests.
