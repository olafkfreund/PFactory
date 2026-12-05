---
status: approved
issue: 1160
spec: spec/2026-12-05-1160-dead-pr-review-leftovers.md
coders:
  1: claude  # independent: no Deps, passes its own check alone; this wave is Fable-only
  2: claude  # one worker does steps 1 and 2 in order in the team worktree; this wave is Fable-only
tiers:
  1: "light — deletes three unreferenced files; existing grep check"
  2: "light — deletion in two Python files, about 125 removed lines and none added; existing ruff and prompt tests"
reviewers:
  - codex (plan)  # default plan reviewer
  - codex (diff)  # a provider other than the implementer
files:
  - apps/backend/prompts/github/pr_ai_triage.md                # deleted
  - apps/backend/prompts/github/pr_followup_resolution_agent.md  # deleted
  - apps/backend/prompts/github/pr_finding_validator.md        # deleted
  - apps/backend/prompts_pkg/prompts.py
  - apps/backend/prompts_pkg/__init__.py
  - plan/2026-12-05-1160-dead-pr-review-leftovers.md
dependencies: []
---

# Plan: remove dead PR-review leftovers from the TFactory fork

Pure deletion in `apps/backend`. No behaviour change. Base branch `dev`, work branch
`chore/1160-dead-pr-review-leftovers`. Line numbers are for `origin/dev` at `6fdf1d6d`.

## Approved decisions (from the spec)

- Delete `pr_ai_triage.md`, `pr_followup_resolution_agent.md` and `pr_finding_validator.md` from
  `apps/backend/prompts/github/`. Nothing in the repo refers to them.
- Delete `get_qa_reviewer_prompt` from `apps/backend/prompts_pkg/prompts.py` and its two export
  lines in `apps/backend/prompts_pkg/__init__.py`. Nothing calls it, and the `qa_reviewer.md` file
  it loads does not exist.
- Remove the imports that the deletion leaves unused in `prompts.py`: `import re` and the whole
  `from .project_context import (...)` block. Do not keep them with `# noqa`.
- Keep `_load_prompt_file`, `json`, `os` and `Path` in `prompts.py`. Keep
  `load_project_index`, `detect_project_capabilities`, `get_mcp_tools_for_project` and
  `should_refresh_project_index` in `prompts_pkg/__init__.py` (it imports them from
  `.project_context`, not from `.prompts`) and in `prompts_pkg/project_context.py`.
- Do not touch `apps/web-server/server/services/pr_review_service.py`,
  `apps/web-server/server/routes/github.py`, `tests/test_pr_endpoints.py` or the `github-prs`
  frontend. See "Needs owner" below.
- Leave the 16 other unreferenced files in `apps/backend/prompts/github/`, and leave
  `apps/backend/prompts/mcp_tools/` and `get_mcp_tools_for_project`.

## Steps

1. `apps/backend/prompts/github/`: delete three files with
   `git rm apps/backend/prompts/github/pr_ai_triage.md apps/backend/prompts/github/pr_followup_resolution_agent.md apps/backend/prompts/github/pr_finding_validator.md`
   → verify by `git grep -nE 'pr_ai_triage|pr_followup_resolution_agent|pr_finding_validator' -- . ':!intent' ':!spec' ':!plan'`
   printing nothing, and `git ls-files apps/backend/prompts/github | wc -l` printing `17` (20 now).
   Deps: none
   Traps: `pr_followup.md` is a different file and stays; `.gitleaks.toml:23` names it. Delete only
   the three files named here.

