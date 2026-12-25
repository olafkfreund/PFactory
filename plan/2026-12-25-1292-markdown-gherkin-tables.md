---
status: draft
issue: 1292
tiers:
  1: "standard — format detection for Markdown with code blocks, with regression tests"
  2: "standard — Markdown table rows as criteria, with regression tests"
  3: "light — changelog and guide lines"
reviewers:
  - agy (plan)  # look for an import that loses, gains or reorders criteria compared with today
  - agy (diff)  # a provider other than the implementer
files:
  - plan/2026-12-25-1292-markdown-gherkin-tables.md
  - apps/backend/spec_sources.py
  - apps/backend/plan/ingest/speckit.py
  - tests/test_plan_import_1292.py
  - CHANGELOG.md
  - guides/spec-sources.md
dependencies: []
---

# Plan: a Markdown plan stays Markdown, and table rows are criteria (#1292)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Why

Both cases of the issue reproduce on `dev` at `ad9f6f63`.

- `detect_format` searches the whole text for `Feature:` and `Scenario:`, code blocks
  included. A Markdown plan with a `gherkin` example is read by `parse_gherkin`: the
  Markdown criteria and the description are lost. The same fault exists for EARS: a code
  block full of "shall" lines turns the plan into EARS.
- `parse_markdown` reads only bullets and `AC#N:` lines. A pipe table under
  `## Acceptance Criteria` gives "no acceptance criteria found". A table right after a
  bullet is glued onto that bullet.

## Proposed outcome

- **O1.** A Markdown document with Markdown criteria stays Markdown whatever its code blocks hold.
- **O2.** Rows of a table under an acceptance or requirements heading become criteria.
- **O3.** A document that imports correctly today gives the same result.

## Design

All in `apps/backend/spec_sources.py`. It reuses `fenced_lines`, `_is_wrapper` and the
section rule from #1279.

Format. `.feature` is still Gherkin. Otherwise the current sniff (moved to `_sniff`) runs.
If it says Gherkin or EARS only because of lines inside a code block, `_stays_markdown`
decides, reading only lines outside code. The document is Markdown when it has one of:

- a bullet or a Criterion table row under an acceptance or requirements heading;
- a line starting `AC#N:` (a mention inside a sentence does not count);
- any table row under a heading with "acceptance" in it.

One veto: an "acceptance criteria" section (without one, any "acceptance" section) that holds
a code block and none of the first two keeps the sniffed format, because the block is the
criteria there. A sibling such as `## Acceptance Tests` does not veto a listed
`## Acceptance Criteria`. So a body that is only a
`gherkin` block, with or without a title, imports as today, also beside a data table, a
requirements list or a mention of `AC#3:`.

