---
status: approved
issue: 1160
intent: intent/2026-12-05-1160-dead-pr-review-leftovers.md
---

# Spec: remove dead PR-review leftovers from the TFactory fork

## Design

Pure deletion in `apps/backend`. No behaviour change.

1. **Delete three prompt files** in `apps/backend/prompts/github/`: `pr_ai_triage.md`,
   `pr_followup_resolution_agent.md`, `pr_finding_validator.md`. `git grep` over the whole repo
   finds no reference to any of the three names. Their only commit is the fork, `80f5229d`.
2. **Delete `get_qa_reviewer_prompt`** from `apps/backend/prompts_pkg/prompts.py` (lines 317-429)
   and its two export lines in `apps/backend/prompts_pkg/__init__.py` (the import at line 31 and
   the `__all__` entry at line 47). The only three hits for the name in the repo are those lines.
   The function loads `qa_reviewer.md`, which does not exist in `apps/backend/prompts/`, so its
   full-mode path could never have worked here.
3. **Remove the imports the function leaves unused** in `prompts.py`: `import re` (line 12, used
   only at line 422) and the whole `from .project_context import (detect_project_capabilities,
   get_mcp_tools_for_project, load_project_index)` block (lines 15-19, used only at lines 361-365).
   A simulated deletion gave four ruff `F401` errors for exactly these names. `json`, `os`, `Path`
   and `_load_prompt_file` stay: other functions use them.
   - `prompts_pkg/__init__.py` re-exports the three `project_context` names straight from
     `.project_context` (lines 10-15), so `from prompts_pkg import load_project_index` keeps
     working. `core/client.py:203` imports from `prompts_pkg.project_context` directly.
   - The shim `apps/backend/prompts.py` does `from prompts_pkg.prompts import *`, and `prompts.py`
     has no `__all__`, so today the shim also leaks `re` and the three `project_context` names.
     Nothing in `apps/`, `tests/` or `scripts/` imports them through `prompts` or
     `prompts_pkg.prompts`, and no test patches them on that module.
4. **PR-review trigger: no change here, owner decision.** `pr_review_service.py:254` runs
   `apps/backend/runners/github/runner.py`, which does not exist. Callers exist:
   `routes/github.py:2132` and `:2475`, and the frontend at
   `apps/frontend-web/src/lib/api-adapter.ts:247-291`. Removing them removes the visible
   "Run AI review" button, so the plan records it as `needs_owner` with the two options from the
   intent.

## Alternatives rejected

- **Delete the PR-review service, routes and buttons now.** It removes a visible feature and its
  tests. The owner has not chosen.
- **Restore `runners/github/runner.py`.** That is a feature, not a clean-up.
- **Delete the 16 other unreferenced files in `apps/backend/prompts/github/`.** The issue names
  three. Other teams are working in nearby code in this wave.
- **Delete `get_mcp_tools_for_project` and `prompts/mcp_tools/*.md`.** After this change no code
  in the repo loads the `mcp_tools/*.md` files, but the function is still exported and the issue
  does not name them. Left for a follow-up.
- **Keep the now-unused imports with `# noqa`.** It hides dead imports to protect a re-export that
  nothing uses.

## Risks

- A caller outside this repo imports `get_qa_reviewer_prompt`, or one of the four leaked names
  through `prompts` / `prompts_pkg.prompts`. Not checked outside this repo. The failure would be an
  `ImportError` at import time, which is loud. Rollback is a revert.
- The Docker image or a packaging manifest lists the prompt files by name. Checked: `git grep` for
  the three names over the whole repo (Dockerfile, `docker/`, `charts/`, `.github/`, `*.toml`
  included) finds nothing.

## Verification

- `git grep -nE 'get_qa_reviewer_prompt|pr_ai_triage|pr_followup_resolution_agent|pr_finding_validator' -- apps tests scripts`
  prints nothing.
- From `apps/backend`: `python -c "import prompts_pkg, prompts"` exits 0.
- The lint ratchet reports no net-new violation with the two Python files staged
  (`scripts/ratchet_lint.py --staged`, the same gate as the pre-commit hook and CI), and
  `ruff format --check` passes on them. A bare `ruff check apps/backend/prompts_pkg` is not the
  check: it reports 30 older violations today that this change does not touch.
- `tests/test_planner_prompts.py`, `tests/test_gen_functional_prompts.py` and
  `tests/test_evaluator_prompts.py` pass, and the repo's pre-commit hooks pass on the commit.
