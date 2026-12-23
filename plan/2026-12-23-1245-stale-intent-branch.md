---
status: approved
issue: 1245
tiers:
  1: "standard — local change to stage setup recovery, with regression checks"
  2: "light — changelog line"
reviewers:
  - agy (plan)  # recovery after a partly finished setup
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-23-1245-stale-intent-branch.md
  - apps/backend/plan/stage_machine.py
  - tests/test_issue_stage_machine.py
  - tests/test_plan_row_writes_during_run.py
  - CHANGELOG.md
dependencies: []
---

# Plan: an edited plan is published on a new branch when the old intent branch holds old text (#1245)

Written against `dev` at f25b02ac, which holds #1238. Line numbers are from that commit.

## Why

Stage setup pushes the intent branch and then opens the draft PR. If the PR step fails, the branch
stays. When a person then changes the plan's text, every later setup reads the old intent on that
branch and fails with "existing stage branch does not contain the expected intent". The poller
retries forever. Only deleting the branch by hand helps, and the UI does not say so.

Reproduced on this base: a `bootstrap_pending` state whose pushed commit holds other text raises
that `ValueError`.

## Proposed outcome

- **O1.** When our own pending commit holds old text, setup publishes the new text on a new branch
  and opens the draft PR, with no manual step.
- **O2.** PFactory never overwrites, force-pushes or deletes a branch.
- **O3.** A branch that holds someone else's commit is still refused.
- **O4.** A retry after a failed PR step reuses the new branch; it does not add another.

## Design

In `bootstrap_intent_pr` the order stays. First check that the branch head is our pending commit
(else raise, O3). Then compare the text. When the text differs, set `state.source_branch` to
`factory/<issue>-<title slug>-<first 8 of the old commit>` and fall through to the normal clone,
commit, push and PR path. When it matches, recovery runs as today.

On the new path the existing `before_push` callback runs before the push. It saves the new branch
name and the new pending commit together (O4), under the run's grant (#1238), so a replaced run
stops before it pushes. The artifact slug stays, so the file path inside the branch does not
change. Later stages read the stored `source_branch`, so they follow the new name.

Rejected:
- Add a commit on the old branch. `before_push` stores the new commit before the push. A failed
  push would leave the old head, and setup would refuse it as "not the pending commit".
- Force-push or delete the old branch. It destroys content on the target repo.
- A "delete the branch" message or button in the UI. It still needs a person.

### Old branch and old draft PR

The old branch stays on the repo. Its draft PR may already be open but not recorded. That
happens when a call fails after the PR was created: the create call's reply is lost, or
`sync_stage_label` or `add_comment` fails (`stage_machine.py`, end of `bootstrap_intent_pr`;
the service saves `pr_number` only after it returns). If the text is then edited, the old PR also
stays open. PFactory does not poll it or close it, so a `/approve intent` comment on it gets no
answer. No gate is skipped.
Decided by the manager under the owner's delegation of 2026-12-23.

### Known limit

This plan does not fix a second way to get stuck, when the branch lookup (`clone_for_recon`)
fails although the branch exists. Setup then skips recovery, `before_push` stores a new commit,
and the push to the existing branch is rejected.

- A passing lookup failure: every later run fails with "existing stage branch is not the pending
  commit" until a person deletes the branch.
- A target repo over the recon limits (more than 50,000 files or 500 MB, `recon/clone.py`): the
  lookup always fails, so every retry ends in a rejected push. This fix never takes effect on
  such a repo.

Both happen today, for the old branch and for the new one. Found by reading the code; not
reproduced. It should be filed as its own issue.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 new branch and draft PR | `test_bootstrap_uses_a_new_branch_when_the_text_changed` (also: the name does not grow) and `test_pushed_branch_with_old_text_gets_a_new_branch` | pre-merge |
| O2 no force-push or delete | the new-branch test asserts the only push is `push -u origin <new branch>` | pre-merge |
| O3 foreign commit refused | `test_bootstrap_refuses_a_foreign_commit_with_old_text` | pre-merge |
| O4 retry reuses the branch | `test_bootstrap_retry_reuses_the_new_branch` (also: the new name is saved with the new commit) | pre-merge |

## Steps

1. Switch branch when our pushed intent is stale.
   - Tests first; see the three marked "fails" fail.
     In `tests/test_issue_stage_machine.py`, between
     `test_bootstrap_reconciles_existing_exact_branch_and_pr` (508) and the gitlab test (556), add
     a helper that builds a `gitlab` `bootstrap_pending` state (`source_branch="factory/1096-fix"`,
     `pending_head_sha="abcdef1234567890"`) and a fake `clone_for_recon` that knows the branches by
     name and returns the old text. Use `FakeGitWorkspace` and `StageProviderFake`. Tests:
     - `..._uses_a_new_branch_when_the_text_changed` (fails): run it from `factory/1096-fix`
       and from `factory/1096-fix-11111111` (the helper takes the branch). Both times
       `source_branch` is `factory/1096-fix-abcdef12`, the only push is to it, and `pr_number`
       is set.
     - `..._refuses_a_foreign_commit_with_old_text` (passes before and after): the clone returns
       another commit; "not the pending commit", no git command.
     - `..._retry_reuses_the_new_branch` (fails): `create_pr` fails once; `before_push` stores the
       commit and notes `state.source_branch`, which must already be the new name (the service
       saves the whole state there); the second call finds the new branch with the new text and opens the PR with no
       second push. `fetch_prs` returns `[]` here.
   - `tests/test_plan_row_writes_during_run.py`: rename `test_pushed_branch_needs_deleting` (1931)
     to `test_pushed_branch_with_old_text_gets_a_new_branch` (fails). Remove the `pytest.raises`
     and `pushed.remote.pop("branch")`. Assert PR 7 and that the stored `source_branch` is the
     first one plus `-cccccccc`. The `pushed` fixture needs no change.
   - `apps/backend/plan/stage_machine.py`, `bootstrap_intent_pr` (491-493): replace the
     `raise ValueError("existing stage branch does not contain the expected intent")` with the new
     `source_branch` (built from `short_slug`, line 470, and `existing.commit[:8]`, checked by
     `assert_safe_git_ref`) stored in `state.source_branch`. Indent the PR lookup and recovery
     block, down to `return state`, under `else`.
   - Check: the two test files pass.
   Deps: none
   Traps: keep the commit check before the text check. Build the name from the slug and the old
   commit, not from the old branch name, so it does not grow. CI also runs the suite with
   `DATABASE_URL` on PostgreSQL, so a test with a fake job store must use no plan store; the new
   unit tests use neither. If the CI ratchet objects to the added nesting, move the recovery block
   to a helper.
   Skills: none
2. `CHANGELOG.md`, under Unreleased / Bug Fixes: "An edited plan whose old intent branch was
   already pushed is published on a new branch; the old branch is left in place (#1245)".
   Check: the line is there.
   Deps: 1
   Traps: none
   Skills: none

## Tests

`python -m pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py`,
with a temporary HOME. Expected: all pass.

## Rollback

Revert the merge commit. No schema change. Plans already moved keep their stored branch name,
which the old code reads as usual.

## Deviations

## Evidence

- 1 red: `pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py` on the old code → 4 failed, 213 passed
- 1: `pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py` → passed
- O1: `pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py -k "new_branch"` → passed
- O2: `pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py -k "new_branch"` → passed
- O3: `pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py -k "foreign_commit"` → passed
- O4: `pytest tests/test_issue_stage_machine.py tests/test_plan_row_writes_during_run.py -k "retry_reuses"` → passed

## Review triage

- agy-plan r1: 0 findings
- agy-diff r1: 0 findings