Tables. A table is a header line with `|`, a delimiter line, and the `|` lines after it.
It may not be in a code block (a ` ```markdown ` wrapper is not code). The header is never
a criterion. A row's criterion is its non-empty cells joined with ` | `, as for DOCX tables.
The delimiter pattern is matched with whitespace removed, so it cannot backtrack.

Tables only add to today's result:

- With bulleted criteria: only rows of a table with a column named Criterion, Criteria,
  Acceptance criterion or Acceptance criteria are added, in order with the bullets.
- Without bullets: `AC#N:` lines win, exactly as today. Only when there are none are table
  rows used: those of criteria tables, else of any table. Today such a document fails.
  An empty criteria table (header only) does not count.
- A criteria-table row with a cell equal to a bullet (ignoring case) is skipped: traceability
  tables repeat the bullets.
- Text after a criteria table goes to the description; it was glued onto the bullet before.
- The fenced re-read of the section runs only when neither bullets nor criteria rows exist.

Callers. `plan/ingest/speckit.py` passes `any_table=False` to `parse_markdown`: a spec-kit
"Key Entities" table under `## Requirements` imports without criteria today and must stay so.

"Requirement" is not a criteria column: traceability and version tables use it, and would
add duplicates or data to a plan that imports today.

Alternatives rejected:

- Every table row is a criterion: changes the two documents above.
- Skip code blocks in detection with no fallback: a document whose only criteria are in a
  `gherkin` block would stop importing.
- Ask `parse_markdown` whether it finds anything: it also reads bullets in code, `AC#N`
  mentions and data tables, so correct Gherkin imports would turn into Markdown.
- Treat any `.md` file as Markdown: does nothing for pasted text and issue bodies, and
  breaks a `.md` file that holds only Gherkin.
- A Markdown library: a new dependency for one table shape.

Changes of behaviour, for the owner to see:

- A plan with its own Markdown criteria and a `gherkin` block imports as Markdown; the
  scenarios stop being criteria (they stay in the description, or are dropped when the
  block is inside the criteria section). This includes a plan whose only Markdown criteria
  are bullets under `## Requirements`, for example "Python 3.12". The issue asks for it.
- A criteria table directly after a bullet is no longer glued onto the bullet.
- Still read as Gherkin or EARS, against the issue's wording: the acceptance criteria section
  holds the code block (also under an `### Example` subheading) and no bullet, `AC#N:` line or
  Criterion table, even with a table of other column names (`ID | Description`). Its rows are
  then not criteria. Counting any table there would turn a Gherkin body with a data table
  into Markdown (O3). The CHANGELOG and guide say so.

Risks, accepted:

- Beside bulleted criteria, a table with another column name (for example "Check" or
  "Requirement") is not read, as today. Directly after a bullet it is still glued to it:
  splitting it off would drop its content from the plan.
- Without bullets, one `AC#N:` mention still wins over a criteria table, as today.
- A heading such as "System Requirements" with only a data table used to fail; its rows
  are now criteria (not through the spec-kit importer).
- A row that paraphrases a bullet is not a repeat and is added from a criteria table.
- Without an "acceptance criteria" heading, a block under any "acceptance" heading that lists
  nothing still vetoes (for example `## Acceptance` plus `## Acceptance Tests`).
- `parse_markdown` still reads bullets and `AC#N` in code blocks inside the criteria
  section, as today. A Markdown plan that was read as Gherkin before can pick up such a
  line (for example a `*` step).
- A table with no header text above the delimiter, or rows without any `|`, is not read.
- DOCX and PDF extraction is unchanged: their text has no delimiter line.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 Markdown stays Markdown | `tests/test_plan_import_1292.py`, the Gherkin and shall code block tests | pre-merge |
| O2 table rows are criteria | the same file, table tests | pre-merge |
| O3 same result elsewhere | the existing import tests, and old against new over the repository's documents | pre-merge |

## Steps

1. `apps/backend/spec_sources.py:93-112` (`detect_format`): add `_sniff`, `_stays_markdown`
   and the code block fallback. Add the format tests to the new `tests/test_plan_import_1292.py`
   → verify by the tests below (red first).
   Deps: none
   Traps: the file has old ruff findings; do not reformat unrelated lines.
   Skills: none
2. `apps/backend/spec_sources.py:195-376` and `plan/ingest/speckit.py:201`: add `_code_lines` (shared with
   `markdown_headings`), `_table_rows` and the table handling in `parse_markdown`, with
   the table tests in the same file → verify by the tests below.
   Deps: 1
   Traps: the `fences=False` re-read must also read a table inside the fenced section.
   Skills: none
3. `CHANGELOG.md` (Unreleased, Bug Fixes) and `guides/spec-sources.md` (Markdown section):
   describe both changes → verify by reading the diff.
   Deps: 1, 2
   Traps: none
   Skills: none

## Post-merge

None.

## Tests

Run with a temporary `HOME`.

- `pytest tests/test_plan_import_1292.py` → all pass (41 tests; 20 fail before the change, the other
  21 pin today's results).
- `pytest tests/ --ignore=tests/docker -k "plan or ingest or spec" -n 4` → all pass.
- Old against new `ingest()` over every tracked `.md`, `.txt`, `.feature`, `.docx` and
  `.pdf` file outside `tests/docker` (not `CHANGELOG.md` or the guide), with and without
  the file name → no difference.
- `ruff check tests/test_plan_import_1292.py` and `mypy spec_sources.py` (also `--strict`) → clean.

## Rollback

Revert the commit. No data or schema change; stored plans are not re-read.

## Deviations

None yet.

## Evidence

Trial copy (planning, not the implementation): 173 passed for the 1292, 1279,
spec_sources, spec-kit ingest and content trust tests; 1730 passed, 14 skipped for the related selection; 1266 old against
new comparisons with no difference; mypy clean; ruff findings in `spec_sources.py` equal
to before.

## Review triage

Three reviewers on the first trial fix, all folded in: the fallback ignores code and weak
evidence; "Requirement" is no longer a criteria column; `AC#N` lines win without bullets;
the delimiter pattern no longer backtracks; the code guard has a failing test. Not taken:
splitting every table off a bullet (see risks).

Second check, folded in: the veto judges the "acceptance criteria" section; repeated rows are
skipped; the spec-kit caller reads no unnamed tables; no fenced re-read after criteria rows; an
empty criteria table hides nothing; text after a criteria table is kept. Not taken: counting an
unnamed table beside a block in the criteria section (stated under changes of behaviour).
