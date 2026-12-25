---
status: approved
issue: 1299
spec: spec/2026-12-25-1299-auto-fix-start-limit.md
author: olafkfreund
tiers:
  1: "heavy - money and concurrency: how many runs one poll starts, and the lock"
  2: "heavy - money: removes a second start request for runs already started"
  3: "light - changelog, env example and environment reference"
reviewers:
  - agy (plan)  # the limit and what it does not cover, before approval
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-25-1299-auto-fix-start-limit.md
  - spec/2026-12-25-1299-auto-fix-start-limit.md
  - plan/2026-12-25-1299-auto-fix-start-limit.md
  - apps/web-server/server/config.py
  - apps/web-server/server/services/auto_fix_service.py
  - apps/web-server/server/routes/auto_fix.py
  - apps/frontend-web/src/components/github-issues/hooks/useAutoFix.ts
  - apps/frontend-web/src/components/github-issues/hooks/useAutoFix.test.ts
  - apps/frontend-web/src/lib/api-adapter.ts
  - tests/test_auto_fix_round_limit.py
  - apps/web-server/.env.example
  - .env.example
  - docs/dev/environment-reference.md
  - CHANGELOG.md
dependencies: []
---

# Plan: Auto-Fix starts a limited number of runs per poll (#1299)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Why this shape

