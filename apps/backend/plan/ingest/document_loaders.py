"""PDF / DOCX document loaders for plan ingestion (issue #2).

PFactory accepts uploaded project plans as ``docx``, ``pdf``, or ``markdown``.
The existing :mod:`spec_sources` module already normalises *text* sources
(markdown / Gherkin / EARS) into a :class:`~spec_sources.NormalizedSpec`. This
module adds the missing binary loaders: it flattens a PDF or DOCX to plain text
and hands that text to the same parsers, so one upload path serves every format.

Design notes:
  * **Lazy imports.** ``pypdf`` / ``python-docx`` are imported inside the
    extractor functions so the rest of the backend (and text-only ingestion)
    never pays for them and they stay optional at import time.
  * **DOCX → markdown.** Word paragraph *styles* carry structure that flat text
    loses. We map ``Heading N`` paragraphs to ``#``-level headings and list
    paragraphs to ``-`` bullets, so a Word plan with an "Acceptance Criteria"
    heading and a bulleted list round-trips into the markdown shape
    :func:`spec_sources.parse_markdown` understands.
  * **Bytes-first.** :func:`extract_text` works on raw bytes + a filename, so the
    portal upload route (issue #4) can ingest an in-memory upload without
    touching disk; :func:`load_document_text` is the path-based convenience.
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from spec_sources import NormalizedSpec, SpecFormat, bullet_criteria_rows, ingest

__all__ = [
    "DocumentLoadError",
    "extract_docx_text",
    "extract_pdf_text",
    "extract_text",
    "ingest_document",
    "load_document_text",
]

# Suffixes whose bytes are already text — decoded as UTF-8 and parsed directly.
TEXT_SUFFIXES: frozenset[str] = frozenset(
    {".md", ".markdown", ".txt", ".text", ".feature", ".rst", ""}
)
# Binary document suffixes this module can flatten to text.
DOCUMENT_SUFFIXES: frozenset[str] = frozenset({".pdf", ".docx"})


class DocumentLoadError(ValueError):
    """Raised when a document can't be read or yields no extractable text.

    Verified safe to return to the client verbatim (Factory#718): every raise
    site below now describes only the caller's own filename/type/path, or a
    static sentence -- none interpolates a caught exception's text (pypdf /
    python-docx raise a wide, unreviewed variety of messages on malformed
    input, which is why ``except Exception as exc`` further down deliberately
    stops at ``type(exc).__name__`` instead of ``exc``). See
    ``client_errors.client_error``.
    """

    @property
    def client_message(self) -> str:
        return str(self)


# ── extractors ─────────────────────────────────────────────────────────


def extract_pdf_text(data: bytes) -> str:
    """Extract text from PDF bytes, one page per block, joined by newlines."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - environment guard
        raise DocumentLoadError(
            "PDF ingestion needs the 'pypdf' package (pip install pypdf)."
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # pypdf raises a variety of read errors
        # Factory#718: pypdf's own message is not reviewed for what it reveals
        # (it can echo internal object state) -- only its class name crosses
        # the boundary; the full exception is still on `from exc`'s chain for
        # whatever logs the eventual HTTPException.
        raise DocumentLoadError(f"could not read PDF ({type(exc).__name__})") from exc
    return "\n".join(pages).strip()


_HEADING_LEVEL = re.compile(r"heading\s+(\d+)", re.IGNORECASE)

# Fallback shapes for a DOCX whose paragraphs carry no Heading/List styles.
# A section label opening with a number or a letter: "4. Acceptance Criteria",
# "A) Scope". The prefix must start the line -- "Section 2 - Scope" is prose to
# this pattern, not a heading.
_NUMBERED_HEADING = re.compile(r"^(?:\d+|[A-Z])[.)]\s+(\S.*)$")
# A criterion line: an id like "AC-PROF-001-01" / "AC#3" / "AC 3" / "AC1", or a
# bare Gherkin clause. Either shape means "this is an item", not prose. The id
# alternatives are deliberately tight: a looser "AC" prefix swallows any word
# starting with those letters and containing a digit -- "ACME1", "ACCOUNT-2" --
# and turns it into an acceptance criterion that asserts nothing.
_CRITERION_LINE = re.compile(r"^(?:AC[\s#-]*\d|AC-[A-Za-z]+-\d|Given\b)", re.IGNORECASE)
# A heading is a short standalone label; anything longer is a sentence that
# merely happens to start with a number.
_MAX_HEADING_CHARS = 80
# A group label that introduces the criteria for one requirement:
# "PROF-002 — Profile Photo". It is a heading, not a criterion -- bulleting it
# invents an acceptance criterion that asserts nothing, and leaving it as bare
# text glues it onto the previous bullet as a wrapped continuation.
_GROUP_LABEL = re.compile("^[A-Z]{2,}-\\d+\\s*[\u2014\u2013\\-:]\\s*\\S")


# First-row cells that label a criteria table's columns, so it is not a criterion.
_COLUMN_LABELS = frozenset(
    {
        "#",
        "id",
        "no",
        "ac",
        "criterion",
        "criteria",
        "acceptance criteria",
        "acceptance criterion",
        "ac id",
        "description",
        "requirement",
        "requirements",
        "priority",
        "status",
        "notes",
        "ref",
        "expected result",
    }
)


def _infer_markdown_structure(lines: list[str], multi: set[int], wrapped: set[int]) -> list[str]:
    """Re-impose markdown structure on style-less DOCX paragraphs (#717).

    :func:`extract_docx_text` reads structure from Word paragraph *styles*. A
    document that was written with direct formatting -- bold and font size
    rather than the Heading and List styles -- has every paragraph as
    ``Normal``, so the style pass yields no headings and no bullets and
    :func:`spec_sources.parse_markdown` then reports "no acceptance criteria
    found" about a document whose criteria are plainly there. That is how most
    ``.docx`` files exported from chat assistants and Google Docs arrive, so it
    is the common case, not the edge one.

    Applied only when the style pass produced nothing, so a properly styled
    document keeps its own structure untouched.
    """
    out: list[str] = []
    title_at = next((i for i, ln in enumerate(lines) if ln and i not in multi | wrapped), None)
    for i, ln in enumerate(lines):
        if not ln or i in wrapped or (i in multi and not _CRITERION_LINE.match(ln)):
            out.append(ln)
            continue
        heading = _NUMBERED_HEADING.match(ln)
        # A numbered *heading* is a short standalone label ("4. Acceptance
        # Criteria"), not a numbered sentence -- length is what separates them,
        # and a criterion shape wins outright so "1. Given I ..." stays a bullet.
        if (
            heading
            and len(ln) <= _MAX_HEADING_CHARS
            and not _CRITERION_LINE.match(heading.group(1))
        ):
            out.append(f"## {heading.group(1)}")
        elif _CRITERION_LINE.match(ln):
            out.append(f"- {ln}")
        elif _GROUP_LABEL.match(ln) and len(ln) <= _MAX_HEADING_CHARS:
            # Deeper than the "## <section>" above it, so it subdivides the
            # acceptance-criteria section instead of ending it (#718).
            out.append(f"### {ln}")
        elif i == title_at:
            out.append(f"# {ln}")
        else:
            out.append(ln)
    return out


def _is_layout(cells: list[Any]) -> bool:
    """True for a one-cell row holding Word lists or headings."""
    return len(cells) == 1 and any(
        p.style and re.match(r"list|heading|title", p.style.name or "", re.IGNORECASE)
        for p in cells[0].paragraphs
        if p.text.strip()
    )


def _append_row(
    cells: list[str], lines: list[str], rows: dict[int, bool], wrapped: set[int]
) -> None:
    """Add the lines of a table row: cells joined with "|", no blank lines."""
    kept = ("\n".join(s.strip() for s in t.splitlines() if s.strip()) for t in cells)
    parts = " | ".join(kept).split("\n")
    wrapped.update(range(len(lines) + 1, len(lines) + len(parts)))
    # an "AC..." line is its own item, as line 1 is
    for j, s in enumerate(parts[1:], len(lines) + 1):
        if s[:2].upper() == "AC" and _CRITERION_LINE.match(s):
            rows[j] = False
    if len(cells) > 1:  # a data row never holds a heading ("#" column label)
        parts = [f"\\{s}" if re.match(r"#{1,6}\s", s) else s for s in parts]
    lines.extend(parts)


def _read_body(doc: Any, table_type: type) -> tuple[list[str], dict[int, bool], set[int], set[int]]:
    """The lines of a DOCX body in document order, and which of them are table rows."""
    lines: list[str] = []
    rows: dict[int, bool] = {}  # line index of a table row -> is a column-label row
    multi: set[int] = set()  # rows of two or more cells: never a heading or title
    wrapped: set[int] = set()  # later lines of a one-cell row

    def _walk(container: Any) -> None:
        # Body order: a table belongs to the section it stands in (#1279).
        for block in container.iter_inner_content():
            if isinstance(block, table_type):
                _walk_table(block)
                continue
            text = block.text.strip()
            if not text:
                continue
            style = (block.style.name or "").lower() if block.style else ""
            heading = _HEADING_LEVEL.search(style)
            if style.startswith("title"):
                lines.append(f"# {text}")
            elif heading:
                level = min(int(heading.group(1)), 6)
                lines.append(f"{'#' * level} {text}")
            elif "list" in style:
                lines.append(f"- {text}")
            else:
                lines.append(text)

    def _walk_table(table: Any) -> None:
        lines.append("")  # a blank line keeps rows out of the bullet above
        seen: set[Any] = set()
        for n, row in enumerate(table.rows):
            # a merged cell is listed once for each column it spans
            cells = list({c._tc: c for c in row.cells}.values())
            filled = [c.text for c in cells if c.text.strip()]
            if _is_layout(cells):  # read as body
                seen.add(cells[0]._tc)
                _walk(cells[0])
                continue
            if filled:
                label = n == 0 and all(
                    " ".join(t.split()).lower() in _COLUMN_LABELS for t in filled
                )
                rows[len(lines)] = label
                if len(filled) > 1:
                    multi.add(len(lines))
                _append_row(filled, lines, rows, wrapped)
            for cell in cells:
                if cell._tc not in seen:
                    seen.add(cell._tc)
                    for nested in cell.tables:
                        _walk_table(nested)
        lines.append("")

    _walk(doc)
    # Beside headings of the document's own, a "# " line in a table
    # is a code comment. Without them it is kept as typed.
    table = rows.keys() | wrapped
    if any(re.match(r"#{1,6}\s", ln) for i, ln in enumerate(lines) if i not in table):
        for i in table:
            if re.match(r"#\s", lines[i]):
                lines[i] = f"\\{lines[i]}"
    return lines, rows, multi, wrapped


def extract_docx_text(data: bytes) -> str:
    """Extract text from DOCX bytes, reconstructing markdown from paragraph styles.

    ``Heading N`` → ``#``×N heading; any ``List*`` style → ``-`` bullet; a table
    row is one ``a | b`` line where the table stands, and a ``-`` bullet inside
    an acceptance-criteria section. The result feeds
    :func:`spec_sources.parse_markdown`.
    """
    try:
        from docx import Document
        from docx.table import Table  # noqa: PLC0415 - same lazy import as above
    except ImportError as exc:  # pragma: no cover - environment guard
        raise DocumentLoadError(
            "DOCX ingestion needs the 'python-docx' package (pip install python-docx)."
        ) from exc
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:  # python-docx raises a variety of read errors
        # Factory#718: same reasoning as extract_pdf_text -- class name only.
        raise DocumentLoadError(f"could not read DOCX ({type(exc).__name__})") from exc

    lines, rows, multi, wrapped = _read_body(doc, Table)

    if not any(ln.startswith(("#", "- ")) for ln in lines):
        lines = _infer_markdown_structure(lines, multi, wrapped)
    bullet_criteria_rows(lines, rows)

    return "\n".join(lines).strip()


def extract_text(data: bytes, *, filename: str) -> str:
    """Flatten an uploaded document (by ``filename`` extension) to plain text.

    Bytes-first entry point for upload streams. Raises
    :class:`DocumentLoadError` for unsupported types.
    """
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return extract_pdf_text(data)
    if suffix == ".docx":
        return extract_docx_text(data)
    if suffix in TEXT_SUFFIXES:
        return data.decode("utf-8-sig", errors="replace")
    raise DocumentLoadError(
        f"unsupported document type: {suffix or '(no extension)'} — "
        f"supported: {', '.join(sorted(DOCUMENT_SUFFIXES | TEXT_SUFFIXES - {''}))}."
    )


def load_document_text(path: str | Path) -> str:
    """Read a plan document from disk and return its extracted text."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as exc:
        # Factory#718: `p` is the caller's own requested path, safe to echo;
        # the OSError's own text is not reviewed, so class name only.
        raise DocumentLoadError(f"could not read {p}: {type(exc).__name__}") from exc
    return extract_text(data, filename=p.name)


# ── unified ingestion ──────────────────────────────────────────────────


def ingest_document(
    source: str | Path,
    *,
    fmt: SpecFormat | None = None,
    title: str | None = None,
) -> NormalizedSpec:
    """Ingest a plan document (PDF / DOCX / text) into a :class:`NormalizedSpec`.

    Flattens the document to text, then reuses :func:`spec_sources.ingest` for
    format detection and acceptance-criteria parsing. ``fmt`` forces a parser;
    otherwise it is auto-detected from the extracted text.
    """
    p = Path(source)
    text = load_document_text(p)
    if not text.strip():
        raise DocumentLoadError(f"no extractable text in {p.name}")
    return ingest(text, fmt=fmt, filename=p.name, title=title)
