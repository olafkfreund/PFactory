"""Plan import keeps every criterion: code fences, DOCX tables, BOM (#1279)."""

import io

import pytest
from docx import Document

from plan.ingest.artifacts import _body
from plan.ingest.channels import ingest_bytes, ingest_text
from plan.ingest.document_loaders import extract_docx_text, extract_text
from plan.ingest.speckit import _read, parse_spec, parse_tasks
from plan.stage_machine import approve_stage_markdown
from spec_sources import ingest, parse_markdown


def _texts(spec):
    return [c.text for c in spec.criteria]


def _starts(spec):
    return [c.text.split()[0] for c in spec.criteria]


@pytest.mark.parametrize(
    ("opening", "closing"),
    [("```bash", "```"), ("~~~", "~~~"), ("````md\n```", "```\n````")],
)
def test_hash_line_in_a_fence_is_not_a_heading(opening, closing):
    spec = parse_markdown(
        f"# T\n\n## Acceptance Criteria\n- one\n{opening}\n# run it\n{closing}\n- two\n- three\n"
    )
    assert _starts(spec) == ["one", "two", "three"]


def test_title_and_section_are_not_taken_from_a_fence():
    spec = parse_markdown(
        "```\n# run it\n## Requirements\n- fake\n```\n# Real\n\n## Acceptance Criteria\n- one\n"
    )
    assert (spec.title, _texts(spec)) == ("Real", ["one"])


def test_an_unclosed_fence_hides_nothing():
    spec = parse_markdown("## Notes\n```\n## Acceptance Criteria\n- one\n")
    assert _texts(spec) == ["one"]


def test_a_document_wrapped_in_one_fence_still_imports():
    spec = parse_markdown("```markdown\n# T\n## Acceptance Criteria\n- one\n```\n")
    assert (spec.title, _starts(spec)) == ("T", ["one"])  # as before


def test_spec_kit_readers_skip_fenced_comments():
    doc = "## Tasks\n- T1: one\n```sh\n# run it\n```\n- T2: two\n"
    assert [t for t, _ in parse_tasks(doc)] == ["T1", "T2"]
    spec = parse_spec("```\n# run it\n```\n## Overview\ntext\n", feature="f")
    assert spec.title == "Overview"


