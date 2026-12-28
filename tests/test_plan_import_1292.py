"""Plan import: Markdown with a Gherkin block stays Markdown; table rows are criteria (#1292)."""

import pytest

from plan.ingest.speckit import parse_spec
from spec_sources import SpecFormat, ingest

GHERKIN = """```gherkin
Feature: Login
  Scenario: valid credentials
    Given a user
    Then a session exists
```"""
SCENARIO = "valid credentials — given a user; then a session exists"


def _texts(spec):
    return [c.text for c in spec.criteria]


def test_markdown_with_a_gherkin_block_stays_markdown():
    criteria = "## Acceptance Criteria\n\n- Lock after 5 tries"
    doc = f"# Login\n\nWhy.\n\n{criteria}\n\n## Example\n\n{GHERKIN}\n"
    spec = ingest(doc, filename="plan.md")
    assert (spec.source_format, spec.title) == (SpecFormat.MARKDOWN, "Login")
    assert _texts(spec) == ["Lock after 5 tries"]
    assert "Why." in spec.description and "Feature: Login" in spec.description


def test_markdown_with_a_code_block_of_shall_lines_stays_markdown():
    code = "```\nit shall a\nit shall b\nit shall c\nit shall d\n```"
    spec = ingest(f"# T\n## Acceptance Criteria\n- one\n\n## Log\n{code}\n")
    assert (spec.source_format, _texts(spec)) == (SpecFormat.MARKDOWN, ["one"])


@pytest.mark.parametrize(
    "doc",
    [GHERKIN, f"# Login\n\n{GHERKIN}\n", f"## Acceptance Criteria\n\n{GHERKIN}\n"],
    ids=["only-a-block", "titled-block", "block-as-criteria"],
)
def test_a_document_whose_only_criteria_are_gherkin_still_imports(doc):
    spec = ingest(doc)
    assert (spec.source_format, _texts(spec)) == (SpecFormat.GHERKIN, [SCENARIO])


SCENARIOS = f"# T\n\n## Scenarios\n\n{GHERKIN}\n\n"
INTRO = "# T\n\n## Acceptance Criteria\n\n- All scenarios below pass:\n"


@pytest.mark.parametrize(
    "doc",
    [
        SCENARIOS + "## User Acceptance Sign-off\n\n| Name | Role |\n|---|---|\n| Ann | PO |\n",
        SCENARIOS + "## User Acceptance Testing\n\n- QA signs off\n",
        SCENARIOS + "## Non-functional Requirements\n\n- Python 3.12\n",
        f"{INTRO}{GHERKIN}\n",
        f"{INTRO}\n{GHERKIN}\n",
        f"{INTRO}\n### Scenarios\n\n{GHERKIN}\n",
    ],
    ids=["sign-off-table", "uat-bullet", "requirements", "intro-glued", "intro", "intro-nested"],
)
def test_gherkin_scenarios_are_not_replaced_by_other_lines(doc):
    spec = ingest(doc)
    assert (spec.source_format, _texts(spec)) == (SpecFormat.GHERKIN, [SCENARIO])


@pytest.mark.parametrize(
    "table",
    [
        "| ID | Criterion |\n|----|-----------|\n| AC1 | Login works |\n| AC2 | a \\| b |\n",
        "ID | Criterion\n:--- | ---:\nAC1 | Login works\nAC2 | a \\| b\n",
    ],
    ids=["outer-pipes", "bare"],
)
def test_table_rows_under_the_criteria_heading_are_criteria(table):
    spec = ingest(
        f"# T\n\n## Acceptance Criteria\n\n{table}\n## Notes\n\n| k | v |\n|---|---|\n| x | y |\n"
    )
    assert _texts(spec) == ["AC1 | Login works", "AC2 | a | b"]
    assert "| x | y |" in spec.description


def test_a_table_in_a_code_block_is_not_criteria():
    code = "```\n| Criterion |\n|---|\n| b |\n```"
    doc = f"## Acceptance Criteria\n\n{code}\n\n| What |\n|---|\n| c |\n"
    assert _texts(ingest(doc)) == ["c"]


def test_a_fenced_criteria_section_with_a_table_is_read():
    doc = "# T\n\n```\n## Acceptance Criteria\n| a |\n|---|\n| b |\n```\n"
    assert _texts(ingest(doc)) == ["b"]


