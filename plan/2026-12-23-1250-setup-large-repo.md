---
status: approved
issue: 1250
spec: spec/2026-12-23-1250-setup-large-repo.md
tiers:
  1: "heavy — git checkout of untrusted repositories with a token in the environment"
  2: "heavy — how the approver policy is read"
  3: "heavy — recovery after a partly finished push"
  4: "standard — what both stage poll handlers may log"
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

Decided by the manager on the owner's pre-approval of 2026-12-23:

- Step 4 is standard tier. It changes both handlers of the stage poller.
- The sparse patterns name every parent folder of a path, so a symlinked folder is checked out at
  any depth. The callers still check only the file and its direct parent; no caller goes deeper.
- A requested file that the branch has and the checkout lacks fails the clone. The clone asks
  `git ls-tree` which requested files exist and checks each one on disk. It is never "no policy".
- Real-git tests cover a repository where no requested file exists. It keeps the default approvers.
  A foreign branch without the intent file is still refused.
- `plan/service.py` changes in one call only.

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
(18 tests, real git against a local remote; only that fixture allows `file://`).

Before step 1, add the test file and, above `_read_codeowners` in `apps/backend/plan/stage_policy.py`,
`class StageSetupError(ValueError)`. The file imports that class. Then run each `red:` command
before the code of its step and see it fail.

1. `apps/backend/plan/recon/clone.py`:
   - line 33: import `Sequence` too.
   - before `clone_for_recon` (line 185, above its `@contextlib.contextmanager`, which stays on
     `clone_for_recon`): `_sparse_patterns(paths)`. For each path, for each parent folder from the
     top down (`a`, then `a/b`), add `/parent` and `!/parent/*` once. Then add `/path`.
   - line 186: add `*, only: Sequence[str] = ()`; say in the docstring what it does.
   - lines 210-215: with `only`, add `--no-checkout` to the clone, then inside the same `try` run
     `sparse-checkout set --no-cone <patterns>` and `checkout`.
   - after that checkout, still inside the same `try`: run
     `ls-tree --name-only HEAD -- <only paths>`. If a listed name is not there on disk
     (`os.path.lexists`), yield `CloneResult(ok=False, error="clone is missing a requested file")`
     and return.
   red: `pytest tests/test_stage_large_repo.py -k ancestor`
   → verify by that command and `tests/test_recon_clone_argv_never_carries_the_token.py`.
   Deps: none
   Traps: the token stays in the askpass environment, never in argv; keep `core.hooksPath=/dev/null`.
   Skills: none
2. `apps/backend/plan/stage_policy.py`:
   - `class StageSetupError(ValueError)` is there from the start. Every `raise ValueError` in
     `_read_codeowners` and `load_stage_policy` raises it (all fixed texts).
   - lines 130-132: pass `only=(".factory.yml", *_CODEOWNERS_PATHS)` and raise
     `StageSetupError(f"base branch policy could not be read: {clone.error or 'no commit'}")`.
   - `tests/test_issue_stage_machine.py`: the clone fakes take `**_`.
   red: `pytest tests/test_stage_large_repo.py -k "policy or codeowners or never_checks_out"`
   → verify by that command.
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
   red: `pytest tests/test_stage_large_repo.py -k "retry or foreign or push or timeout"`
   → verify by that command and both files above.
   Deps: 2
   Traps: #1246 and #1224 change `plan/service.py`; leave it alone.
   Skills: none
4. `apps/web-server/server/background/stage_poller.py`, both handlers that catch `Exception`: the
   setup handler (line 55) and the last handler of the stage poll (line 75). In each, log the
   exception text for a `StageSetupError` and the type name otherwise. Import the class from
   `plan.stage_policy`. The `PlanServiceError` handler is not changed.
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

- 1 red: `pytest tests/test_stage_large_repo.py` on the old code, with `StageSetupError` aliased → 15 failed, 3 passed
- 1: `pytest tests/test_stage_large_repo.py` → 18 passed
- 1: `scripts/ratchet_lint.py` → PASSED
- 2 red: `pytest tests/test_stage_large_repo.py -k policy` on the old code → failed
- 2: `pytest` on the 12 test files that touch stage setup, clone or policy → 299 passed, 1 skipped
- 3 red: `pytest tests/test_stage_large_repo.py -k "retry or foreign"` on the old code → failed
- 3: `pytest tests/test_stage_large_repo.py -k "retry or foreign"` → passed
- 4: `pytest tests/test_stage_large_repo.py -k poller` → passed
- 5: `pytest tests/test_stage_large_repo.py -k spec_approval` → passed
- 6: CHANGELOG.md
- O1: `pytest -k test_policy_of_a_repository_over_the_limits_is_read` → passed
- O2: `pytest -k test_retry_finds_its_pushed_branch_over_the_limits` → passed
- O3: `pytest -k test_foreign_commit_is_refused_over_the_limits` → passed
- O4: `pytest -k test_poller_logs` → passed
- O5: `pytest -k test_spec_approval_reads_its_branch_over_the_limits` → passed

Trial copy, 2026-12-23: the files under Tests gave 260 passed (run without `-n 4`). After a
later import-order fix in the new file, that file alone gave 18 passed.

The new file on the old source (`StageSetupError` aliased to `ValueError`) gave 15 failed, 3
passed. The 3 check behaviour that does not change: a repository without policy files, a symlinked
`.github`, and an invalid policy.

Each guard was removed alone on a copy. At least one test failed every time:

| Guard removed | A test that fails |
|---|---|
| `--no-checkout` | `test_only_never_checks_out_the_whole_repository` |
| `!/parent/*` | `test_symlinked_ancestor_is_checked_out_at_any_depth[x/y]` |
| all parents, not only the direct one | `..._at_any_depth[x]` |
| the `ls-tree` check | `test_policy_file_left_out_of_the_checkout_is_an_error` |
| `only` in the policy read | `test_policy_of_a_repository_over_the_limits_is_read` |
| a failed policy clone raises | `test_oversize_policy_file_gives_the_reason` |
| `only` in the branch lookup | `test_retry_finds_its_pushed_branch_over_the_limits` |
| the foreign commit check | `test_foreign_branch_without_the_intent_file_is_refused` |
| the timeout reason | `test_base_clone_timeout_gives_a_reason` |
| the refused push reason | `test_refused_push_gives_a_reason_and_keeps_the_branch` |
| `only` in the spec read | `test_spec_approval_reads_its_branch_over_the_limits` |
| the reason in the setup handler | `test_poller_logs_the_reason` |
| the reason in the stage poll handler | `test_poller_logs_only_a_safe_text[draft]` |

`ruff format --check` is clean. `ruff check` on the changed source files shows the same findings as
before. The new test file has lint findings of the usual test kind (unused fake argument, local
imports, `git` run by name); the manager's strict gates run later.

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 step 4 changes two handlers but is tiered light => fixed (3a6f8517f7)
- agy-plan r1 F2 a symlinked ancestor of a deeper path is missed => fixed (3a6f8517f7)
- agy-plan r1 F3 no real-git test covers a repository without the asked files => fixed (3a6f8517f7)
- agy-diff r1: 1 finding
- agy-diff r1 F1 three tests accept any ValueError => fixed (023cf7fa9f)
