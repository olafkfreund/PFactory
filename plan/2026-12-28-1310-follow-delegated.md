---
status: approved
issue: 1310
spec: spec/2026-12-28-1310-follow-delegated.md
author: olafkfreund
tiers:
  1: "standard - hub copy of two provider files, checked by the drift gate and tests"
  2: "heavy - money and concurrency: a wrong 'declined' can cost a second paid run"
  3: "standard - a background loop and one setting, with tests"
  4: "light - changelog and one setting row"
reviewers:
  - agy (plan)  # when a task may be declined
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-28-1310-follow-delegated.md
  - spec/2026-12-28-1310-follow-delegated.md
  - plan/2026-12-28-1310-follow-delegated.md
  - apps/backend/runners/github/providers/github_provider.py
  - apps/backend/runners/github/providers/http_github_provider.py
  - .github/workflows/factory-github-drift.yml
  - apps/web-server/server/services/delegation_tracker.py
  - apps/web-server/server/background/delegation_follow.py
  - apps/web-server/server/main.py
  - apps/web-server/server/config.py
  - apps/web-server/.env.example
  - tests/test_delegation_follow.py
  - tests/test_projects_json_lock.py
  - docs/dev/environment-reference.md
  - tests/test_hub_client_copy.py
  - CHANGELOG.md
dependencies: []
---

# Plan: delegated tasks are followed without an open page (#1310)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

A delegated task is followed only while a page is open and Auto-Fix is on.

## Proposed outcome

As in the intent, O1 to O6.

## Design

As in the spec: a lifespan loop under the Auto-Fix round lock; transitions through `_store`
(claim and unchanged item); every pull request state; no decline on an incomplete answer;
events after the writes; one interval setting.

## Done when

| Outcome | Proven by (`tests/test_delegation_follow.py`) | When |
|---|---|---|
| O1 followed with no page, nothing started | `test_follows_with_auto_fix_off_and_starts_nothing` | pre-merge |
| O2 one at a time | `test_two_rounds_ask_and_announce_once`, `test_a_project_in_a_round_elsewhere_is_left_alone`, `test_the_page_round_waits_while_the_server_looks`, `test_a_task_being_handed_over_is_not_declined` | pre-merge |
| O3 a failure stays with its project | `test_a_failing_project_does_not_stop_the_others`, `test_the_loop_survives_a_failed_round` | pre-merge |
| O4 delivered is never declined | `test_a_delivered_pull_request_is_never_declined`, `test_another_issues_or_an_earlier_pull_request_does_not_count`, `test_an_open_pull_request_wins_over_a_closed_one`, `test_a_token_project_reads_every_state_over_rest` | pre-merge |
| O5 no decline on an incomplete answer | `test_nothing_is_declined_on_a_list_that_was_cut_off`, `test_a_provider_error_keeps_the_items_as_they_are` | pre-merge |
| O6 one setting, stops with the server | `test_the_server_runs_the_follower_and_stops_it` | pre-merge |

## Steps

1. Copy the two provider files from the hub and move `HUB_SHA` → verify by the drift gate in CI.
   Deps: none
   Traps: byte for byte; no local edit, `gitlab_provider.py` included.
   Skills: none
2. Tests first, then the tracker: states, authors, `#N`, age, incomplete answers, events after
   writes → verify by the new file and the delegation tests.
   Deps: 1
   Traps: red line: `declined` only after a complete answer from the provider; every transition
   goes through `_store`; no `await` between writes; nothing starts an agent, a build or a run.
   Skills: none
3. The loop, the setting and the lifespan → verify by the loop and lifespan tests.
   Deps: 2
   Traps: never create a missing project folder; cancel the task at shutdown.
   Skills: none
4. `CHANGELOG.md` and the environment reference → verify by `git diff`.
   Deps: 3
   Traps: use the first "Unreleased" heading.
   Skills: none

## Tests

`tests/test_delegation_follow.py`, then every `tests/` and `apps/web-server/tests` file that
names a changed module. `ruff format` and `ruff check`.

## Rollback

`APP_DELEGATION_FOLLOW_INTERVAL_MINUTES=0` stops the loop; or revert the PR. No data migration.
Items already marked declined stay so.

## Deviations

None yet.

## Evidence

- 1: `pytest tests/test_delegation_follow.py tests/test_hub_client_copy.py` → 40 passed
- 2 red: `pytest tests/test_delegation_follow.py` with the new tests on dev's code → collection error: the follower module does not exist
- 2: `pytest tests/test_delegation_follow.py` → 29 passed
- 2: `pytest` on the tests/ files that name delegation, auto_fix, the providers or the settings → 911 passed, 26 skipped
- 3: `pytest tests/test_delegation_follow.py` → 29 passed
- 3: `pytest` on apps/web-server/tests → 468 passed
- 4: CHANGELOG.md
- 4: docs/dev/environment-reference.md
- O1: `pytest tests/test_delegation_follow.py` → 29 passed
- O2: `pytest tests/test_delegation_follow.py` → 29 passed
- O3: `pytest tests/test_delegation_follow.py` → 29 passed
- O4: `pytest tests/test_delegation_follow.py` → 29 passed
- O5: `pytest tests/test_delegation_follow.py` → 29 passed
- O6: `pytest tests/test_delegation_follow.py` → 29 passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 A project without a folder would use the server's own folder => fixed (apps/web-server/server/background/delegation_follow.py)
- agy-plan r1 F2 No test that the gh provider asks for the body => fixed (tests/test_hub_client_copy.py)
- agy-plan r1 F3 A stored time without a zone would end the project's scan => rejected: only this server writes these times and always with a zone; an error there declines nothing and is logged
- agy-diff r1: 0 findings