TRACE = "\n| ID | Criterion | Status |\n|---|---|---|\n| AC#1 | Log in | Planned |\n"


def test_exported_markdown_with_a_traceability_table_reads_back_the_same():
    exported = ingest("# T\n## Acceptance Criteria\n- Log in\n").to_markdown()
    assert _texts(ingest(exported + TRACE)) == _texts(ingest(exported))


@pytest.mark.parametrize(
    "doc, expected",
    [
        (f"## Acceptance Criteria\n- AC-1: Log in\n{TRACE}", ["AC-1: Log in"]),
        (f"## Requirements\n- first\n\n| Criterion |\n|---|\n| second |\n{TRACE}", ["first"]),
        (
            "## Acceptance Criteria\n- first\n| Criterion |\n|---|\n| b |\n",
            ["first | Criterion | |---| | b |"],
        ),
        (f"```\n## Acceptance Criteria\n- Log in\n{TRACE}```\n", ["Log in"]),
    ],
    ids=["id-prefixed", "criteria-table", "no-blank-line", "bare-fence"],
)
def test_a_document_with_bullets_reads_as_before(doc, expected):
    assert _texts(ingest(doc)) == expected


@pytest.mark.parametrize("fence", ["", "```\n", "```markdown\n"], ids=["none", "bare", "markdown"])
def test_a_table_is_read_in_a_wrapped_document(fence):
    close = "```\n" if fence else ""
    doc = f"{fence}# T\n## Acceptance Criteria\n| a |\n|---|\n| b |\n{close}"
    assert _texts(ingest(doc)) == ["b"]


@pytest.mark.parametrize(
    "rows, expected",
    [
        ("| 401 | denied |", ["login works"]),
        ("| AC#1: Lock | yes |", ["login works"]),
    ],
)
def test_ac_lines_win_over_an_unnamed_table(rows, expected):
    doc = f"## Acceptance Criteria\nAC#1: login works\n\n| a | b |\n|---|---|\n{rows}\n"
    assert _texts(ingest(doc))[:1] == expected


def test_every_row_of_a_table_is_a_criterion():
    doc = "## Acceptance Criteria\n\n| What | Who |\n|---|---|\n| Lock | all |\n| Expire | all |\n"
    assert _texts(ingest(doc)) == ["Lock | all", "Expire | all"]


def test_a_table_of_criteria_with_a_gherkin_example_stays_markdown():
    doc = f"## Acceptance Criteria\n\n| What |\n|---|\n| Lock |\n\n## Example\n{GHERKIN}\n"
    spec = ingest(doc)
    assert (spec.source_format, _texts(spec)) == (SpecFormat.MARKDOWN, ["Lock"])


BLOCK = f"## Acceptance Criteria\n\n{GHERKIN}\n"
STAR = GHERKIN.replace("\n```", "\n    * a step\n```")


@pytest.mark.parametrize(
    "doc",
    [
        f"This extends AC#3: the old login.\n\n{GHERKIN}\n",
        f"{BLOCK}\n## Requirements\n- Uses Postgres\n",
        f"{BLOCK}\n| Error | Code |\n|---|---|\n| denied | 401 |\n",
        f"# T\n\n{GHERKIN}\n\n## Requirements\n\n| Name | Value |\n|---|---|\n| PORT | 80 |\n",
        f"## Acceptance Criteria\n\n{STAR}\n",
    ],
    ids=["ac-mention", "requirements-bullet", "table-by-block", "data-table", "star-step"],
)
def test_weak_markdown_does_not_replace_gherkin_criteria(doc):
    spec = ingest(doc)
    assert spec.source_format == SpecFormat.GHERKIN
    assert [t.split(";")[0] for t in _texts(spec)] == ["valid credentials — given a user"]


def test_ac_labels_in_a_gherkin_block_keep_every_scenario():
    steps = "  Scenario: AC#1: ok\n    Given a\n  Scenario: bad\n    Given b"
    doc = f"```gherkin\nFeature: L\n{steps}\n```\n"
    spec = ingest(doc)
    assert (spec.source_format, len(spec.criteria)) == (SpecFormat.GHERKIN, 2)