2. `apps/backend/prompts_pkg/prompts.py` and `apps/backend/prompts_pkg/__init__.py`: delete the
   function, its exports and the imports it leaves unused. Edit from the bottom of each file up, so
   the line numbers below stay valid.
   - `prompts.py:317-430`: delete `get_qa_reviewer_prompt` (`def` at 317, `return spec_context +
     base_prompt` at 428) and the two blank lines after it. Exactly two blank lines must remain
     between the end of `_load_prompt_file` (`return prompt_file.read_text()`, line 314) and
     `def get_qa_fixer_prompt` (line 431 before the edit).
   - `prompts.py:15-19`: delete the whole `from .project_context import (detect_project_capabilities,
     get_mcp_tools_for_project, load_project_index)` block, and one of the two blank lines around
     it, so one blank line separates `from pathlib import Path` from the `# Directory containing
     prompt files` comment.
   - `prompts.py:12`: delete `import re`.
   - `__init__.py:47`: delete `"get_qa_reviewer_prompt",` from `__all__`.
   - `__init__.py:31`: delete `get_qa_reviewer_prompt,` from the `from .prompts import (...)` block.
   → verify by, from the repo root:
   - `git grep -nE 'get_qa_reviewer_prompt' -- . ':!intent' ':!spec' ':!plan'` prints nothing;
   - with both files staged (`git add apps/backend/prompts_pkg`),
     `apps/backend/.venv/bin/python scripts/ratchet_lint.py --staged --package apps/backend --package apps/web-server --package scripts`
     exits 0 (no net-new violation), and
     `apps/backend/.venv/bin/ruff check --config ruff.toml --select F401 apps/backend/prompts_pkg/prompts.py apps/backend/prompts_pkg/__init__.py`
     and
     `apps/backend/.venv/bin/ruff format --check --config ruff.toml apps/backend/prompts_pkg/prompts.py apps/backend/prompts_pkg/__init__.py`
     exit 0;
   - `cd apps/backend && .venv/bin/python -c "import prompts_pkg, prompts; from prompts_pkg import load_project_index, detect_project_capabilities, get_mcp_tools_for_project, get_qa_fixer_prompt"`
     exits 0;
   - `cd apps/backend && PYTHONPATH=. .venv/bin/pytest ../../tests/test_planner_prompts.py ../../tests/test_gen_functional_prompts.py ../../tests/test_evaluator_prompts.py -q`
     passes.
   Deps: 1 (same commit; no code dependency)
   Traps:
   - Deleting only the function adds four `F401` errors (`re`, and the three
     `.project_context` names). All four imports go.
   - Do not use a bare `ruff check apps/backend/prompts_pkg` as the gate. It reports 30 older
     violations today (for example `RUF022` at `__init__.py:35`, `PTH123` at
     `project_context.py:32`) and still reports 29 after this change. The repo gates on net-new
     violations only (`.husky/pre-commit:183-213`, `cq-ratchet.yml`). Do not fix the older ones.
   - The pre-commit hook runs `ruff check --fix` and `ruff format` on staged Python files and
     re-stages them. Today no safe fix applies to either file. If the hook changes a line this
     plan does not name, stop and record it under Deviations.
   - Do not remove the `project_context` imports from `__init__.py` (lines 10-15) or their
     `__all__` entries (lines 51-54). `core/client.py:203` and other callers still use them.
   - Keep `import json`, `import os` and `from pathlib import Path`: other functions in
     `prompts.py` use them (`os` at lines 38 and 89).
   - The docstring of `_load_prompt_file` (line 303) gives `"qa_reviewer.md"` as an example
     filename. Leave it; it is not a reference to the deleted function.
   - `apps/backend/prompts.py` is a shim (`from prompts_pkg.prompts import *`). Do not edit it.
   - In a worktree the pre-commit hook needs the backend venv:
     `ln -sfn /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv apps/backend/.venv`
     (`.venv` is gitignored). Never skip hooks.
   - `ruff.toml` has `src = ["apps/backend", "apps/web-server"]`; run ruff from the repo root so it
     picks up `ruff.toml`.

## Needs owner

Not implemented by this plan. Record it in the PR description and leave issue #1160 open for it, or
move it to a new issue.

> PR-review trigger (`POST /prs/{n}/review`, UI "Run AI review") cannot start because
> `runners/github/runner.py` does not exist. Owner picks: (a) delete the trigger/cancel routes,
> `PRReviewService`, their tests and the review buttons, keeping the PR list/detail read path; or
> (b) restore a runner.

Option (a) removes a visible feature. Evidence:
`apps/web-server/server/services/pr_review_service.py:254` builds the path
`runners/github/runner.py`; that file is absent under `apps/backend/runners/github/`, and was
already absent in the fork commit `80f5229d`. The service returns `False` and the route answers
HTTP 500 (`apps/web-server/server/routes/github.py:2161`). Callers:
`apps/web-server/server/routes/github.py:2132` and `:2475`,
`apps/frontend-web/src/lib/api-adapter.ts:247-291`.

