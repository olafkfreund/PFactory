---
status: approved
issue: 1250
intent: intent/2026-12-23-1250-setup-large-repo.md
---

# Spec: check out only the files that setup reads

## Design

`clone_for_recon` (`apps/backend/plan/recon/clone.py`) takes a keyword `only`: a list of file
paths. With it, the same shallow, single-branch, blobless clone runs with `--no-checkout`, then
`git sparse-checkout set --no-cone` for those paths and `git checkout`. Git then downloads only
those blobs. Same environment, hooks disabled, same timeout. `_within_limits` runs on what was
checked out. A file that does not exist is simply absent, as before.

A path also selects each of its parent folders without their files
(`/.github`, `!/.github/*`, `/.github/CODEOWNERS`). So a symlinked folder is checked out as a link
at any depth. A symlinked `.github`, `docs`, `.gitlab`, `intent` or `spec` is still refused. The
callers check the file and its direct parent; none of their paths is deeper than that.

After the checkout, `git ls-tree --name-only HEAD -- <paths>` lists the requested files the branch
has. Trees are part of a blobless clone, so this downloads nothing. If a listed file is not on
disk, the clone fails. So a file that was left out is never read as "no policy". A repository that
has none of the files is not a failure: the policy read gives the default approvers.

Decided by the manager on the owner's pre-approval of 2026-12-23: the parent patterns, the
`ls-tree` check, the no-file tests, and step 4 of the plan as standard tier for both poller handlers.

Three callers use it:

- `load_stage_policy`: `.factory.yml` and the four `CODEOWNERS` paths.
- `poll_issue_stage` (`plan/service.py`), on `/approve spec`: `spec/<artifact_slug>.md`. The head
  check and the symlink checks are unchanged.
- `bootstrap_intent_pr`: `intent/<artifact_slug>.md` on its own branch. The commit check is
  unchanged: a head that is not `pending_head_sha` is refused.

`StageSetupError(ValueError)` in `stage_policy.py` marks a reason that is safe to log. It is used
for: policy not read (with the clone's own fixed error text), every invalid-policy refusal in
`stage_policy.py` (fixed texts), a foreign commit (names the branch), a refused push (names the
branch), and a base-branch clone that times out. The stage poller logs its text, both on setup and
on a stage poll; other errors still log only their type.

A branch lookup that fails for a passing reason looks like an absent branch, so setup goes on and
the push is refused. The message therefore says the push is retried, and to check the branch before
deleting or renaming it.

## Alternatives rejected

- Raise or remove the limits: the lookup would still download every file.
- `git ls-remote` plus a fetch written by hand: a second hardened git path to maintain.
- Provider API file reads: four providers, and new rate limit and error cases.
- Fix only the branch lookup: a large repository would still stop at the policy read.

## Risks

- The policy read decides who may approve. If a file were silently left out, approvers would be
  empty. A failed sparse step or checkout fails the clone, and so does a file that the branch has
  and the checkout lacks. Real-git tests check the approvers, the code owners, a repository with
  no policy file and the symlinked folders.
- A large repository now reaches the two full clones that write the branch (setup and stage
  advance). They never had a size limit; the 90 second timeout still bounds them, and the temporary
  folder is removed. A repository too big to clone in 90 seconds still cannot be staged.
- `sparse-checkout --no-cone` needs git 2.35 or later (tried with 2.54).

## Verification

- O1: `test_policy_of_a_repository_over_the_limits_is_read`
- Missing file is an error: `test_policy_file_left_out_of_the_checkout_is_an_error`
- No requested file: `test_policy_of_a_repository_without_policy_files_is_read`,
  `test_foreign_branch_without_the_intent_file_is_refused`
- Symlinked folders: `test_symlinked_codeowners_directory_is_still_refused`,
  `test_symlinked_ancestor_is_checked_out_at_any_depth`
- O2: `test_retry_finds_its_pushed_branch_over_the_limits`
- O3: `test_foreign_commit_is_refused_over_the_limits`
- O5: `test_spec_approval_reads_its_branch_over_the_limits`
- O4: `test_oversize_policy_file_gives_the_reason`, `test_invalid_policy_gives_the_reason`,
  `test_base_clone_timeout_gives_a_reason`, `test_poller_logs_only_a_safe_text`,
  `test_refused_push_gives_a_reason_and_keeps_the_branch`, `test_poller_logs_the_reason`