@pytest.mark.parametrize(
    "table, expected",
    [
        ("| Requirement | Version |\n|---|---|\n| python | 3.12 |", ["login works"]),
        ("| Criterion | S |\n|---|---|\n| lock | ok |", ["login works"]),
        ("| Check | P |\n|---|---|\n| AC#2: out | P1 |", ["login works", "out | P1 |"]),
    ],
    ids=["requirement-table", "criteria-table", "ac-in-table"],
)
def test_ac_lines_are_kept_beside_a_table(table, expected):
    doc = f"AC#1: login works\n\n## Requirements\n\n{table}\n"
    assert _texts(ingest(doc)) == expected


def test_a_long_run_of_spaces_does_not_stall_the_import():
    table = "| Criterion |\n|---|\n| Lock |\n"
    doc = "## Acceptance Criteria\n\na|b\n" + " " * 200_000 + "|x\n\n" + table
    assert _texts(ingest(doc)) == ["Lock"]


@pytest.mark.parametrize(
    "criteria",
    ["- Lock", "| Criterion |\n|---|\n| Lock |", "| What |\n|---|\n| Lock |"],
    ids=["bullet", "criteria-table", "other-table"],
)
@pytest.mark.parametrize("sibling", ["Acceptance Tests", "Acceptance scenarios"])
def test_a_block_under_a_sibling_acceptance_heading_keeps_markdown(criteria, sibling):
    spec = ingest(f"## Acceptance Criteria\n\n{criteria}\n\n## {sibling}\n\n{GHERKIN}\n")
    assert (spec.source_format, _texts(spec)) == (SpecFormat.MARKDOWN, ["Lock"])


def test_a_data_table_in_another_section_does_not_replace_gherkin_criteria():
    spec = ingest(f"{BLOCK}\n## Acceptance Notes\n\n| k | v |\n|---|---|\n| x | y |\n")
    assert spec.source_format == SpecFormat.GHERKIN


def test_a_criteria_table_is_preferred_to_a_data_table():
    data = "| Code | Meaning |\n|---|---|\n| 401 | denied |"
    empty = "| Criterion |\n|---|"
    named = "| Criterion |\n|---|\n| Lock |"
    assert _texts(ingest(f"## Acceptance Criteria\n\n{data}\n\n{named}\n")) == ["Lock"]
    assert _texts(ingest(f"## Acceptance Criteria\n\n{empty}\n\n{data}\n")) == ["401 | denied"]


@pytest.mark.parametrize(
    "header, expected", [("| Entity | Note |", []), ("| Criterion | Note |", ["User | person"])]
)
def test_a_spec_kit_data_table_is_not_criteria(header, expected):
    doc = f"# F\n## Requirements\n### Key Entities\n{header}\n|---|---|\n| User | person |\n"
    assert _texts(parse_spec(doc, feature="f")) == expected


@pytest.mark.parametrize("inner", ["Acceptance Scenarios", "Acceptance Tests", "Requirements"])
def test_a_block_under_a_subheading_of_the_criteria_keeps_its_scenarios(inner):
    intro = "## Acceptance Criteria\n\n- All scenarios below pass:"
    spec = ingest(f"{intro}\n\n### {inner}\n\n{GHERKIN}\n")
    assert (spec.source_format, _texts(spec)) == (SpecFormat.GHERKIN, [SCENARIO])


@pytest.mark.parametrize(
    "other",
    [
        "## Requirements\n\n- Python 3.12",
        "## Requirements\n\n```\n- in code\n```",
        "Covers AC#1: login.",
    ],
    ids=["bullet", "bullet-in-code", "inline-mention"],
)
def test_a_table_that_is_not_read_does_not_replace_the_scenarios(other):
    table = "| Criterion |\n|---|\n| Lock |"
    spec = ingest(f"{other}\n\n## Acceptance Criteria\n\n{table}\n\n## Example\n\n{GHERKIN}\n")
    assert (spec.source_format, _texts(spec)) == (SpecFormat.GHERKIN, [SCENARIO])


@pytest.mark.parametrize(
    ("heading", "expected"),
    [("Example", SpecFormat.MARKDOWN), ("Acceptance Tests", SpecFormat.GHERKIN)],
)
def test_an_ac_line_keeps_markdown_unless_a_block_may_be_the_criteria(heading, expected):
    spec = ingest(f"# T\n\nAC#1: Lock\n\n## {heading}\n\n{GHERKIN}\n")
    assert spec.source_format == expected
