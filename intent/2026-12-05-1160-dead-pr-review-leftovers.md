---
status: approved
issue: 1160
author: olafkfreund
---

# Intent: remove dead PR-review leftovers from the TFactory fork

## Problem

PFactory was forked from TFactory (`80f5229d`). Some PR-review code came along and nothing uses it:

- Three prompt files under `apps/backend/prompts/github/` (`pr_ai_triage.md`,
  `pr_followup_resolution_agent.md`, `pr_finding_validator.md`) are loaded by no code.
- `get_qa_reviewer_prompt` in `apps/backend/prompts_pkg/prompts.py` is defined and exported but
  never called. The prompt file it loads (`qa_reviewer.md`) does not exist in the repo.
- `apps/web-server/server/services/pr_review_service.py` starts
  `apps/backend/runners/github/runner.py`, which has been absent since the fork commit. The "Run AI review" button
  and `POST /prs/{n}/review` therefore always fail.

Dead code costs reading time and suggests features that do not work.

## Proposed outcome

- The three prompt files and `get_qa_reviewer_prompt` are gone, with no change in behaviour.
- The owner has a written choice for the broken PR-review trigger: delete it or restore a runner.

## Affected users and systems

- PFactory backend (`apps/backend/prompts`, `apps/backend/prompts_pkg`). No runtime path changes.
- Nothing in this repo calls the removed function. Callers in other repos were not checked;
  `prompts_pkg` is an in-process backend package, not a published library.

## Constraints

- Deletion only. No behaviour change.
- Do not touch `pr_review_service.py`, `routes/github.py`, `tests/test_pr_endpoints.py` or the
  `github-prs` frontend: removing a visible feature is an owner decision.
- Leave the 16 other unreferenced files in `apps/backend/prompts/github/`; the issue names three.

## Open questions

- PR-review trigger (`POST /prs/{n}/review`, UI "Run AI review") cannot start because
  `runners/github/runner.py` does not exist (absent since the fork commit `80f5229d`). Owner
  picks: (a) delete the trigger/cancel routes, `PRReviewService`, their tests and the review
  buttons, keeping the PR list/detail read path; or (b) restore a runner. Option (a) removes a
  visible feature.
  This does not block the deletions above.
