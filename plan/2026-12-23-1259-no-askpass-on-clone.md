---
status: approved
issue: 1259
tiers:
  1: "standard — only removes prompt paths, adds no credential and changes none; regression test runs real git offline (manager to confirm: a security reading would make it heavy)"
  2: "standard — one autouse test fixture, checked by a git wrapper that logs every clone"
  3: "light — one changelog line"
reviewers:
  - agy (plan)  # a second provider checks the design before approval
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-23-1259-no-askpass-on-clone.md
  - apps/backend/plan/recon/clone.py
  - apps/web-server/server/services/project_workspace_service.py
  - tests/test_git_no_askpass.py
  - tests/test_workspace_git_no_askpass.py
  - tests/conftest.py
  - tests/test_recon_clone_argv_never_carries_the_token.py
  - CHANGELOG.md
dependencies: []
---

# Plan: a git call without a token never starts an askpass program (#1259)

## Why

The claim holds on the current `origin/dev`.

`_hardened_env` in `apps/backend/plan/recon/clone.py` copies the whole environment and sets
`GIT_TERMINAL_PROMPT=0`. That stops only the terminal prompt. Git looks for a password program in
this order: `GIT_ASKPASS`, `core.askPass`, `SSH_ASKPASS`. The inherited values stay. So a clone of
a private or missing repository without a token opens the desktop's login window and waits.

The private `HOME` and `GIT_CONFIG_NOSYSTEM` do not close `core.askPass`: git still reads
`$XDG_CONFIG_HOME/git/config`, and `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_*` from the environment.

`_run_git` in `apps/web-server/server/services/project_workspace_service.py` (project clone, fetch,
pull) has the same gap. It also lacks `GIT_TERMINAL_PROMPT=0`.

Tests clone from real hosts. A git wrapper that logged every call during `pytest tests` showed
clones of `github.com` and `gitlab.com` from `test_plan_row_writes_during_run.py`,
`test_plan_session_store_failure.py`, `test_plan_session_org_scope.py`, `test_mcp_stdio_proxy.py`,
`test_recon_engine.py`, `test_plan_service.py`, `test_plan_completion.py` and `test_migration.py`.
`apps/web-server/tests` showed none.

## Proposed outcome

- **O1.** A recon or stage git call without a token starts no askpass program. With a token it
  still uses the helper that `_hardened_env` writes.
- **O2.** A project clone, fetch or pull starts no askpass program and no git terminal prompt. With a stored credential it still uses
  that credential's helper.
- **O3.** No test under `tests/` clones from a remote host.

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23:

- `_hardened_env`: remove `SSH_ASKPASS` and set `GIT_ASKPASS` to the empty string before the token
  branch. An empty value is used, not a removed one: git then stops looking, so `core.askPass` from
  any source is skipped too. The token branch overwrites it with its helper.
- `project_workspace_service._run_git`: the same two changes, plus `GIT_TERMINAL_PROMPT=0` and
  `SSH_ASKPASS_REQUIRE=never` (this path accepts SSH URLs, and `ssh` has its own askpass).
  `extra_env` is applied after, so a stored credential still wins.
- No shared helper: there are two sites, two to four lines each, and `clone.py` imports nothing
  from `core`.
- Tests: one autouse fixture in `tests/conftest.py` fails a clone from any remote host in `_run_git`,
  the way a real failed clone does. Local paths, `127.0.0.1`, `localhost`, `::1` and the reserved
  `.invalid` and `.example` names stay real. The affected tests already pass with a failed clone.
  One fixture covers all of them and the next one; stubs per test would touch eight files.
- The test of the web server's `_run_git` has its own file: `tests/missing_deps.py` skips a whole
  file that imports `server` where FastAPI is not installed.
- `test_a_caller_supplied_clone_url_gets_no_token_in_the_env` asserts that `GIT_ASKPASS` is
  absent. It now asserts that it is empty or absent.

Rejected:

- Removing `GIT_ASKPASS` only: with `XDG_CONFIG_HOME` pointing at a config with `core.askPass`,
  real git still started the program.
- `-c core.askPass=` on each argv: more places to remember than one environment value.

Other git callers, checked and left as they are:

- `server/services/git_utils.py` (`git_run`, `run_git_command`, used by `routes/tasks.py` and
  `routes/git.py`) builds its env with `git_env`, which drops both askpass variables and pins
  `core.askPass` empty. It does not set `GIT_TERMINAL_PROMPT=0`; that is a terminal prompt, not an
  askpass window, and is out of scope.
- `plan/stage_machine.py` uses `_hardened_env`, so it gets the fix.

Risk: an operator who relied on an askpass program or an SSH passphrase window for a project clone
loses that prompt. A stored git credential, a credential helper, or an SSH agent still works.

Known limits, not changed here (the issue is about askpass):

- A configured credential helper still runs on the recon and project paths, and one with its own
  window (for example git-credential-manager) can still prompt. `git_env` callers pin
  `credential.helper` empty; these two paths do not.
