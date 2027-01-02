---
status: approved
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

- **O1.** A Markdown document with its criteria under an Acceptance Criteria heading or in
  `AC#N:` lines stays Markdown, whatever code blocks stand elsewhere.
- **O2.** Rows of a table under an acceptance or requirements heading become criteria, where
  the document gives no criteria in any other way.
- **O3.** A document that imports correctly today gives the same result.

## Design

All in `apps/backend/spec_sources.py`. It reuses `fenced_lines`, `_is_wrapper` and the
section rule from #1279.

Format. `.feature` is still Gherkin. Otherwise the current sniff (moved to `_sniff`) runs.
If it says Gherkin or EARS only because of lines inside a code block, `_stays_markdown`
decides. The document is Markdown when, outside code, it has one of:

- a bullet or a table row under an "Acceptance Criteria" heading;
- a line starting `AC#N:` (a mention inside a sentence does not count).

Bullets and tables under any other heading (`## Requirements`, `## Acceptance Testing`,
`## User Acceptance Sign-off`) never change the format.

One veto: the "acceptance criteria" section holds a code block with a `Scenario:` or "shall"
line. Then the sniffed format is kept, whatever stands around the block, because the block may
be the criteria (an intro bullet such as "All scenarios below pass:" is not one). When that
section lists nothing, or there is none, such a block under any "acceptance" heading vetoes
too. A sibling such as `## Acceptance Tests` does not veto a listed `## Acceptance Criteria`.
So a body that is only a `gherkin` block, with or without a title, imports as today, also
beside data tables, requirements bullets or a mention of `AC#3:` inside a sentence.

Tables. A table is a header line with `|`, a delimiter line, and the `|` lines after it.
The header is never a criterion. A row's criterion is its non-empty cells joined with ` | `,
as for DOCX tables. The delimiter pattern is matched with whitespace removed, so it cannot
backtrack.

One rule keeps today's imports unchanged: tables are read only where today gives no criteria
at all. The bullet loop, the fenced re-read of the section and the `AC#N:` fallback stay as
they are. Only when all three find nothing are the rows under an acceptance or requirements
heading used: those of criteria tables (a column named Criterion, Criteria, Acceptance
criterion or Acceptance criteria), else of any table. An empty criteria table does not count.

