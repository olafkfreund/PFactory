---
status: approved
issue: 1279
tiers:
  1: "standard — parser change for code fences, with regression tests"
  2: "standard — DOCX reading order and table rows, with regression tests"
  3: "light — byte-order mark at five read points, with a test"
  4: "light — one changelog line"
reviewers:
  - agy (plan)  # look for an import that loses or gains criteria compared with today
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-25-1279-plan-import-loses-criteria.md
  - apps/backend/spec_sources.py
  - apps/backend/plan/ingest/artifacts.py
  - apps/backend/plan/ingest/speckit.py
  - apps/backend/plan/ingest/document_loaders.py
  - apps/backend/plan/stage_machine.py
  - tests/test_plan_import_1279.py
  - CHANGELOG.md
dependencies: []
---

# Plan: plan import keeps every acceptance criterion (#1279)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

All three claims of the issue hold on `dev` at `35c3b43e`. The new tests fail there.

- `parse_markdown` (`spec_sources.py`) matches headings on every line, also inside code
  fences. `# run it` closes the Acceptance Criteria section and later criteria are dropped.
  `_first_h1` can take the same line as the title. The spec-kit readers (`speckit.py`:
  `_spec_title`, `_section_lines`) have the same fault, so tasks can be dropped.
- `extract_docx_text` reads all paragraphs and then all tables. Tables land in the last
  section. A table in a table cell is not read at all. Moving rows back is not enough:
  `parse_markdown` drops or glues non-bullet lines in the criteria section.
- A UTF-8 byte-order mark stays on line 1 and hides the heading there.

## Proposed outcome

- **O1.** A `#` line inside a code fence is not a heading or a title.
- **O2.** DOCX tables stay where they stand, and rows under an acceptance heading are criteria.
- **O3.** A byte-order mark changes nothing in the result.
- **O4.** Imports without these cases give the same result as today.

## Design

**Fences.** `_fenced` already exists in `plan/ingest/artifacts.py` (#1197: backticks and
tildes, nesting by length). Move it to `spec_sources.py` as `fenced_lines` and import it
back. Three changes:

