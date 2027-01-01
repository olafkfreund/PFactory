"""Map an approved intent/spec/plan triple to the governed plan models."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Mapping

from plan.decompose.models import ChildIssue, EpicPlan
from plan.models import Criterion, NormalizedPlan, make_plan_id
from spec_sources import fenced_lines, is_marked_list, read_marked_items


class ArtifactIngestError(ValueError):
    """The supplied triple cannot produce an executable plan."""


def _body(text: str) -> str:
    text = text.removeprefix("\ufeff")  # a BOM hides the frontmatter and a title
    return re.sub(r"\A---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.DOTALL)


def _raw_section(text: str, name: str, *, fences: bool = True) -> str:
    """The section as written. ``fences=False`` for a marked file: all its content is
    indented, so a heading at the margin is real whatever fences a criterion opens."""
    lines = text.splitlines(keepends=True)
    unfenced = [
        " " * len(line.rstrip("\n")) + ("\n" if line.endswith("\n") else "") if hidden else line
        for line, hidden in zip(
            lines, fenced_lines(lines) if fences else [False] * len(lines), strict=True
        )
    ]
    headings = "".join(unfenced)
    match = re.search(rf"(?im)^## {re.escape(name)}\s*$", headings)
    if match is None:
        return ""
    end = re.search(r"(?m)^## ", headings[match.end() :])
    return text[match.end() : match.end() + end.start() if end else None].strip("\n").rstrip()


def _section(text: str, name: str, *, fences: bool = True) -> str:
    # Staged artifacts hold a section as an indented block (stage_machine._literal).
    return textwrap.dedent(_raw_section(text, name, fences=fences)).strip()


# What under an item's first line is not wrapped prose: a fence or a nested list.
_BLOCK_START = re.compile(r"^(?:```|~~~|[-*+]\s|\d+[.)]\s)")
_FENCE = re.compile(r"^\s*(?:\S+: )?(`{3,}|~{3,})")


def _in_fence(lines: list[str]) -> list[bool]:
    """Which lines stand inside a fence that closes, at any indentation."""
    inside = [False] * len(lines)
    i = 0
    while i < len(lines):
        opened = _FENCE.match(re.sub(r"^[-*+]\s+", "", lines[i]))
        if opened:
            mark = opened[1]
            closes = re.compile(rf"^\s*{mark[0]}{{{len(mark)},}}\s*$")
            end = next((k for k in range(i + 1, len(lines)) if closes.match(lines[k])), None)
            if end is not None:
                inside[i + 1 : end + 1] = [True] * (end - i)
                i = end
        i += 1
    return inside


def _bullets(section: str) -> list[str]:
    """The items of a list section that PFactory did not mark as its own."""
    # An indented section is one the released writer staged: it left the later lines
    # of a criterion as they were, so each of them is kept and none is joined.
    staged = section.startswith("    ")
    lines = textwrap.dedent(section).split("\n")
    items: list[str] = []
    blank, block = 0, False  # blank lines since the item's last line; inside its block
    for line, fenced in zip(lines, _in_fence(lines), strict=True):
        stripped = line.strip()
        bullet = None if fenced else re.match(r"^[-*+]\s+", line)
        if not stripped:
            blank += 1
        elif bullet:
            items.append(line[bullet.end() :].rstrip())
            blank, block = 0, False
        elif items and (staged or line[:1].isspace()):
            if staged or block or blank or _BLOCK_START.match(stripped):
                items[-1] += "\n" * (blank + 1) + line
                block = True
            else:
                items[-1] += " " + stripped
            blank = 0
    return items


def _criteria(spec_file: str, spec: str) -> list[tuple[str, str]]:
    """(id, text) of each criterion under "## Verification"."""
    if not is_marked_list(spec_file.removeprefix("\ufeff")):
        items = _bullets(_raw_section(spec, "Verification"))
        return [(f"AC{i}", value) for i, value in enumerate(items, 1)]
    out = []
    for i, value in enumerate(read_marked_items(spec, "Verification", indent="    "), 1):
        own = re.match(r"(\S+): ", value)
        out.append((own[1], value[own.end() :]) if own else (f"AC{i}", value))
    return out


def ingest_artifacts(
    artifacts: Mapping[str, str], *, seq: int = 1
) -> tuple[NormalizedPlan, EpicPlan]:
    """Return one child per numbered step, retaining all source text for scanning."""
    try:
        intent, spec, plan_text = (_body(artifacts[stage]) for stage in ("intent", "spec", "plan"))
    except KeyError as exc:
        raise ArtifactIngestError(f"missing {exc.args[0]} artifact") from exc
    title_match = re.search(r"(?m)^#\s+(?:Intent:\s*)?(.+?)\s*$", intent)
    if title_match is None:
        raise ArtifactIngestError("intent needs a title")
    title = title_match.group(1)
    pairs = _criteria(artifacts["spec"], spec)
    criteria = [text for _, text in pairs]
    own = is_marked_list(artifacts["plan"].removeprefix("\ufeff"))
    steps_text = _section(plan_text, "Steps", fences=not own)
    steps: list[str] = []
    step_lines = steps_text.splitlines()
    in_code = [False] * len(step_lines) if own else fenced_lines(step_lines)
    for line, fenced in zip(step_lines, in_code, strict=True):
        if not fenced and re.match(r"^\d+[.)]\s+", line):
            steps.append(line)
        elif steps:
            steps[-1] += "\n" + line
    if not steps:
        raise ArtifactIngestError("plan needs numbered steps")
    plan = NormalizedPlan(
        plan_id=make_plan_id(seq, title),
        title=title,
        description="\n\n".join(
            part
            for part in (
                _section(intent, "Problem", fences=not own),
                _section(intent, "Proposed outcome", fences=not own),
            )
            if part
        ),
        source_format="factory-artifacts",
        source_channel="mcp",
        content_trust="untrusted_user_content",
        target_kind="software",
        raw_text="\n\n".join(artifacts[stage] for stage in ("intent", "spec", "plan")),
        criteria=[Criterion(id=own, text=value) for own, value in pairs],
    ).with_hash()
    children: list[ChildIssue] = []
    for i, step in enumerate(steps, 1):
        heading = step.splitlines()[0]
        kind = (
            "testing"
            if re.search(r"\btests?\b", heading, re.I)
            else "cicd"
            if re.search(r"\bCI\b", heading)
            else "task"
        )
        body = step.strip()
        if i == len(steps):
            body += "\n\n## Tests\n" + _section(plan_text, "Tests", fences=not own)
            body += "\n\n## Rollback\n" + _section(plan_text, "Rollback", fences=not own)
        children.append(
            ChildIssue(
                key=f"C{i}",
                title=re.sub(r"\*\*(.*?)\*\*", r"\1", re.sub(r"^\d+[.)]\s+", "", heading)).strip()[
                    :120
                ],
                body=body,
                kind=kind,
                depends_on=[f"C{i - 1}"] if i > 1 else [],
                acceptance_criteria=criteria if i == len(steps) else [],
            )
        )
    return plan, EpicPlan(
        plan_id=plan.plan_id,
        epic_title=title,
        epic_body=plan_text,
        children=children,
        summary=f"{len(children)} approved plan steps",
    )