A table may not be in a code block (a ` ```markdown ` wrapper is not code). The exception
follows the existing heading rule: when the criteria section itself is fenced, or the whole
document is in a bare fence, and no table outside code gives a row, fenced tables are read.

Callers. `plan/ingest/speckit.py` passes `any_table=False` to `parse_markdown`: a spec-kit
"Key Entities" table under `## Requirements` imports without criteria today and must stay so.

Alternatives rejected:

- Every table row is a criterion: changes documents that import today.
- Add criteria-table rows beside bullets, skipping repeats: a traceability table after
  `- **AC#1:** text` (PFactory's own `to_markdown()` shape) or `- AC-1: text` does not
  compare equal, so criteria are doubled. Each fix needs another exception.
- Skip code blocks in detection with no fallback: a document whose only criteria are in a
  `gherkin` block would stop importing.
- Ask `parse_markdown` whether it finds anything: it also reads bullets in code, `AC#N`
  mentions and data tables, so correct Gherkin imports would turn into Markdown.
- Treat any `.md` file as Markdown: does nothing for pasted text and issue bodies, and
  breaks a `.md` file that holds only Gherkin.
- A Markdown library: a new dependency for one table shape.

Changes of behaviour, for the owner to see:

- Against the issue's wording: rows of a table beside bullets or an `AC#N:` line do not become
  criteria, and a table directly after a bullet stays glued to it (see Why). Both are today's
  results, kept so that no working import changes.
- A plan with its own Markdown criteria and a `gherkin` block imports as Markdown; the
  scenarios stop being criteria. They stay in the description, or are dropped from it when
  the block is under an acceptance or requirements heading. The issue asks for it.
- Still read as Gherkin or EARS, as today and against the issue's wording: a plan whose
  Markdown criteria are only bullets or tables under another heading (`## Requirements`,
  `## Acceptance`), and a plan whose Acceptance Criteria section itself holds the `Scenario:`
  or "shall" block (also under an `### Example` subheading), even with real bullets beside it.
  The second cannot be told from an intro bullet above the scenarios. The CHANGELOG and guide
  say so.
- Two shapes that import as Gherkin today change to Markdown, and the scenarios are lost as
  criteria: an intro bullet or table under `## Acceptance Criteria` with the block under a
  separate heading of the same or higher level, and a `gherkin` body with a line starting `AC#N:`
  (for example "AC#1: see the scenarios above"). Both look like the case the issue asks to fix.

Risks, accepted:

- A document with bullets or an `AC#N:` line never gets table rows, even from a Criterion
  table beside them. A table directly after a bullet is still glued onto it, as today.
- One `AC#N:` mention still wins over a criteria table, as today.
- A heading such as "System Requirements" with only a data table used to fail; its rows
  are now criteria (not through the spec-kit importer).
- A fenced example with an acceptance heading and a bullet still wins over a real table
  outside it, because today imports that bullet.
- When the criteria section is fenced, an example table under a fenced criteria heading is
  read only if no table outside code gives a row.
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

1. `apps/backend/spec_sources.py:93-111` (`detect_format`): add `_sniff`, `_stays_markdown`
   and the code block fallback. Add the format tests to the new `tests/test_plan_import_1292.py`
   → verify by the tests below (red first).
   Deps: none
   Traps: the file has old ruff findings; do not reformat unrelated lines.
   Skills: none
2. `apps/backend/spec_sources.py:195-376` (`markdown_headings` to the end of `parse_markdown`)
   and `apps/backend/plan/ingest/speckit.py:201`: add `_code_lines` (shared with
   `markdown_headings`), `_table_rows`, `_table_criteria` and the table step in
   `parse_markdown`, with the table tests in the same file → verify by the tests below.
   Deps: 1
   Traps: the `fences=False` re-read must also read a table inside the fenced section; a
   document in a bare fence has no heading outside code and must read its table; do not
   touch the bullet loop.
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

From the repository root:

- `pytest tests/test_plan_import_1292.py` → all pass (47 tests; 18 fail before the change, the
  other 29 pin today's results).
- `pytest tests/ --ignore=tests/docker -k "plan or ingest or spec" -n 4` → all pass.
- Old against new `ingest()` over every tracked `.md`, `.txt`, `.feature`, `.docx` and
  `.pdf` file outside `tests/docker` (not `CHANGELOG.md` or the guide), with and without
  the file name → no difference.
- `ruff check tests/test_plan_import_1292.py apps/backend/plan/ingest/speckit.py` → clean;
  `ruff check apps/backend/spec_sources.py` → no more findings than before.
- In `apps/backend`: `mypy spec_sources.py` (also `--strict`) → clean. `speckit.py` cannot be
  given to mypy by path (module found twice); CI's own mypy run covers it.

## Rollback

Revert the commit. No data or schema change; stored plans are not re-read.

## Deviations

- After the diff review, `_stays_markdown` treats every subheading of the
  Acceptance Criteria section as part of it, also one that itself names
  acceptance or requirements. A scenario block there keeps the old format.
- A table counts for the format only when it would also be read: not when any
  section holds bullets, also inside code, or the text mentions `AC#N:`.

## Evidence

- 1 red: `pytest tests/test_plan_import_1292.py` with dev's code → 18 failed, 29 passed (the 29 pin today's results)
- 1: `pytest tests/test_plan_import_1292.py` → 47 passed
- 2: `pytest -k "plan or ingest or spec"` over the suite without the docker, helm, postgres and rmux folders → 1742 passed, 2 skipped
- 3: 2c04d16a
- O1: `pytest tests/test_plan_import_1292.py` → 47 passed
- O2: `pytest tests/test_plan_import_1292.py` → 47 passed
- O3: `old against new over the repository's documents` → 1276 comparisons, 0 differences
- O3: `ratchet on the branch` → no changed file regressed
- 1 red: `pytest tests/test_plan_import_1292.py` with the first and the second round's code → 4 failed, 49 passed; then 2 failed, 53 passed
- 1: `pytest tests/test_plan_import_1292.py tests/test_spec_sources.py tests/test_plan_import_1279.py` after both reviews → 131 passed
- O3: `old against new over the repository documents, after both reviews` → 1278 comparisons, 0 differences
- O3: `pytest -k "plan or ingest or spec"` after both reviews → 1750 passed, 2 skipped

## Review triage

- agy-plan r1: 4 findings
- agy-plan r1 F1 table in a bare-fenced document is not read => fixed (apps/backend/spec_sources.py: fenced tables are read when no heading is outside code; tests/test_plan_import_1292.py::test_a_table_is_read_in_a_wrapped_document)
- agy-plan r1 F2 traceability table after ID-prefixed or bold bullets doubles criteria => fixed (apps/backend/spec_sources.py: tables are read only where the bullets, the fenced re-read and the AC#N lines find nothing; the bullet loop is as today; tests ::test_exported_markdown_with_a_traceability_table_reads_back_the_same and ::test_a_document_with_bullets_reads_as_before)
- agy-plan r1 F3 text after a criteria table is underspecified => fixed (apps/backend/spec_sources.py: the rule is removed and the bullet loop and description are as today; plan/2026-12-25-1292-markdown-gherkin-tables.md)
- agy-plan r1 F4 wrong line numbers, and speckit.py missing from ruff/mypy => fixed (plan/2026-12-25-1292-markdown-gherkin-tables.md Tests: ruff covers speckit.py, and mypy by path is noted as not possible for it). Line numbers rejected: at the worktree HEAD the parse_markdown call is at speckit.py:201, and parse_markdown ends at spec_sources.py:376
- agy-diff r1: 5 findings
- agy-diff r1 F1 [blocker] scenarios under a subheading that names acceptance are lost beside an intro bullet => fixed (tests/test_plan_import_1292.py::test_a_block_under_a_subheading_of_the_criteria_keeps_its_scenarios)
- agy-diff r1 F2 the long-spaces test never reaches the table code => fixed (tests/test_plan_import_1292.py)
- agy-diff r1 F3 the table-in-code test never reaches the table code => fixed (tests/test_plan_import_1292.py)
- agy-diff r1 F4 a criteria table that is not read still switches the format => fixed (tests/test_plan_import_1292.py::test_a_table_that_is_not_read_does_not_replace_the_scenarios)
- agy-diff r1 F5 no test for the AC#N line rule => fixed (tests/test_plan_import_1292.py::test_an_ac_line_keeps_markdown_unless_a_block_may_be_the_criteria)
- agy-diff r2: 2 findings
- agy-diff r2 F1 [blocker] a table that is not read because of a bullet in code or an inline AC mention still switches the format => fixed (tests/test_plan_import_1292.py::test_a_table_that_is_not_read_does_not_replace_the_scenarios)
- agy-diff r2 F2 the evidence still names the first test count => fixed (plan/2026-12-25-1292-markdown-gherkin-tables.md)
