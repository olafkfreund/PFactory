"""Generic acceptance-criteria ingestion — decouple from AIFactory (#40).

PFactory's Planner reads ``context/aifactory_spec.md`` — a markdown spec
whose acceptance criteria it turns into a lane-tagged test plan. Until now
that file could only come from an AIFactory ``spec.md`` snapshot, which
caps adoption to AIFactory users (epic #33, decision DEC-001: PFactory is
a standalone product with AIFactory as the wedge).

This module ingests **any** acceptance-criteria source — plain markdown,
Gherkin ``.feature`` files, or EARS-notation requirements — and normalises
it into the same canonical spec markdown the pipeline already consumes. A
team with no AIFactory can point PFactory at a `.feature` or a markdown AC
list and get a triaged test report.

Pipeline seam: :func:`write_spec_markdown` drops a normalised spec at
``context/aifactory_spec.md`` so the existing Planner path is unchanged.

Pure + dependency-light (regex + string handling only).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class SpecFormat(str, Enum):
    """A supported acceptance-criteria source format."""

    MARKDOWN = "markdown"
    GHERKIN = "gherkin"
    EARS = "ears"


class SpecSourceError(ValueError):
    """Raised when a source can't be parsed into any acceptance criteria.

    Verified safe to return to the client verbatim (Factory#718): every raise
    site in this module is a developer-written literal, never an inner
    exception. See ``client_errors.client_error``.
    """

    @property
    def client_message(self) -> str:
        return str(self)


@dataclass(frozen=True)
class AcceptanceCriterion:
    """One acceptance criterion, with a stable ``AC#N`` id."""

    id: str
    text: str


@dataclass(frozen=True)
class NormalizedSpec:
    """A source-neutral spec the Planner can consume."""

    title: str
    description: str
    criteria: tuple[AcceptanceCriterion, ...]
    source_format: SpecFormat

    def to_markdown(self) -> str:
        """Render the canonical ``aifactory_spec.md`` shape.

        The Planner extracts ``AC#N`` markers from this section (see
        ``prompts/planner.md``), so the heading + ``AC#N:`` prefixes are
        the contract.
        """
        lines = [f"# {self.title}", ""]
        if self.description:
            lines += [self.description.strip(), ""]
        lines += ["## Acceptance Criteria", ""]
        for ac in self.criteria:
            lines.append(f"- **{ac.id}:** {ac.text}")
        lines.append("")
        lines.append(f"> Ingested from a {self.source_format.value} source by PFactory.")
        return "\n".join(lines) + "\n"


# ── format detection ───────────────────────────────────────────────────

_GHERKIN_FEATURE = re.compile(r"^\s*Feature:", re.MULTILINE)
_GHERKIN_SCENARIO = re.compile(r"^\s*Scenario(?: Outline)?:", re.MULTILINE)
# EARS templates: "<...> shall <...>", "When <x>, the <y> shall <z>", etc.
_EARS_SHALL = re.compile(r"\bshall\b", re.IGNORECASE)


def detect_format(text: str, *, filename: str | None = None) -> SpecFormat:
    """Best-effort format detection from filename + content."""
    if filename and filename.lower().endswith(".feature"):
        return SpecFormat.GHERKIN
    found = _sniff(text)
    if found is SpecFormat.MARKDOWN:
        return found
    lines = text.splitlines()
    code = _code_lines(lines)
    prose = "\n".join(ln for ln, c in zip(lines, code, strict=True) if not c)
    # Only a code block says Gherkin or EARS: the document stays Markdown if
    # its Markdown lists criteria of its own (#1292).
    if _sniff(prose) is not found and _stays_markdown(lines, code):
        return SpecFormat.MARKDOWN
    return found


def _stays_markdown(lines: list[str], code: list[bool]) -> bool:
    """True when the text outside code blocks lists acceptance criteria.

    A bullet or table row under an "Acceptance Criteria" heading, or a line
    starting "AC#N:". Not when that section (if it lists none, any "acceptance"
    section) holds a code block with "Scenario:" or "shall" lines: the block may
    be the criteria, whatever stands around it.
    """
    headings = markdown_headings(lines)
    deeper = _has_deeper_ac_heading(headings)
    rows = _table_rows(lines, code)
    in_section, depth, name = False, 0, ""
    # Level of the open "Acceptance Criteria" heading; its subheadings stay inside.
    ac_level = 0
    ac_bullets = ac_rows = ac_line = False
    # parse_markdown reads rows only without these, and it looks inside code too.
    bullets, inline = False, any(_AC_INLINE.search(ln) for ln in lines)
    # One entry per block that may be the criteria: is it under "acceptance criteria"?
    blocks: set[bool] = set()
    for i, (ln, h) in enumerate(zip(lines, headings, strict=True)):
        bullets |= bool(in_section and not h and _BULLET.match(ln))
        if h:
            in_section, depth, nested = _ac_section_state(
                h, in_section=in_section, section_depth=depth, title_may_open=not deeper
            )
            if not nested:
                name = h.group(2).lower()
            level = len(h.group(1))
            if not ac_level or level <= ac_level:
                ac_level = level if in_section and "acceptance criteria" in name else 0
        elif code[i]:
            says = _GHERKIN_SCENARIO.match(ln) or _EARS_SHALL.search(ln)
            if says and (ac_level or (in_section and "acceptance" in name)):
                blocks.add(bool(ac_level))
        else:
            ac_line |= bool(_AC_INLINE.match(ln.lstrip(" \t-*+")))
            ac_bullets |= bool(ac_level and in_section and _BULLET.match(ln))
            ac_rows |= bool(ac_level and rows.get(i, ("",))[0])
    listed = ac_bullets or (ac_rows and not bullets and not inline)
    return (listed or ac_line) and not (True in blocks if listed else blocks)


def _sniff(text: str) -> SpecFormat:
    if _GHERKIN_FEATURE.search(text) and _GHERKIN_SCENARIO.search(text):
        return SpecFormat.GHERKIN
    # EARS if a clear majority of non-empty, non-heading lines use "shall".
    content_lines = [
        ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    ]
    if content_lines:
        shall = sum(1 for ln in content_lines if _EARS_SHALL.search(ln))
        if shall >= 2 and shall / len(content_lines) >= 0.5:
            return SpecFormat.EARS
    return SpecFormat.MARKDOWN


# ── helpers ────────────────────────────────────────────────────────────


# ── lists PFactory writes itself (#1359) ──────────────────────────────
#
# One reversible rule for every writer and reader: each later line of an item is
# indented by the item indent, a blank line stays empty, and the reader removes
# exactly that. The frontmatter line says a file was written this way; other files
# are read as Markdown that a person wrote.

LIST_MARKER = "criteria_format: indented"
_ITEM_INDENT = "  "  # the width of "- "


def item_text(text: str) -> str:
    """The text of one item, as it is written after "- "."""
    first, *rest = text.replace("\r\n", "\n").split("\n")
    return "\n".join([first, *(_ITEM_INDENT + ln if ln.strip() else "" for ln in rest)])


def is_marked_list(text: str) -> bool:
    front = re.match(r"\A\ufeff?---\n(.*?)\n---\n", text, re.DOTALL)
    return front is not None and LIST_MARKER in front[1].split("\n")


def read_marked_items(text: str, heading: str, *, indent: str = "") -> list[str]:
    """The items under the last ``## heading`` of a marked file.

    ``indent`` is what the whole section is indented by.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    starts = [i for i, ln in enumerate(lines) if ln.rstrip() == f"## {heading}"]
    if not starts:
        return []
    items: list[str] = []
    blank = 0
    for raw in lines[starts[-1] + 1 :]:
        if raw.startswith("## "):
            break
        line = raw.removeprefix(indent)
        if not line.strip():
            blank += 1
        elif line.startswith("- "):
            items.append(line[2:])
            blank = 0
        elif items:
            items[-1] += "\n" * (blank + 1) + line.removeprefix(_ITEM_INDENT)
            blank = 0
    return items


def _marked_criteria(text: str) -> list[str]:
    """The criteria of a document PFactory wrote; [] for any other."""
    return read_marked_items(text, "Acceptance Criteria") if is_marked_list(text) else []


def _number(criteria: list[str]) -> list[AcceptanceCriterion]:
    """Assign stable ``AC#N`` ids to non-empty criterion strings."""
    return [
        AcceptanceCriterion(id=f"AC#{i}", text=t.strip())
        for i, t in enumerate((c for c in criteria if c.strip()), start=1)
    ]


# A fence may open on a list line ("- ```sh"); it never closes on one.
_FENCE = re.compile(r"^\s*((?:(?:[-*+]|\d+[.)])\s+)?)(`{3,}|~{3,})(.*)$")


def _opens_fence(match: re.Match[str]) -> bool:
    # CommonMark: a backtick fence's info string has no backtick, so
    # "```a``` then b" is a code span, not a fence (#1197).
    if match.group(2)[0] == "`" and "`" in match.group(3):
        return False
    # "- ``` opens a block" is prose about a fence
    return not (match.group(1) and len(match.group(3).split()) > 1)


def fenced_lines(lines: list[str], *, unclosed: bool = True) -> list[bool]:
    """True for each fence line and each line inside a code fence (#1115).

    A fence opens with three or more backticks or tildes and closes only on a
    line of the same character, at least as long, with nothing after it. A
    backtick run does not open a fence when the rest of its line has a backtick.
    A fence that never closes runs to the end; ``unclosed=False`` reads it as text.
    """
    marks: list[bool] = []
    opening = ""
    start = 0
    for i, line in enumerate(lines):
        match = _FENCE.match(line)
        if not opening:
            if match and not _opens_fence(match):
                match = None
            opening = match.group(2) if match else ""
            start = i
            marks.append(bool(match))
        else:
            marks.append(True)
            if (
                match
                and not match.group(1)
                and match.group(2)[0] == opening[0]
                and len(match.group(2)) >= len(opening)
                and not match.group(3).strip()
            ):
                opening = ""
    if opening and not unclosed:
        marks[start:] = [False] * (len(marks) - start)
    return marks


def _is_wrapper(lines: list[str]) -> bool:
    """True when the whole document is one ```markdown (or ```md) fence.

    A block inside it opens with an info string or another fence; the first bare
    fence that can close the wrapper must be the last line.
    """
    first = re.match(r"^\s*(`{3,}|~{3,})\s*(?:markdown|md)\s*$", lines[0], re.IGNORECASE)
    if not first:
        return False
    wrapper, inner = first.group(1), ""
    for i, line in enumerate(lines[1:], 1):
        match = _FENCE.match(line)
        if not match:
            continue
        prefix, run, info = match.group(1), match.group(2), match.group(3).strip()
        closing = inner or wrapper
        if not prefix and not info and run[0] == closing[0] and len(run) >= len(closing):
            if not inner:
                return i == len(lines) - 1
            inner = ""
        elif not inner and _opens_fence(match):
            inner = run
    return False


def _code_lines(lines: list[str]) -> list[bool]:
    """The lines that are code. A ```markdown fence around the whole document is not."""
    scan = list(lines)
    filled = [i for i, ln in enumerate(scan) if ln.strip()]
    if filled and _is_wrapper([scan[i] for i in filled]):
        scan[filled[0]] = scan[filled[-1]] = ""
    return fenced_lines(scan, unclosed=False)


def markdown_headings(lines: list[str]) -> list[re.Match[str] | None]:
    """The heading match per line; a "#" line inside a code fence is not one.

    A ```markdown fence around the whole document is not code. Neither are
    fences that would leave the document with no heading at all.
    """
    code = _code_lines(lines)
    found = [None if c else _HEADING.match(ln) for ln, c in zip(lines, code, strict=True)]
    return found if any(found) else [_HEADING.match(ln) for ln in lines]


def _first_h1(text: str, default: str, *, fences: bool = True) -> str:
    lines = text.splitlines()
    headings = markdown_headings(lines) if fences else [_HEADING.match(ln) for ln in lines]
    for ln, heading in zip(lines, headings, strict=True):
        s = ln.strip()
        if heading is not None and s.startswith("# "):
            return s[2:].strip()
    return default


_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
_HEADING = re.compile(r"^\s*(#{1,6})\s+(.*\S)\s*$")
_AC_INLINE = re.compile(r"\bAC\s*#?\s*\d+\s*[:.\-]\s*(.*\S)", re.IGNORECASE)
_AC_HEADING_WORDS = ("acceptance criteria", "acceptance", "requirements")


_CODE_INDENT = 4  # Markdown: columns of a tab stop, and of indented code


def _indent(line: str) -> int:
    wide = line.expandtabs(_CODE_INDENT)
    return len(wide) - len(wide.lstrip())


def _has_deeper_ac_heading(headings: list[re.Match[str] | None]) -> bool:
    """True when a heading below level 1 names the acceptance criteria."""
    return any(
        m and len(m.group(1)) > 1 and any(w in m.group(2).lower() for w in _AC_HEADING_WORDS)
        for m in headings
    )


def _ac_section_state(
    heading: re.Match[str],
    *,
    in_section: bool,
    section_depth: int,
    title_may_open: bool,
) -> tuple[bool, int, bool]:
    """Decide what a heading does to the acceptance-criteria section.

    Returns ``(in_section, section_depth, is_subheading)``. A *subheading* is
    one nested inside an open section: it keeps the section open (PFactory#718)
    and is prose, not a section boundary.
    """
    depth = len(heading.group(1))
    names_ac = any(w in heading.group(2).lower() for w in _AC_HEADING_WORDS)
    if names_ac and (depth > 1 or title_may_open):
        return True, depth, False
    if in_section and depth > section_depth:
        return True, section_depth, True
    return False, section_depth, False


def bullet_criteria_rows(lines: list[str], rows: dict[int, bool]) -> None:
    """Bullet the table rows that stand under an acceptance-criteria heading."""
    headings = markdown_headings(lines)
    deeper = _has_deeper_ac_heading(headings)
    in_section, depth = False, 0
    for i, h in enumerate(headings):
        if h:
            in_section, depth, _ = _ac_section_state(
                h, in_section=in_section, section_depth=depth, title_may_open=not deeper
            )
        elif in_section and i in rows and not rows[i] and not lines[i].startswith("- "):
            lines[i] = f"- {lines[i]}"


# ── markdown ───────────────────────────────────────────────────────────

# Matched with all whitespace removed: "\s*" groups here backtrack quadratically.
_TABLE_RULE = re.compile(r"^\|?:?-+:?(?:\|:?-+:?)*\|?$")
_CELL_BREAK = re.compile(r"(?<!\\)\|")
# A column header that says the table lists the criteria.
_CRITERIA_COLUMNS = frozenset(
    {"criterion", "criteria", "acceptance criterion", "acceptance criteria"}
)


def _cells(line: str) -> list[str]:
    parts = (c.strip().replace("\\|", "|") for c in _CELL_BREAK.split(line))
    return [c for c in parts if c]


def _table_rows(lines: list[str], code: list[bool]) -> dict[int, tuple[str, bool]]:
    """Line index of each pipe-table line -> (criterion text, is a criteria table).

    The text is "" for the header and delimiter rows.
    """
    rows: dict[int, tuple[str, bool]] = {}
    in_table = named = False
    for i, ln in enumerate(lines):
        if code[i] or "|" not in ln or _BULLET.match(ln) or _HEADING.match(ln):
            in_table = False
        elif in_table:
            rows[i] = " | ".join(_cells(ln)), named
        elif _TABLE_RULE.match("".join(ln.split())) and i and "|" in lines[i - 1]:
            named = any(c.strip("*_` ").lower() in _CRITERIA_COLUMNS for c in _cells(lines[i - 1]))
            rows[i - 1] = rows[i] = "", named
            in_table = True
    return rows


def _table_criteria(
    lines: list[str],
    headings: list[re.Match[str] | None],
    code: list[bool],
    *,
    any_table: bool,
) -> list[str]:
    """Table rows in the criteria section: of criteria tables, else of any table."""
    rows = _table_rows(lines, code)
    deeper = _has_deeper_ac_heading(headings)
    named: list[str] = []
    other: list[str] = []
    in_section, depth = False, 0
    for i, h in enumerate(headings):
        if h:
            in_section, depth, _ = _ac_section_state(
                h, in_section=in_section, section_depth=depth, title_may_open=not deeper
            )
        elif in_section:
            row, is_named = rows.get(i, ("", False))
            if row:
                (named if is_named else other).append(row)
    return named or (other if any_table else [])


def _first_table_criteria(
    lines: list[str],
    headings: list[re.Match[str] | None],
    every: list[re.Match[str] | None],
    *,
    fences: bool,
    any_table: bool,
) -> list[str]:
    code = _code_lines(lines)
    # A fenced criteria section, or a whole document in a bare fence.
    unmask = not fences or not any(h and not c for h, c in zip(every, code, strict=True))
    masks = [code, [False] * len(lines)] if unmask else [code]
    found = (_table_criteria(lines, headings, m, any_table=any_table) for m in masks)
    return next(filter(None, found), [])


def parse_markdown(
    text: str, *, title: str | None = None, fences: bool = True, any_table: bool = True
) -> NormalizedSpec:
    """Parse acceptance criteria from a markdown doc.

    Strategy (first that yields ≥1 criterion wins):
      1. Bullets/numbered items under an "Acceptance Criteria" /
         "Acceptance" / "Requirements" heading.
      2. Any ``AC#N: ...`` inline lines anywhere in the doc.
      3. The rows of a table under such a heading (#1292): those of a table
         with a "Criterion" or "Criteria" column, else of any table (not with
         ``any_table=False``). The header row is a label, never a criterion.
         A document that step 1 or 2 reads never gets rows added.

    Everything that is *not* the title heading and not the acceptance-criteria
    section becomes ``description`` (PFactory#385). The prose sections of a spec
    are part of the requirement — a plan that carries only the AC list silently
    narrows the contract, and the implementer cannot tell the difference between
    "the factory understood the rest" and "the rest was thrown away".
    """
    lines = text.splitlines()
    # A "#" line inside a code fence is a comment, not a heading (#1279).
    every = [_HEADING.match(ln) for ln in lines]
    headings = markdown_headings(lines) if fences else every
    given_title = title
    title = title or _first_h1(text, "Untitled spec", fences=fences)

    # A document *titled* "… Requirements & Acceptance Criteria" is not one
    # giant acceptance-criteria section: its real AC section is a heading
    # further down. Letting the title open the section swallows every prose
    # line above that heading, because in-section non-bullet text is dropped.
    # Only fall back to the title when nothing deeper opens a section.
    deeper_ac_heading = _has_deeper_ac_heading(headings)

    # 1) collect bullets under an acceptance heading; everything else is prose
    criteria: list[str] = []
    prose: list[str] = []
    in_section = False
    section_depth = 0  # heading level that opened the AC section
    title_seen = False
    continuing = False  # inside a bullet whose text may wrap onto later lines
    column: int | None = None  # where the open item's text starts, None: no open item
    gap = ""  # the blank lines since the item's last line
    code = _code_lines(lines) if fences else [False] * len(lines)
    for ln, h, fenced in zip(lines, headings, code, strict=True):
        b = _BULLET.match(ln)
        if in_section and not continuing and column is not None and ln.strip():
            # Markdown: after a blank line, a line indented as far as the item's text
            # still belongs to the item, four more columns make it code. It is kept as
            # it stands: it is often an exact output.
            deeper = _indent(ln) - column
            if deeper >= 0 and (not b or fenced or deeper >= _CODE_INDENT):
                criteria[-1], gap = f"{criteria[-1]}{gap}\n{ln}", ""
                continue
            column = None
        if h:
            # Real specs group their criteria by requirement -- "### PROF-001 —
            # Display Name" under "## Acceptance Criteria". Every heading used
            # to re-decide whether the section was open, so such a sub-heading
            # closed it; since it precedes the first bullet, the document
            # parsed to zero criteria and was rejected as having none at all
            # (PFactory#718). Only a heading at the same level or shallower
            # ends the section now.
            in_section, section_depth, is_subheading = _ac_section_state(
                h,
                in_section=in_section,
                section_depth=section_depth,
                title_may_open=not deeper_ac_heading,
            )
            column = None
            is_title_heading = not title_seen and len(h.group(1)) == 1
            title_seen = title_seen or is_title_heading
            if is_subheading or (not in_section and not is_title_heading):
                prose.append(ln)
            continue
        if in_section:
            if b:
                criteria.append(b.group(1))
                continuing = True
                column, gap = len(ln[: b.start(1)].expandtabs(_CODE_INDENT)), ""
            elif not ln.strip():
                # A blank line ends the wrapped text. Without this, prose sitting
                # under the AC bullets would be glued onto the last criterion.
                continuing = False
                gap += "\n"
            elif continuing and criteria:
                # A wrapped bullet (PFactory#510). This branch did not exist, so
                # the continuation was silently dropped and the criterion kept
                # only its first line — losing the half that carries the
                # assertion. Live example: "the gateway generates a UUID4 and"
                # was the whole stored criterion; "returns it in the response
                # header" was gone, so the AC asserted nothing testable.
                criteria[-1] = f"{criteria[-1]} {ln.strip()}"
            continue
        prose.append(ln)

    if not criteria and any(
        e and not h and any(w in e.group(2).lower() for w in _AC_HEADING_WORDS)
        for e, h in zip(every, headings, strict=True)
    ):
        # The criteria section itself is fenced; read it as before.
        return parse_markdown(text, title=given_title, fences=False, any_table=any_table)

    # 2) fall back to inline AC#N markers. Those lines stay in the prose too:
    # duplicating them costs nothing, whereas a second exclusion pass would
    # risk dropping a line that merely mentions an AC.
    criteria = criteria or [m.group(1) for m in map(_AC_INLINE.search, lines) if m]

    # 3) tables, only where the two ways above found nothing: a document that
    # imported before gives the same result (#1292).
    if not criteria:
        criteria = _first_table_criteria(lines, headings, every, fences=fences, any_table=any_table)

    acs = _number(_marked_criteria(text) or criteria)
    if not acs:
        raise SpecSourceError(
            "no acceptance criteria found — add an '## Acceptance Criteria' "
            "section with bullets, or 'AC#N: ...' lines."
        )
    return NormalizedSpec(
        title=title,
        description="\n".join(prose).strip(),
        criteria=tuple(acs),
        source_format=SpecFormat.MARKDOWN,
    )


# ── gherkin ────────────────────────────────────────────────────────────


def parse_gherkin(text: str, *, title: str | None = None) -> NormalizedSpec:
    """Parse a Gherkin ``.feature`` — one acceptance criterion per Scenario.

    Each criterion is ``<Scenario name> — <Given/When/Then steps joined>``.
    """
    feature_title = title
    description_parts: list[str] = []
    criteria: list[str] = []
    cur_name: str | None = None
    cur_steps: list[str] = []
    _STEP = re.compile(r"^\s*(Given|When|Then|And|But)\b\s*(.*)$", re.IGNORECASE)

    def _flush() -> None:
        nonlocal cur_name, cur_steps
        if cur_name is not None:
            steps = "; ".join(s for s in cur_steps if s)
            criteria.append(f"{cur_name} — {steps}" if steps else cur_name)
        cur_name, cur_steps = None, []

    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("Feature:"):
            feature_title = feature_title or s[len("Feature:") :].strip()
            continue
        if s.startswith(("Scenario:", "Scenario Outline:")):
            _flush()
            cur_name = s.split(":", 1)[1].strip()
            continue
        step = _STEP.match(s)
        if step and cur_name is not None:
            cur_steps.append(f"{step.group(1).lower()} {step.group(2).strip()}".strip())
        elif cur_name is None and s and not s.startswith(("#", "@", "Background:")):
            description_parts.append(s)
    _flush()

    acs = _number(criteria)
    if not acs:
        raise SpecSourceError("no Gherkin Scenario blocks found.")
    return NormalizedSpec(
        title=feature_title or "Untitled feature",
        description=" ".join(description_parts).strip(),
        criteria=tuple(acs),
        source_format=SpecFormat.GHERKIN,
    )


# ── EARS ───────────────────────────────────────────────────────────────

# EARS line shapes (Mavin et al.): ubiquitous / event / state / option /
# unwanted-behaviour — all contain "shall". We also accept a leading bullet.
_EARS_LINE = re.compile(
    r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?((?:When|While|Where|If)\b.*\bshall\b.*"
    r"|The\b.*\bshall\b.*|.*\bshall\b.*)$",
    re.IGNORECASE,
)


def parse_ears(text: str, *, title: str | None = None) -> NormalizedSpec:
    """Parse EARS-notation requirements — each ``shall`` line is a criterion.

    Lines that are not requirements become ``description`` (PFactory#385), for
    the same reason as :func:`parse_markdown`: the surrounding prose is part of
    the contract and must reach the implementer.
    """
    title = title or _first_h1(text, "Untitled requirements")
    criteria: list[str] = []
    prose: list[str] = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        m = _EARS_LINE.match(s)
        if m:
            criteria.append(m.group(1).strip())
        else:
            prose.append(ln)

    acs = _number(criteria)
    if not acs:
        raise SpecSourceError("no EARS requirements found — expected lines containing 'shall'.")
    return NormalizedSpec(
        title=title,
        description="\n".join(prose).strip(),
        criteria=tuple(acs),
        source_format=SpecFormat.EARS,
    )


# ── unified entry points ───────────────────────────────────────────────

_PARSERS = {
    SpecFormat.MARKDOWN: parse_markdown,
    SpecFormat.GHERKIN: parse_gherkin,
    SpecFormat.EARS: parse_ears,
}


def ingest(
    text: str,
    *,
    fmt: SpecFormat | None = None,
    filename: str | None = None,
    title: str | None = None,
) -> NormalizedSpec:
    """Normalise any AC source into a :class:`NormalizedSpec`.

    ``fmt`` forces a format; otherwise it is auto-detected.
    """
    text = (text or "").removeprefix("\ufeff")  # a BOM hides a heading on line 1
    if not text.strip():
        raise SpecSourceError("empty source.")
    fmt = fmt or detect_format(text, filename=filename)
    return _PARSERS[fmt](text, title=title)


def ingest_file(
    path: Path, *, fmt: SpecFormat | None = None, title: str | None = None
) -> NormalizedSpec:
    """Ingest from a file, using its name for format detection."""
    p = Path(path)
    return ingest(p.read_text(), fmt=fmt, filename=p.name, title=title)


def write_spec_markdown(spec: NormalizedSpec, context_dir: Path) -> Path:
    """Write ``spec.to_markdown()`` to ``<context_dir>/aifactory_spec.md``.

    This is the pipeline seam: after writing, the Planner consumes the file
    exactly as it would an AIFactory snapshot. Returns the written path.
    """
    context_dir = Path(context_dir)
    context_dir.mkdir(parents=True, exist_ok=True)
    dst = context_dir / "aifactory_spec.md"
    dst.write_text(spec.to_markdown())
    return dst


if __name__ == "__main__":  # pragma: no cover - operator ingestion CLI
    # Ingest a non-AIFactory acceptance-criteria file into a spec's context.
    #   python spec_sources.py login.feature --context <spec_dir>/context
    #   python spec_sources.py reqs.md --format ears        # print only
    import argparse as _argparse
    import sys as _sys

    _ap = _argparse.ArgumentParser(
        description="Normalise a markdown / Gherkin / EARS acceptance-criteria "
        "source into PFactory's canonical spec markdown.",
    )
    _ap.add_argument("source", help="path to the AC source file")
    _ap.add_argument(
        "--format",
        choices=[f.value for f in SpecFormat],
        help="force a source format (default: auto-detect)",
    )
    _ap.add_argument("--title", help="override the spec title")
    _ap.add_argument("--context", help="write aifactory_spec.md into this context dir")
    _args = _ap.parse_args()

    try:
        _spec = ingest_file(
            Path(_args.source),
            fmt=SpecFormat(_args.format) if _args.format else None,
            title=_args.title,
        )
    except (SpecSourceError, OSError) as _exc:
        print(f"error: {_exc}", file=_sys.stderr)
        _sys.exit(2)

    print(
        f"# {_spec.title}  ({_spec.source_format.value}, "
        f"{len(_spec.criteria)} acceptance criteria)",
        file=_sys.stderr,
    )
    if _args.context:
        _dst = write_spec_markdown(_spec, Path(_args.context))
        print(f"wrote {_dst}", file=_sys.stderr)
    else:
        print(_spec.to_markdown())
