---
status: draft
issue: 1250
spec: spec/2026-12-23-1250-setup-large-repo.md
tiers:
  1: "heavy — git checkout of untrusted repositories with a token in the environment"
  2: "heavy — how the approver policy is read"
  3: "heavy — recovery after a partly finished push"
  4: "light — one log line with a test"
  5: "standard — one call on the spec approval path, with a regression check"
  6: "light — changelog line"
reviewers:
  - agy (plan)  # security-relevant change to the policy read
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-23-1250-setup-large-repo.md
  - spec/2026-12-23-1250-setup-large-repo.md
  - plan/2026-12-23-1250-setup-large-repo.md
  - apps/backend/plan/recon/clone.py
  - apps/backend/plan/stage_policy.py
  - apps/backend/plan/stage_machine.py
  - apps/backend/plan/service.py
  - apps/web-server/server/background/stage_poller.py
  - tests/test_stage_large_repo.py
  - tests/test_issue_stage_machine.py
  - tests/test_plan_row_writes_during_run.py
  - CHANGELOG.md
dependencies: []
---

# Plan: issue staging does not stay blocked for a large repository (#1250)

Written against `dev` at 7207649c, which holds #1245. Line numbers are from that commit. All steps
stay with the manager, in order. Decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

The policy read, the lookup of the pushed intent branch and the spec read on `/approve spec` check out the whole repository and
are refused above 500 MB or 50,000 files. A repository over the limits fails at the policy read on
every retry. A branch over the limits whose base is not fails at the lookup, pushes again and is
rejected every time.

## Decisions

- Check out only the files that are read. The limits are not raised.
- All three reads change. A foreign commit is still refused; nothing is force-pushed.
- A reason goes to the server log. It holds no token and no git output.
- `plan/service.py` changes only at the spec read, to keep the overlap with #1246 and #1224 small.
- The full clones that write the branch are not changed. They never had a size limit.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Policy is read over the limits | `test_policy_of_a_repository_over_the_limits_is_read` | pre-merge |
| O2 A retry finds its own branch over the limits | `test_retry_finds_its_pushed_branch_over_the_limits` | pre-merge |
| O3 A foreign commit is refused and kept | `test_foreign_commit_is_refused_over_the_limits` | pre-merge |
| O4 A setup that cannot go on logs what to do | `test_poller_logs_the_reason`, `test_poller_logs_only_a_safe_text` | pre-merge |
| O5 The spec is approved over the limits | `test_spec_approval_reads_its_branch_over_the_limits` | pre-merge |

## Steps

The tried diff applies with `git apply`; the new test file is `tests/test_stage_large_repo.py`
(14 tests, real git against a local remote; only that fixture allows `file://`). Add the tests of a
step before its code and see them fail.

1. `apps/backend/plan/recon/clone.py`:
   - line 33: import `Sequence` too.
   - before `clone_for_recon` (line 185, above its `@contextlib.contextmanager`, which stays on
     `clone_for_recon`): `_sparse_patterns(paths)`. For each path with a parent add `/parent` and
     `!/parent/*` once, then `/path`.
   - line 186: add `*, only: Sequence[str] = ()`; say in the docstring what it does.
   - lines 210-215: with `only`, add `--no-checkout` to the clone, then inside the same `try` run
     `sparse-checkout set --no-cone <patterns>` and `checkout`.
   → verify by the tests of steps 2 and 3 and
   `tests/test_recon_clone_argv_never_carries_the_token.py`.
   Deps: none
   Traps: the token stays in the askpass environment, never in argv; keep `core.hooksPath=/dev/null`.
   Skills: none
2. `apps/backend/plan/stage_policy.py`:
   - above `_read_codeowners`: `class StageSetupError(ValueError)`. Every `raise ValueError` in
     `_read_codeowners` and `load_stage_policy` raises it (all fixed texts).
   - lines 130-132: pass `only=(".factory.yml", *_CODEOWNERS_PATHS)` and raise
     `StageSetupError(f"base branch policy could not be read: {clone.error or 'no commit'}")`.
   - `tests/test_issue_stage_machine.py`: the clone fakes take `**_`.
   → verify by `tests/test_stage_large_repo.py -k "policy or codeowners"`.
   Deps: 1
   Traps: a failed read must raise, never give empty approvers.
   Skills: none
3. `apps/backend/plan/stage_machine.py`, `bootstrap_intent_pr`:
   - import `StageSetupError` from `plan.stage_policy`.
   - the lookup (line 487): pass `only=(f"intent/{artifact_slug}.md",)`.
   - line 490: raise `StageSetupError`, keeping the words "existing stage branch is not the pending
     commit" and adding "check what <branch> holds, then delete or rename it".
   - the base clone (line 547): `subprocess.TimeoutExpired` becomes `StageSetupError`.
   - the push (line 574): `subprocess.CalledProcessError` becomes `StageSetupError` naming the
     branch: it will be retried; if it keeps failing, check the token may push, and check what the
     branch holds before deleting or renaming it. No `--force`, no git output.
   - `tests/test_issue_stage_machine.py` and `tests/test_plan_row_writes_during_run.py`: the
     remaining clone fakes take keyword arguments.
   → verify by `tests/test_stage_large_repo.py -k "branch or foreign or push"` and both files above.
   Deps: 2
   Traps: #1246 and #1224 change `plan/service.py`; leave it alone.
   Skills: none
4. `apps/web-server/server/background/stage_poller.py`, the setup handler (line 55) and the last
   handler of the stage poll: log the exception text for a
   `StageSetupError`, the type name otherwise; import it from `plan.stage_policy`.
   → verify by `tests/test_stage_large_repo.py -k poller`.
   Deps: 2
   Traps: other exception texts can hold remote data; do not log them.
   Skills: none
5. `apps/backend/plan/service.py` line 3538, `poll_issue_stage`: pass
   `only=(f"spec/{state.artifact_slug}.md",)`.
   → verify by `tests/test_stage_large_repo.py -k spec_approval`.
   Deps: 1
   Traps: change nothing else in this file (#1246, #1224).
   Skills: none
6. `CHANGELOG.md`, under `## Unreleased` / `### Bug Fixes`: one line for #1250. No guide or API
   description covers stage setup, and no API changes.
   → verify by reading the diff.
   Deps: none
   Traps: none
   Skills: none

## Tests

`pytest tests/test_stage_large_repo.py tests/test_issue_stage_machine.py
tests/test_plan_row_writes_during_run.py tests/test_recon_clone_argv_never_carries_the_token.py
tests/test_recon_engine.py tests/test_org_context_decompose.py -n 4`
passes. `ruff check` on the changed source files shows nothing new, and `ruff format --check` is
clean.

## Rollback

Revert the merge commit. No data, schema or setting changes.

## Deviations

None yet.

## Evidence

Trial copy, 2026-12-23: the command under Tests gave 256 passed. The new file on the old source
(`StageSetupError` aliased to `ValueError`) gave 11 failed, 3 passed; the 3 guard behaviour that
does not change. `ruff format --check` clean; `ruff check` on the changed source files shows the
same findings as before.

## Review triage
