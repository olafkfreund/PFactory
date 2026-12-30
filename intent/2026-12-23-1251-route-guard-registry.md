---
status: approved
issue: 1251
author: olafkfreund
---

# Intent: the route authorization test uses a guard registry

Port of AIFactory#2183 (merged as AIFactory#2362).

## Problem

`apps/web-server/tests/test_project_authz_routes.py` can pass a route although nothing proves
its project or task is authorized (checked on `dev` at ca87b6af):

- its guard list (`ACTUAL_GUARDS`, line 250) is written by hand in the test; no guard registers itself;
- a project dependency counts on any route, also on a `/tasks/{task_id}` route (tried: the test's
  own `_route_has_project_guard` returns True);
- any guard reached through any call counts, with nothing stated on the handler;
- the allowlist has one comment per block and no reason that the test checks;
- a listed route stays listed after it gets a guard, so removing that guard again goes unseen.

## Proposed outcome

- **O1.** A new REST or WebSocket route with no registered guard and no listed reason fails the test.
- **O2.** A guard dependency counts only when it fits the route, and a declared guard is one the handler runs.
- **O3.** Every exempt route has a reason, and a route that has or runs a guard cannot stay on the list.
- **O4.** Who may do what does not change.

## Affected users and systems

PFactory web server developers. No user and no deployment sees a change.

## Constraints

No run-time change in authorization. Reuse the AIFactory names.

## Open questions

None.