def _docx(build):
    document = Document()
    build(document)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def _table(owner, rows):
    table = owner.add_table(rows=len(rows), cols=len(rows[0]))
    for row, values in zip(table.rows, rows, strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    return table


def test_docx_table_above_the_criteria_stays_above():
    def build(d):
        _table(d, [["Version", "Author"], ["0.1", "Jo"]])
        d.add_heading("Acceptance Criteria", level=2)
        d.add_paragraph("User can log in", style="List Bullet")
        d.add_paragraph("User can log out", style="List Bullet")

    spec = ingest(extract_docx_text(_docx(build)))
    assert _texts(spec) == ["User can log in", "User can log out"]
    assert "Version | Author" in spec.description


@pytest.mark.parametrize("level", [1, 2])
def test_docx_criteria_table_stays_in_its_section(level):
    def build(d):
        d.add_heading("Acceptance Criteria", level=level)
        d.add_paragraph("AC1 login", style="List Bullet")
        _table(d, [["ID", "Criterion"], ["AC2", "Lock"], ["AC3", "Session expires"]])
        d.add_heading("Out of scope", level=level)
        d.add_paragraph("SSO", style="List Bullet")

    spec = ingest(extract_docx_text(_docx(build)))
    assert _texts(spec) == ["AC1 login", "AC2 | Lock", "AC3 | Session expires"]


def test_docx_table_inside_a_cell_is_kept_in_place():
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        outer = _table(d, [["AC1", "outer"]])
        _table(outer.cell(0, 1), [["AC2", "inner"]])
        d.add_heading("Notes", level=2)

    spec = ingest(extract_docx_text(_docx(build)))
    assert _starts(spec) == ["AC1", "AC2"]


def test_unstyled_docx_keeps_its_title_after_a_leading_table():
    def build(d):
        _table(d, [["Version", "Author"]])
        d.add_paragraph("Login spec")
        d.add_paragraph("1. Acceptance Criteria")
        _table(d, [["AC1", "one"]])

    spec = ingest(extract_docx_text(_docx(build)))
    assert (spec.title, _texts(spec)) == ("Login spec", ["AC1 | one"])


@pytest.mark.parametrize(
    "body", ["## Acceptance Criteria\n- one\n", "# T\n\n## Acceptance Criteria\n- one\n"]
)
def test_a_byte_order_mark_changes_nothing(body):
    plain = ingest_bytes(body.encode(), filename="a.md")
    for plan in (
        ingest_bytes(body.encode("utf-8-sig"), filename="a.md"),
        ingest_text("\ufeff" + body, source_channel="agent"),
    ):
        assert (plan.title, plan.criteria) == (plain.title, plain.criteria)


def test_a_fence_opened_on_a_list_line_closes():
    spec = parse_markdown(
        "## Acceptance Criteria\n- ```bash\n  make\n  ```\n- two\n"
        "## Out of scope\n- SSO\n## Notes\n```\nx\n```\n"
    )
    assert len(spec.criteria) == 2


@pytest.mark.parametrize(
    "body",
    [
        "- a\n```python\n# c\n```\n## Requirements\n- b\n",
        "- ```a``` works\n```python\n# c\n```\n## Requirements\n- b\n",
        "- AC#1: a\n- AC#2: b\n- plain\n",
    ],
)
def test_a_markdown_wrapper_fence_is_not_code(body):
    spec = parse_markdown(f"```markdown\n# T\n## Acceptance Criteria\n{body}```\n")
    assert spec.title == "T"
    assert len(spec.criteria) == (2 if "python" in body else 3)


def test_an_unclosed_fence_keeps_the_section_after_it():
    spec = parse_markdown("## Requirements\n- zero\n## Notes\n```\n## Acceptance Criteria\n- one\n")
    assert _texts(spec) == ["zero", "one"]


def test_an_ears_title_is_not_taken_from_a_fence():
    spec = ingest("```\n# run it\n```\n# Real\nWhen x, the system shall y.\nThe system shall z.\n")
    assert spec.title == "Real"


@pytest.mark.parametrize("bullet", [True, False])
def test_docx_hash_column_header_is_not_a_heading(bullet):
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        if bullet:
            d.add_paragraph("first", style="List Bullet")
        _table(d, [["#", "Criterion"], ["1", "login works"]])
        if bullet:
            d.add_paragraph("last", style="List Bullet")

    expected = ["first", "1 | login works", "last"] if bullet else ["1 | login works"]
    assert _texts(ingest(extract_docx_text(_docx(build)))) == expected


@pytest.mark.parametrize("cell", ["Given a user\n\nThen lock", "run:\n# then check"])
def test_docx_cell_with_several_lines_stays_whole(cell):
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        _table(d, [["AC1", cell], ["AC2", "b"]])
        _table(d, [[cell]])

    texts = _texts(ingest(extract_docx_text(_docx(build))))
    one_line = " ".join(cell.split()).replace("# ", "\\# ")
    assert texts[:2] == [f"AC1 | {one_line}", "AC2 | b"]
    assert len(texts) == 3 and texts[2].split()[-1] == cell.split()[-1]


def test_docx_rows_after_a_fence_in_the_section_are_criteria():
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        for line in ("```", "# c", "```"):
            d.add_paragraph(line)
        _table(d, [["AC2", "a"], ["AC3", "b"]])

    assert _texts(ingest(extract_docx_text(_docx(build))))[-2:] == ["AC2 | a", "AC3 | b"]


def test_unstyled_docx_laid_out_in_a_table_keeps_its_headings():
    def build(d):
        _table(d, [["Feature spec"], ["4. Acceptance Criteria"], ["AC1 login"], ["AC2 logout"]])

    spec = ingest(extract_docx_text(_docx(build)))
    assert spec.title == "Feature spec"
    assert _texts(spec) == ["AC1 login", "AC2 logout"]


def test_unstyled_docx_title_row_of_a_layout_table_opens_the_section():
    def build(d):
        _table(d, [["Acceptance Criteria", ""], ["AC1", "a"]])

    assert _texts(ingest(extract_docx_text(_docx(build)))) == ["AC1 | a"]


def test_unstyled_docx_data_row_is_not_a_heading():
    def build(d):
        d.add_paragraph("Login spec")
        d.add_paragraph("1. Acceptance Criteria")
        _table(d, [["1. Scope", "x"], ["AC1", "one"]])

    assert _texts(ingest(extract_docx_text(_docx(build))))[-1] == "AC1 | one"


def test_docx_table_nested_in_a_merged_cell_is_read_once():
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        outer = _table(d, [["a", "b"]])
        merged = outer.cell(0, 0).merge(outer.cell(0, 1))
        _table(merged, [["nested one"]])

    texts = _texts(ingest(extract_docx_text(_docx(build))))
    assert texts.count("nested one") == 1


def test_a_byte_order_mark_in_the_other_readers(tmp_path):
    doc = "## Tasks\n- T1: one\n"
    path = tmp_path / "tasks.md"
    path.write_bytes(doc.encode("utf-8-sig"))
    assert _read(path) == doc
    assert extract_text(doc.encode("utf-8-sig"), filename="a.md") == doc
    assert _body("\ufeff---\nstatus: draft\n---\n# T\n") == "# T\n"


def test_a_byte_order_mark_does_not_survive_stage_approval():
    approved = approve_stage_markdown("\ufeff## Acceptance Criteria\n- one\n")
    assert _texts(ingest(approved)) == ["one"]


def test_docx_one_cell_list_keeps_each_item():
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        cell = d.add_table(rows=1, cols=1).cell(0, 0)
        cell.add_paragraph("Users can log in", style="List Bullet")
        cell.add_paragraph("Users can log out", style="List Bullet")

    spec = ingest(extract_docx_text(_docx(build)))
    assert _texts(spec) == ["Users can log in", "Users can log out"]


def test_docx_layout_cell_with_typed_headings_still_imports():
    def build(d):
        _table(d, [["## Acceptance Criteria\n- one\n## Out of scope\n- sso"]])

    assert _texts(ingest(extract_docx_text(_docx(build)))) == ["one"]


@pytest.mark.parametrize(
    "doc",
    [
        "```\n## Acceptance Criteria\n- one, see AC#1: x\n```\n",
        "```text\n## Acceptance Criteria\n- one, see AC#1: x\n```\n\nAC#9: extra\n",
        "# T\n```\n## Acceptance Criteria\n- one, see AC#1: x\n```\n",
    ],
)
def test_a_fenced_criteria_section_wins_over_inline_ac_lines(doc):
    assert _starts(parse_markdown(doc))[0] == "one,"


def test_a_spec_kit_file_in_a_bare_fence_keeps_its_title():
    spec = parse_spec("```\n# Login\n## Requirements\n- must lock\n```\n", feature="f")
    assert spec.title == "Login"


def test_a_list_line_that_only_mentions_a_fence_opens_none():
    spec = parse_markdown(
        "## Acceptance Criteria\n- ``` opens a code block\n\n"
        "## Out of scope\n- SSO\n\n```\nx\n```\n"
    )
    assert len(spec.criteria) == 1


def test_only_a_whole_document_fence_is_unwrapped():
    # starts with one ```markdown block and ends with another block
    spec = parse_markdown(
        "```markdown\n## Acceptance Criteria\n- example\n```\n"
        "# T\n## Acceptance Criteria\n- one\n```\ny\n```\n"
    )
    assert (spec.title, len(spec.criteria), _starts(spec)[0]) == ("T", 1, "one")


def test_docx_one_line_cells_keep_typed_h1_headings():
    def build(d):
        _table(d, [["# Feature"], ["## Acceptance Criteria"]])
        d.add_paragraph("one", style="List Bullet")
        _table(d, [["# Out of scope"]])
        d.add_paragraph("sso", style="List Bullet")

    spec = ingest(extract_docx_text(_docx(build)))
    assert (spec.title, _texts(spec)) == ("Feature", ["one"])


def test_docx_cell_with_subheadings_keeps_its_typed_h1():
    def build(d):
        _table(d, [["## Acceptance Criteria\n- one\n# Out of scope\n- sso"]])

    assert _texts(ingest(extract_docx_text(_docx(build)))) == ["one"]


@pytest.mark.parametrize("styled", [True, False])
def test_docx_one_cell_ac_lines_stay_separate(styled):
    def build(d):
        if styled:
            d.add_heading("Acceptance Criteria", level=2)
        else:
            d.add_paragraph("Login spec")
            d.add_paragraph("1. Acceptance Criteria")
        _table(d, [["AC#1: login\nAC#2: logout"]])

    assert len(ingest(extract_docx_text(_docx(build))).criteria) == 2


@pytest.mark.parametrize(
    ("heading", "cell"),
    [
        (True, "AC#1: a\nAC#2: b\n\nAC#3: c"),
        (False, "AC#1: a\nAC#2: b\n\nAC#3: c"),
        (True, "- a\n- b\n- c"),
    ],
)
def test_docx_lines_in_one_cell_of_a_row_stay_separate(heading, cell):
    def build(d):
        if heading:
            d.add_heading("Acceptance Criteria", level=2)
        _table(d, [["Login", cell]])

    assert len(_texts(ingest(extract_docx_text(_docx(build))))) == 3


@pytest.mark.parametrize("code", ["# npm start", "run:\n# then check"])
def test_docx_code_cell_does_not_close_the_criteria_section(code):
    def build(d):
        d.add_heading("Acceptance Criteria", level=2)
        d.add_paragraph("a", style="List Bullet")
        _table(d, [[code]])
        d.add_paragraph("b", style="List Bullet")

    texts = _texts(ingest(extract_docx_text(_docx(build))))
    assert (texts[0], texts[-1]) == ("a", "b")
