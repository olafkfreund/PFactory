---
status: approved
issue: 1160
author: olafkfreund
---

# Intent: PFactory stops offering a PR review it cannot run

## Problem

PFactory's GitHub PRs view offers "Run AI review". The backend starts `apps/backend/runners/github/runner.py` for it (`apps/web-server/server/services/pr_review_service.py:254`), and that file has not existed since the fork commit `80f5229d`, so the review never starts. Everything built on its results is dead too: findings panels, posting findings, follow-up reviews, logs, new-commit checks, and the Approve and Merge buttons, which only appear after an approved AI review. #1169 removed the unused prompts and left this part for an owner decision (intent `2026-12-05-1160-dead-pr-review-leftovers`, option a or b).

## Proposed outcome

- **O1.** PFactory no longer offers, starts, cancels, polls or shows AI PR reviews: no review route, service, store, panel or button remains.
- **O2.** The GitHub PRs list and PR detail (header and description) work as before.
- **O3.** The remaining PR routes (list, comment, approve, merge, assign) and `/prs/{n}/plan-review` are unchanged, and their tests pass.

## Affected users and systems

PFactory portal users who open GitHub PRs. PR review belongs to AIFactory and TFactory.

## Constraints

- **Owner decision (2026-12-09):** option (a). Delete the trigger and everything only it uses, and keep the PR list and detail read path.
- `runners/github/providers/*`, `gh_client.py`, `pr_data_service`'s non-review functions and the `run_leases` module stay.

## Open questions

None.