- A fence may also open on a list line (`- ```bash`). It never closes on one. Without
  this the indented closing line opens a new fence and hides real headings. This applies
  to the artifact reader too.
- A list line opens a fence only with a bare or one-word info string, so `- ``` opens a
  block` stays prose.
- `unclosed: bool = True`; the artifact reader keeps that. Import parsers pass `False`:
  an opener that never closes is plain text, so a stray fence cannot hide criteria.

One helper, `markdown_headings(lines)`, gives the heading match per line. It is used by
`parse_markdown`, `_first_h1`, `bullet_criteria_rows` and the spec-kit readers.

- A fence labelled `markdown` or `md` (any case) that wraps the whole document is not
  code. `_is_wrapper` tracks the inner blocks: the first bare fence that can close the
  wrapper must be the last filled line, so a document that starts and ends with two
  separate blocks is left alone. A bare ` ``` ` wrapper is left as a fence.
- If fences would leave no heading at all, the document is read without them. A spec
  wrapped in a bare fence keeps its title and sections.
- Fenced lines are otherwise treated as today (kept in the description or on the
  criterion they follow).
- If the section pass finds nothing and an acceptance or requirements heading was
  hidden, parse once more without fences (`fences=False`), before the inline `AC#N`
  fallback. Otherwise one `AC#1:` mention would replace the fenced criteria.
- `_first_h1` skips fenced headings by default, so EARS, user-story and Gherkin titles
  are not taken from a code comment either.

**DOCX.** Walk the body in order with `iter_inner_content()` (in `python-docx>=1.1.0`,
already required) in a new `_read_body`, and recurse into tables inside cells. A blank
line goes before and after each table, so a row is never glued onto a bullet.

- A row with two or more cells is `a | b`. In unstyled documents its first line never
  becomes a heading or the title; `AC...` lines still become criteria.
- A single-cell row with Word list, heading or title styles is page layout. It is walked
  like the body, so each list item stays its own criterion.
- Every other row, with one filled cell or several, goes through one helper
  (`_append_row`). It drops blank lines inside a cell, so a blank line cannot cut a
  criterion, and keeps the other line breaks. A one-cell row's first line is read like a
  paragraph (title and heading inference as today). Later lines get no inference and are
  never the title. A later line starting with an `AC` id (`AC#2:`, `AC-X-1`) is a row of
  its own, so it is its own criterion. A `- ` or numbered line stays its own bullet. Any
  other later line continues the line above it.
- In a row with two or more cells, a line that looks like a `#` heading is written `\#`
  (a `#` column label, a code comment).
- In a one-cell row, a `# ` line is written `\#` when the document has a heading outside
  its tables (Word style or typed `#`): it is then a code comment. Without such a heading
  it stays as typed, so a document laid out in a table keeps its headings.
- A merged cell is read once per row, and its nested tables once.
- After structure is known, `bullet_criteria_rows` (same section rules as
  `parse_markdown`) turns rows under an acceptance heading into `- ` bullets. A first row
  made only of column labels (`ID`, `Criterion`, `Acceptance Criterion`, ...) is not
  bulleted.

**BOM.** `approve_stage_markdown` strips a leading BOM, so it cannot end up below the
added frontmatter (reviewed spec route, stage files). `utf-8-sig` in `extract_text` and in the spec-kit `_read`. `ingest()` also strips a
leading BOM, which covers inline text (API, MCP, issue bodies) and `ingest_file`. The
reviewed-artifacts route calls `ingest_artifacts` on raw strings, not `ingest()`, so
`_body` in `artifacts.py` strips it too.

**Other readers.** PDF, pull request bodies and issue intake go through `ingest()`, so they
get the fix. Reviewed spec files are covered by `approve_stage_markdown`. There is no Confluence or HTML
plan reader.

**Known limits.**

- Under any heading that contains "acceptance" or "requirements" (also "User Acceptance
  Sign-off"), every row of every table is a criterion, including an unrelated table's
  header row. It is visible at review; today's fault is silent.
- A column-label row with other wording becomes a criterion.
- A one-cell table without Word styles under the criteria heading is one criterion when it
  holds several lines without `AC` ids, also a code block (shown with `\#`).
- In a document with headings of its own, a `# ` line typed in a one-cell table is not a
  heading, also `# Acceptance Criteria`. `##` and deeper stay headings, so a `##` code
  comment in a one-cell table can still close a section.
- In a document with no heading outside its tables, a `# ` code comment in a one-cell
  table is still a heading, as today.
- A code line escaped this way under an acceptance heading is a table row, so it is a
  criterion and is shown with `\#`.
- An unstyled one-cell table holding a whole spec gets no heading inference after its
  first line, as today.
- In a styled one-cell table, a plain paragraph is prose, as in the body.
- A fenced block under a bullet is glued onto that criterion.
- A stray fence that pairs with a later one hides what is between them, as CommonMark does.
- A fence indented four or more spaces still counts as a fence.
- A document whose only headings are fenced is read as before, so its title can come from
  a code comment.
- A `- ` line inside a fence in the criteria section is still a criterion, as today.
- Headings inside a fence no longer open a section. If a document has
  criteria both inside a fence and under a real heading, only the real ones are read.
  The retry without fences runs only when the section pass found nothing.
- A wrapper is not recognised when it is bare, has an unlabelled inner block, or has text
  before or after it. A wrapper with labelled inner blocks and such text can lose its
  title (`Untitled spec`); the criteria are the same as today.

**Changes to other imports.** A horizontally merged cell is no longer repeated (`a | a` is
now `a`). Blank lines inside a table cell are dropped.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no heading from a fence | `tests/test_plan_import_1279.py`, fence and spec-kit tests | pre-merge |
| O2 DOCX order and table rows | the same file, DOCX tests | pre-merge |
| O3 byte-order mark | the same file, byte-order mark test | pre-merge |
| O4 unchanged elsewhere | the existing import tests | pre-merge |

## Steps

1. Fences.
   - Add `tests/test_plan_import_1279.py` (all tests of this plan) and see it fail.
   - Move `_fenced` to `spec_sources.fenced_lines` with `unclosed` and the list-line
     opener; update both callers in `artifacts.py`.
   - Add `_has_deeper_ac_heading(headings)` from the inline `any(...)` and
     `markdown_headings`; use it in `_first_h1`, `parse_markdown` and the two spec-kit
     readers; add the fallback.
   → verify by the fence tests, `tests/test_spec_sources.py`, `tests/test_speckit_ingest.py`
     and `tests/test_ingest_artifacts.py`.
   Deps: none
   Traps: speckit keeps its own `_HEADING` regex (its group 1 is the title); use
   `markdown_headings` only to decide which lines count.
   Skills: none
2. DOCX in `document_loaders.py`: body-order walk in `_read_body`, `_append_row` for table
   rows, multi-cell and wrapped line indexes passed to `_infer_markdown_structure`, the title taken from the first line
   that is not a multi-cell row, and `bullet_criteria_rows`.
   → verify by the DOCX tests and `tests/test_document_loaders.py`.
   Deps: 1
   Traps: CI's ratchet blocks new mypy and ruff findings; annotate the nested walkers
   (`Any`), mark the lazy `Table` import `# noqa: PLC0415`, keep the walkers out of
   `extract_docx_text` (PLR0915), and do not reuse its `data` name.
   Skills: none
3. BOM: `approve_stage_markdown`, `ingest()`, `extract_text`, spec-kit `_read`, `artifacts._body`.
   → verify by the byte-order mark test.
   Deps: 1
   Traps: none
   Skills: none
4. `CHANGELOG.md`, Unreleased, Bug Fixes: "Plan import keeps every acceptance criterion: a
   `#` line inside a code fence is no longer a heading, DOCX tables stay where they stand
   (rows under an acceptance or requirements heading are criteria), and a UTF-8 byte-order mark no longer
   hides the first line (#1279)." No guide or API description describes this parsing.
   → verify by `git diff CHANGELOG.md`.
   Deps: 2, 3
   Traps: none
   Skills: none

## Post-merge

None. It reaches users with the next PFactory release.

## Tests

With a temporary `HOME`:

`pytest tests/test_plan_import_1279.py tests/test_spec_sources.py
tests/test_document_loaders.py tests/test_ingest_channels.py tests/test_speckit_ingest.py
tests/test_speckit_render.py tests/test_ingest_artifacts.py tests/test_ingest_approved.py
tests/test_plan_ingest_cfactory_channel.py` passes, and `ruff format --check` is clean on
the changed files.

## Rollback

Revert the commit. No data or schema changes. Plans already imported are not re-read.

## Deviations

## Evidence

- 1 red: `pytest tests/test_plan_import_1279.py` on dev → 27 failed, 20 passed
- 1: `pytest tests/test_plan_import_1279.py` → passed within the 1353
- 2: `pytest -n 4` on the related import and plan tests → 1353 passed
- 2: `ratchet_lint.py --base origin/dev` → no changed file regressed
- 3: `pytest tests/test_plan_import_1279.py` → passed
- 4: CHANGELOG.md
- O1: `pytest tests/test_plan_import_1279.py` → passed
- O2: `pytest tests/test_plan_import_1279.py` → passed
- O3: `pytest tests/test_plan_import_1279.py` → passed
- O4: `pytest -n 4` on the existing import tests → passed within the 1353

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 [blocker] markdown wrapper check can invert the fences of two separate blocks => fixed (apps/backend/spec_sources.py `_is_wrapper`; tests/test_plan_import_1279.py `test_only_a_whole_document_fence_is_unwrapped`)
- agy-plan r1 F2 one-cell DOCX `# ` escaping loses H1 titles and H1 section closers => fixed (apps/backend/plan/ingest/document_loaders.py `_read_body`: a one-cell `# ` line is escaped only when the document has a heading outside its tables; the remaining case is a known limit in the plan)
- agy-plan r1 F3 `AC#N:` lines in one unstyled cell collapse into one criterion => fixed (apps/backend/plan/ingest/document_loaders.py `_append_row`: a later `AC` id line is its own row, in one-cell and multi-cell rows). The side note on a whole spec in one unstyled cell is rejected as a regression: the old code gave that multi-line cell no inference after line 1 either (read from the code, not run); it is a known limit in the plan
- agy-plan r1 F4 tier 3 says three BOM read points, step 3 has five => fixed (plan/2026-12-25-1279-plan-import-loses-criteria.md, tiers)
- agy-diff r1: 3 findings
- agy-diff r1 F1 the wrapper check takes a code span or a prose line for a fence => fixed (apps/backend/spec_sources.py)
- agy-diff r1 F2 the second test case does not exercise the wrapper check => fixed (tests/test_plan_import_1279.py)
- agy-diff r1 F3 a line such as #123 counts as a heading => fixed (apps/backend/plan/ingest/document_loaders.py)