## Post-merge

1. None. No deploy step is specific to this change; the next regular image build picks it up.

## Tests

- `git grep -nE 'get_qa_reviewer_prompt|pr_ai_triage|pr_followup_resolution_agent|pr_finding_validator' -- apps tests scripts`
  → no output.
- `cd apps/backend && .venv/bin/python -c "import prompts_pkg, prompts"` → exit 0.
- With the two Python files staged:
  `apps/backend/.venv/bin/python scripts/ratchet_lint.py --staged --package apps/backend --package apps/web-server --package scripts`
  → exit 0.
- `apps/backend/.venv/bin/ruff format --check --config ruff.toml apps/backend/prompts_pkg/prompts.py apps/backend/prompts_pkg/__init__.py`
  → exit 0.
- `cd apps/backend && PYTHONPATH=. .venv/bin/pytest ../../tests/test_planner_prompts.py ../../tests/test_gen_functional_prompts.py ../../tests/test_evaluator_prompts.py -q`
  → all pass.
- The husky pre-commit hook passes on the commit, and CI is green on the PR.

No new test: the change adds no logic.

## Rollback

`git revert` the implementation commit. Nothing is migrated and nothing is deployed separately.

## Draft review

Codex plan review, 2026-12-05, `codex exec --sandbox read-only`, one round. Verdict: NOT READY,
two findings. Both were checked against the repo and fixed in this plan before approval. No second
round was run.

- F1, blocker, CONFIRMED: the plan's check `ruff check apps/backend/prompts_pkg` cannot exit 0. It
  reports 30 older violations now and 29 after the edits. Fixed: steps and Tests now use the
  net-new lint ratchet, a scoped `F401` check and `ruff format --check`. The spec's Verification
  line was corrected in the same way and re-approved.
- F2, minor, CONFIRMED (the reviewer refuted the plan's claim): #43 did not remove
  `runners/github/runner.py`; it was already absent in the fork commit `80f5229d`. Fixed: the #43
  attribution is removed from the plan, the spec and the intent. The owner decision is unchanged.
- The reviewer confirmed: no references to the three prompt files (20 tracked files become 17);
  `get_qa_reviewer_prompt` has only its definition and two export lines; deleting only the
  function gives exactly the four `F401` errors, and the full planned edit clears them; the import
  check passes on in-memory edits; the three test files collect 80 tests.
- Left unverified by the reviewer: the test run, the pre-commit hook and CI (implementation
  evidence), and callers outside this repository.

## Deviations

- Step 2, hook venv: the plan's trap says to symlink `apps/backend/.venv` from the main clone. That
  venv has `mcp 1.27.2`, while `apps/web-server/requirements.txt` needs `mcp>=2.0`, so the hook's
  full pytest run stopped at `tests/test_mcp_remote_session_key.py` (`Server.__init__() got an
  unexpected keyword argument 'on_list_tools'`), a test this change does not touch. The symlink
  was replaced by a venv local to the team worktree, built with the install lines of
  `.github/workflows/ci.yml` (`mcp 2.3.0`). The main clone's venv was not changed. No code or
  step changed.

## Evidence

Steps 1 and 2, run in the team worktree on 2026-12-05 before the implementation commit:

- Step 1: the `git grep` for the three prompt names printed nothing (exit 1);
  `git ls-files apps/backend/prompts/github | wc -l` printed `17`.
- Step 2: the `git grep` for `get_qa_reviewer_prompt` printed nothing (exit 1);
  `ratchet_lint.py --staged` exit 0 ("new violations: none"); `ruff check --select F401` exit 0;
  `ruff format --check` exit 0; the import check exit 0; pytest on the three prompt test files
  exit 0 (80 passed).

## Review triage

Codex diff review of `git diff origin/dev...HEAD` (round 1): steps 1 and 2 CONFIRMED, no code defect.
- Blocking "80 passes unverified": REFUTED as a defect. Codex ran in a read-only sandbox and pytest
  could not create its temp dir (`tests/conftest.py:188`). The pre-commit hook on `e16e8240` ran the
  full suite itself (6113 passed, exit 0). No change made.
- Nonblocking "intent and spec outside the plan's file list": accepted, they are the required workflow
  artifacts from earlier commits. No change made.