- The page's timer and Refresh reach `check_new_and_start_all`, which starts every new issue.
  Delegated runs cost money (planner agent, then Copilot or Duo). Default runs exit before any
  agent (#607); that fault is not changed here.
- The page then started each one a second time, and two tabs could do the same.
- Only the page read the Auto-Fix switch, at load, so an open tab kept starting after it was
  turned off. The server now reads it.
- The design follows AIFactory#2538. Not taken over: its `provenance` and `githubIssue` reads
  (PFactory writes no `provenance`; its import already names specs `-gh<N>-`) and its
  `_InboxLock` (absent here).
- Cost: this can mean more paid runs than before. GitHub issues older than the newest 100 are
  now read and start too, stalest first, until none are left. The smaller choice is to keep 100
  everywhere; then waiting issues pushed past the newest 100 never start.
- GitLab stays at 100, as in AIFactory: a spec a GitLab poll creates is never delegated, so a
  wider list would only add runs that fail (#607).
- PFactory has no `openapi.yaml` entry and no guide page for Auto-Fix, so docs are the
  changelog, `.env.example`, the environment reference and the route docstring.
- The limit does not cover: polls that do not overlap (each gets the limit), replicas without a
  shared volume, the single-issue start route (the button).
- If the oldest N keep failing before a spec is written, nothing newer starts.
- Projects without a token list through `gh` with a 30 s timeout (see Evidence).

A tried patch is at `wave4/pf1299.patch` and its tests at `wave4/pf1299-tests/` in the planning
run's scratchpad. The steps below are enough without them.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 at most 3 per poll by default, oldest first, changeable | `tests/test_auto_fix_round_limit.py` | pre-merge |
| O2 the rest start later and their number is reported | `tests/test_auto_fix_round_limit.py` | pre-merge |
| O3 overlapping polls start no issue twice, one limit in total | `tests/test_auto_fix_round_limit.py` | pre-merge |
| O4 the page does not start them again | `useAutoFix.test.ts` | pre-merge |
| O5 Auto-Fix off: a poll starts no new run | `tests/test_auto_fix_round_limit.py` | pre-merge |

## Steps

1. Server, test first.
   - New `tests/test_auto_fix_round_limit.py`. Fixture: a fake provider listing issues newest
     first (honouring `filters.limit`, with an `await` in `fetch_issue`), and a fake
     `get_agent_service` recording spec ids; the project has `settings.autoFix.enabled: true`; patch `server.routes.projects.load_projects` and
     `server.websockets.events.broadcast_event`. Cases: rounds 1-3 then 4-5 with `waiting` and
     its log line; two gathered polls start 1-3 once, the second `busy` (with
     `@pytest.mark.timeout(10)`: a blocking lock would hang, not fail); two projects gathered are
     not `busy`; every start raising still means 3 attempts, 3 `errors` and `waiting == 2`;
     limit 1 and 0; `Settings(AUTO_FIX_MAX_STARTS_PER_ROUND=-1)` raises; 150
     issues start 1-3; with Auto-Fix off nothing is listed or started and `scan_delegated_tasks`
     is still awaited; switched off during the first start, one issue starts and `waiting` is 4;
     a spec `005-gh2fa-setup` hides no issue; a marker-less spec with `metadata.githubIssueNumber: 1`; bad
     `requirements.json` values (`true`, list, non-object, not JSON) hide nothing; GitLab specs
     `001-mr5-gh2-actions` and `002-mr4-like-mr1-crash` leave 1-3; a repeated number starts
     once; list limit 1000 for GitHub, 100 for GitLab and Azure DevOps; a `clonedFrom` project
     with a missing folder raises `InputRejectedError`, the folder stays absent and nothing
     starts. The two-projects case creates both folders. One file-level
     `# ruff: noqa: PLC0415` with its reason covers the late server imports.
   - `server/config.py` after `MAX_CONCURRENT_TASKS`:
     `AUTO_FIX_MAX_STARTS_PER_ROUND: int = Field(default=3, ge=0)` with a short comment.
   - `services/auto_fix_service.py`: import `contextlib`, `fcntl`, `re` and
     `server.config.get_settings`.
     - `_existing_issue_numbers`: per spec dir, inside
       `contextlib.suppress(OSError, ValueError, KeyError, TypeError)`, read
       `requirements.json` `["metadata"]["githubIssueNumber"]` and add it only if
       `type(n) is int`. Replace the `-gh`/`-mr`/`-wi` string loop with
       `re.match(r"\d+-(?:gh|mr|wi)(\d+)-", d.name)` (the trailing `-` is what the importer writes).
     - `start_auto_fix`: find the spec to reuse with
       `re.match(rf"\d+-{prefix}{issue_number}-", d.name)`.
     - `check_new_issues`: pass
       `limit=1000 if provider_type == "github" else 100` to `IssueFilters`, with a
       `shortcut:` comment. Before the log line keep one entry per number:
       `new = list({i["number"]: i for i in new}.values())`.
     - `check_new_and_start_all`: after the `get_config` check, import `load_projects` from
       `server.routes.projects` (`# noqa: PLC0415`); `project_path =
       _project_path(load_projects(), project_id)`. If it is not a directory, raise
       `InputRejectedError` ("its local folder is missing"): creating it would stop a missing
       clone from being cloned again. `state_dir = project_path / ".pfactory"`,
       `mkdir(exist_ok=True)` (no `parents`); open `state_dir / "auto_fix.lock"` in `"a"` mode and
       `fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)`. On `BlockingIOError` log and return
       `{"checked": 0, "started": [], "waiting": 0, "errors": [], "delegation": {},
       "busy": True}`. Else `return await _run_round(project_id, bool(cfg["enabled"]))` inside the `with`. Keep
       `_project_path`: it refuses an empty path, which would lock in the server's folder.
     - `_run_round(project_id, enabled)`: the rest of the old body. `new_issues =
       await check_new_issues(project_id) if enabled else []`; the delegation scan runs either
       way. Start only
       `sorted(new_issues, key=lambda i: i["number"])[:limit]` and log how many wait. Before
       each start, `break` if `get_config(project_id)` no longer says `enabled`. Return
       `waiting = len(new_issues) - len(started) - len(errors)`.
     - Docstring: "find new issues + start the oldest few", also in `routes/auto_fix.py`.
2. Page, test first. New `useAutoFix.test.ts`: fake timers, `checkNewIssues` resolves
   `[{ number: 1 }]` (an empty list passes on the old code too); after one interval and one
   `checkForNewIssues`, `startAutoFix` was not called. In `useAutoFix.ts` both the interval and
   `checkForNewIssues` only `await window.API.github.checkNewIssues(projectId)`. In
   `api-adapter.ts` `checkNewIssues`, replace the comment that calls the second start harmless.
3. Docs. `CHANGELOG.md` under Unreleased, Bug Fixes: the limit, the setting, what waits, the
   wider GitHub list, that a poll of a missing project folder is refused, that this can mean
   more paid runs, how to hold it (Auto-Fix off or limit 0 before upgrading), that a poll with
   Auto-Fix off starts nothing, also a direct `check-new`, reload open tabs (an old tab repeats
   the paid planner run on delegated projects). `.env.example` after
   `APP_MAX_CONCURRENT_TASKS`: `APP_AUTO_FIX_MAX_STARTS_PER_ROUND=3`. The root `.env.example`
   (Compose does not read `apps/*/.env`): the same line, commented out, with a one-line
   comment, after `# APP_MAX_CONCURRENT_TASKS=5`. `docs/dev/environment-reference.md`: one row
   after `APP_MAX_CONCURRENT_TASKS`.

Traps: the repo's CI counts net-new ruff and `mypy --strict` findings per changed file (a
relative function-local import adds two). `ruff format` the new test.

## Tests

- `pytest tests/test_auto_fix_round_limit.py tests/test_auto_fix_pull_on_poll.py
  tests/test_projects_json_lock.py tests/test_task_route_rbac.py tests/test_delegation_v1_gaps.py
  tests/test_git_provider_base_url_guard.py tests/test_project_clone_pod_token.py
  apps/web-server/tests/test_repo_only_path_655.py
  apps/web-server/tests/test_github_token_kwarg_365.py
  apps/web-server/tests/test_pydantic_credential_repr.py` with a temporary HOME.
- `cd apps/frontend-web && npx vitest run src/components/github-issues`, `npx tsc --noEmit -p .`
  and `npm run lint` (blocking in CI).

## Rollback

Revert the merge commit. No stored data changes shape; a left `auto_fix.lock` file is harmless.
Specs, comments and assignments already made stay.

## Deviations

- The folder of an issue is found with a fixed pattern whose parts are compared, not with a
  pattern built from the issue number (CodeQL).

## Evidence

- 1 red: `pytest tests/test_auto_fix_round_limit.py` with dev's code → 16 failed, 2 passed
- 1: `pytest` over the Auto-Fix, setting and delegation tests → 389 passed
- 1: `python scripts/ratchet_lint.py --base origin/dev` → passed
- 2: `npx vitest run` → 53 files passed
- 3: 0f06ff87
- O1: `pytest tests/test_auto_fix_round_limit.py` → passed
- O2: `pytest tests/test_auto_fix_round_limit.py` → passed
- O3: `pytest tests/test_auto_fix_round_limit.py` → passed
- O4: `npx vitest run useAutoFix.test.ts` → passed
- O5: `pytest tests/test_auto_fix_round_limit.py` → passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] Auto-Fix off does not stop server polls from open tabs => fixed (apps/web-server/server/services/auto_fix_service.py: with Auto-Fix off a poll lists and starts nothing, delegated tasks still advance, and a round already running stops before its next start; tests test_a_poll_with_auto_fix_off_starts_none and test_switching_auto_fix_off_stops_the_rest_of_a_round in tests/test_auto_fix_round_limit.py; spec, plan, intent O5 and CHANGELOG.md updated)
- agy-plan r1 F2 root .env.example misses the new setting => fixed (.env.example, in the plan's files: and step 3)
- agy-plan r1 F3 marker match without a trailing boundary hides an issue for a task named gh2fa => fixed (apps/web-server/server/services/auto_fix_service.py: the match needs '-' after the number; case 005-gh2fa-setup in tests/test_auto_fix_round_limit.py; spec and plan)
- agy-diff r1: 0 findings