- A web server started from a terminal can still have `ssh` ask for a passphrase or host key on
  `/dev/tty` and wait until the timeout. A service or container has no terminal and fails at once.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no askpass for recon and stage git; token helper kept | `pytest tests/test_git_no_askpass.py` (two `recon` tests) | pre-merge |
| O2 no askpass for project clone and pull | `pytest tests/test_workspace_git_no_askpass.py` | pre-merge |
| O3 no test clones from a remote host | `pytest tests/test_git_no_askpass.py` (fixture test); once, `pytest tests` with a logging `git` first in `PATH`: no clone from any remote host | pre-merge |

## Steps

1. `apps/backend/plan/recon/clone.py` (`_hardened_env`) and
   `apps/web-server/server/services/project_workspace_service.py` (`_run_git`): the env changes
   above. Add `tests/test_git_no_askpass.py`: real `git credential fill` (offline) with marker
   askpass programs in `SSH_ASKPASS`, `GIT_ASKPASS` and `core.askPass`; the same with a token; and
   `tests/test_workspace_git_no_askpass.py`: a fake `git` that dumps the env `_run_git` passes,
   without and with a credential in `extra_env` (its `GIT_ASKPASS` wins, `SSH_ASKPASS` stays
   absent, `GIT_TERMINAL_PROMPT=0` stays set); the fixture test comes with step 2 → verify by
   `pytest tests/test_git_no_askpass.py tests/test_workspace_git_no_askpass.py`
   Deps: none
   Traps: do not touch `routes/plan_pipeline.py` (#1258)
   Skills: none
2. `tests/conftest.py`: add the autouse fixture `_no_real_recon_clone` that patches `_run_git` in
   `plan.recon.clone` and `plan.stage_machine`. In
   `tests/test_recon_clone_argv_never_carries_the_token.py`, assert that `GIT_ASKPASS` is empty or
   absent → verify by `pytest tests --ignore=tests/docker` with the logging `git` wrapper
   Deps: 1
   Traps: the `127.0.0.1` and `evil.example` clones in that test file must reach `_run_git`
   Skills: none
3. `CHANGELOG.md`: one line under Unreleased, Bug Fixes → verify by `git diff CHANGELOG.md`
   Deps: 1
   Traps: none
   Skills: none

`docs/dev/environment-reference.md` describes the recon variables, which do not change.

## Tests

- `pytest tests/test_git_no_askpass.py tests/test_workspace_git_no_askpass.py` → all pass. With the
  old source and the new tests and fixture: 2 fail; the token and fixture tests pass.
- `pytest -n 4 tests --ignore=tests/docker` → no new failure.
  `tests/docker` contacts a container registry and is not touched by this change.
- `pytest -n 4 apps/web-server/tests` → same result as before the change.

## Rollback

Revert the commit. No data, setting or schema changes.

## Deviations

## Evidence

- 1 red: `pytest tests/test_git_no_askpass.py tests/test_workspace_git_no_askpass.py` with the old source and the new tests → 2 failed (the recon test without a token and the workspace test)
- 1: `pytest tests/test_git_no_askpass.py tests/test_workspace_git_no_askpass.py tests/test_recon_clone_argv_never_carries_the_token.py` → 11 passed
- 1: `pytest -n 4 apps/web-server/tests` → 466 passed, 2 failed (test_workspace_slug_traversal.py, no such table org_members; the same two fail on dev)
- 2: `pytest -n 4 tests --ignore=tests/docker` with a logging git first in PATH → 6789 passed, 1 failed (test_never_returns_slash_tmp, which needs a HOME outside /tmp and fails on dev too); 1746 git calls, none to a remote host
- 3: CHANGELOG.md
- O1: tests/test_git_no_askpass.py
- O2: tests/test_workspace_git_no_askpass.py
- O3: tests/conftest.py

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] high tests/missing_deps.py:97-129 (plan/2026-12-23-1259-no-askpass-on-clone.md:88-93): Putting the `project_workspace_service._run_git` test in `tests/test_git_no_askpass => fixed (8afb145d92)
- agy-plan r1 F2 medium plan/2026-12-23-1259-no-askpass-on-clone.md:42-43,88-93 (apps/web-server/server/services/project_workspace_service.py:210-226,451): Outcome O2 requires that a proj => fixed (8afb145d92)
- agy-plan r1 F3 medium plan/2026-12-23-1259-no-askpass-on-clone.md:57-61,83,96-101 (apps/backend/plan/repo_ref.py:48-52): Outcome O3 is "No test under `tests/` clones from a remote host" => fixed (8afb145d92)
- agy-diff r1: 2 findings
- agy-diff r1 F1 low plan/2026-12-23-1259-no-askpass-on-clone.md:139,144-152: The plan's `## Tests` section requires running `pytest -n 4 apps/web-server/tests` ("same result as before th => fixed (7da4798e53)
- agy-diff r1 F2 low plan/2026-12-23-1259-no-askpass-on-clone.md:146: The red-phase evidence line cites `pytest tests/test_git_no_askpass.py` as producing "2 failed (the recon test withou => fixed (7da4798e53)
