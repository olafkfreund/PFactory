---
status: approved
issue: 1197
spec: spec/2026-12-12-1197-inline-backtick-span-not-a-fence.md
tiers:
  1: "standard — one local parser condition with regression tests"
reviewers:
  - claude (plan) # batch brief: the manager session reviews the plan; the step is not light
  - claude (diff) # manager decision 2026-12-12: this session's Opus reviews the diff
files:
  - apps/backend/plan/ingest/artifacts.py
  - tests/test_ingest_artifacts.py
  - CHANGELOG.md
  - plan/2026-12-12-1197-inline-backtick-span-not-a-fence.md
dependencies: []
---

# Plan: a one-line triple-backtick code span does not open a code fence

PFactory, branch `fix/1197-inline-backtick-span-not-a-fence` off `dev`. The PR says `Closes #1197`.

## Decisions carried from the spec

- Problem: `_fenced` in `apps/backend/plan/ingest/artifacts.py` (about lines 20-42) opens a code fence on any line that starts with three or more backticks, including an inline span such as `` ```a``` then b ``. Nothing closes it, so the rest of the plan counts as code. Inside the steps, later numbered steps fold into the previous one (regression from #1193); before `## Steps`, ingest fails with `plan needs numbered steps`.
- Fix, one condition in the opening branch (`if not opening:`): a backtick opener counts only when the rest of its line (`match.group(2)`) contains no backtick. This is CommonMark's rule for a backtick fence's info string. It applies to an opening backtick run of any length (three or more), not only to three backticks: ` ````a```` b ` is a span too.
  ```python
  if not opening:
      # CommonMark: a backtick fence's info string has no backtick, so
      # "```a``` then b" is a code span, not a fence (#1197).
      opens = bool(match) and not (match.group(1)[0] == "`" and "`" in match.group(2))
      opening = match.group(1) if opens else ""
      marks.append(opens)
  ```
- A tilde opener is unchanged: its info string may contain backticks.
- The closing branch (`else:`) is untouched.
- `_section` and the steps loop both call `_fenced`, so no other code changes.
- Add one sentence to the `_fenced` docstring: a backtick fence does not open when the rest of the line has a backtick.
- `apps/backend/plan/detect/content_scan.py` already applies this rule; do not touch it and do not share a helper.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A plan whose step text contains a line starting with a one-line triple-backtick span yields one child issue per numbered step | new test test_inline_triple_backtick_span_in_a_step_keeps_later_steps | pre-merge |
| O2 A plan with such a line in a paragraph before the Steps heading is ingested, with all its steps | new test test_inline_triple_backtick_span_before_steps_is_not_a_fence | pre-merge |
| O3 Real code fences behave as today, backtick or tilde, any length, with or without an info string | test_numbered_lines_inside_a_fence_are_not_steps with one added tilde case, test_steps_keep_preamble_wrapping_and_code_headings, test_real_triples and tests/test_ingest_approved.py, all green | pre-merge |

## Steps

1. Red first, then the fix, then the changelog.
   - `tests/test_ingest_artifacts.py`, after `test_numbered_lines_inside_a_fence_are_not_steps` (ends at about line 97), add two tests. Both use `"intent": "# Intent: Example"` and `"spec": "## Verification\n- Works"`, like the tests above them.
     - `test_inline_triple_backtick_span_in_a_step_keeps_later_steps() -> None`: plan `"## Steps\n1. First\n   ```a``` then b\n2. Second\n3. Third\n"`; assert `[c.title for c in epic.children] == ["First", "Second", "Third"]` and `"```a``` then b" in epic.children[0].body`.
     - `test_inline_triple_backtick_span_before_steps_is_not_a_fence() -> None`: plan `"```make test``` is the check for every step.\n\n## Steps\n1. First\n2. Second\n"`; assert the titles are `["First", "Second"]`.
   - Run the two new tests before touching `artifacts.py` and record the failures as a `- 1 red:` Evidence line (expected: the first gets `["First"]`, the second raises `ArtifactIngestError: plan needs numbered steps`).
   - In the same file, add a third entry to the `block` parameter list of `test_numbered_lines_inside_a_fence_are_not_steps` (about lines 82-88): ``"~~~ `x`\n1. not a step\n2) nor this\n~~~\n"`` (a tilde fence whose info string has backticks still opens a fence).
   - `apps/backend/plan/ingest/artifacts.py`, `_fenced`: apply the condition and the docstring sentence from the decisions above.
   - `CHANGELOG.md`, under `## Unreleased` → `### Bug Fixes`, add one bullet: ``- **ingest-approved (#1197):** a line that starts with a one-line triple-backtick code span (` ```cmd``` text`) no longer opens a code fence, so the steps after it are kept and a plan with such a line before `## Steps` is ingested.``
   → verify by (from the worktree root, `V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin`):
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_ingest_artifacts.py tests/test_ingest_approved.py
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   $V/ruff format --check apps/backend/plan/ingest/artifacts.py tests/test_ingest_artifacts.py
   ```
   Expected: all tests pass (baseline on `origin/dev`: 31 passed; 34 after this step), the ratchet prints PASSED, the format check is clean.
   Deps: none
   Traps:
   - The worktree has no venv; use the main checkout's `apps/backend/.venv` as above. Set `TMPDIR=/tmp/claude-1000/s/923992629301/scratchpad` if tmp space complains.
   - New test functions need `-> None` (mypy strict in the ratchet).
   - `match` can be `None` in the opening branch: keep `bool(match) and ...` so `match.group` is only read on a match.
   - `_section` passes lines with their newline (`splitlines(keepends=True)`); `(.*)$` stops before it, so `match.group(2)` never holds the newline.
   - The local pre-commit hook cannot pass in this venv (stale `mcp`); commit with `--no-verify`, CI gates.
   - Stage only the files in `files:`; check `git status` before each commit.

## Post-merge

None. The change takes effect with the next PFactory image build and deploy, which is not part of this plan.

## Tests

The three commands under step 1: tests green, ratchet PASSED, format clean.

## Rollback

Revert the merge commit. No data or schema is touched.

## Deviations

- Step 1: the condition is written as `if match and match.group(1)[0] == "`" and "`" in match.group(2): match = None`, followed by the two original lines. The planned `opens = bool(match) and not (...)` form added two `mypy --strict` errors (`bool(match)` does not narrow `match`), which failed the ratchet. Behaviour is the same.
- Step 1: `ruff format --check tests/test_ingest_artifacts.py` is not clean and was not run to green. The file is already unformatted on `origin/dev` for this ruff version, `tests/` is outside CI's format gate (`apps/backend apps/web-server scripts`), and reformatting would rewrite existing tests. The new tests follow the file's style; `ruff check` on it passes.

## Evidence

- 1: `python -m pytest -q -p no:cacheprovider tests/test_ingest_artifacts.py tests/test_ingest_approved.py` → 34 passed
- 1: `python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → ratchet PASSED: no changed file regressed (ruff + mypy); new violations: none
- 1: `ruff format --check apps/backend/plan/ingest/artifacts.py` → 1 file already formatted
- 1 red: `python -m pytest -q -p no:cacheprovider tests/test_ingest_artifacts.py -k inline_triple` (before the change) → 2 failed: assert ['First'] == ['First', 'Second', 'Third']; ArtifactIngestError: plan needs numbered steps
- O1: `python -m pytest -q -p no:cacheprovider tests/test_ingest_artifacts.py -k span_in_a_step` → 1 passed
- O2: `python -m pytest -q -p no:cacheprovider tests/test_ingest_artifacts.py -k span_before_steps` → 1 passed
- O3: `python -m pytest -q -p no:cacheprovider tests/test_ingest_artifacts.py -k "inside_a_fence or preamble or real_triples"` → 6 passed

## Review triage

- claude-plan r1: 2 findings
- claude-plan r1 F1 say "a backtick run of any length", not "triple" => fixed (plan)
- claude-plan r1 F2 the tilde case is a guard, not a red test => rejected: no action, plan already doesn't count it red
- claude-diff r1: 2 findings
- claude-diff r1 F1 files: omits the intent and spec files that are in the diff => rejected: workflow artifacts, which the artifact gate counts outside files:
- claude-diff r1 F2 the CHANGELOG bullet sits at the same place as the sibling PR's, so the second to merge conflicts => rejected: trivial conflict, the manager resolves it at merge
