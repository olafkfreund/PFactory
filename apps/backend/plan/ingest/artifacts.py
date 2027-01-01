"""Map an approved intent/spec/plan triple to the governed plan models."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Mapping

from plan.decompose.models import ChildIssue, EpicPlan
from plan.models import Criterion, NormalizedPlan, make_plan_id
from spec_sources import fenced_lines


class ArtifactIngestError(ValueError):
    """The supplied triple cannot produce an executable plan."""


def _body(text: str) -> str:
    text = text.removeprefix("\ufeff")  # a BOM hides the frontmatter and a title
    return re.sub(r"\A---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.DOTALL)


def _raw_section(text: str, name: str) -> str:
    lines = text.splitlines(keepends=True)
    unfenced = [
        " " * len(line.rstrip("\n")) + ("\n" if line.endswith("\n") else "") if hidden else line
        for line, hidden in zip(lines, fenced_lines(lines), strict=True)
    ]
    headings = "".join(unfenced)
    match = re.search(rf"(?im)^## {re.escape(name)}\s*$", headings)
    if match is None:
        return ""
    end = re.search(r"(?m)^## ", headings[match.end() :])
    return text[match.end() : match.end() + end.start() if end else None].strip("\n").rstrip()


def _section(text: str, name: str) -> str:
    # Staged artifacts hold a section as an indented block (stage_machine._literal).
    return textwrap.dedent(_raw_section(text, name)).strip()


_ITEM_INDENT = 2  # the width of "- "


def item_text(text: str) -> str:
    """A list item's text as it is written under "- ", so ``_bullets`` reads it back.

    A later line indented as far as the item's text stays as it is, so writing what
    was read changes nothing (#1359).
    """
    first, *rest = text.split("\n")
    for i, line in enumerate(rest):
        wide = line.expandtabs(4)
        if line.strip() and len(wide) - len(wide.lstrip()) < _ITEM_INDENT:
            rest[i] = " " * _ITEM_INDENT + line
    return "\n".join([first, *rest])


# What under an item's first line is not wrapped prose: a fence or a nested list.
_BLOCK_START = re.compile(r"^(?:```|~~~|[-*+]\s|\d+[.)]\s)")


def _bullets(section: str) -> list[str]:
    """The items of a list section, each with its block lines as they stand."""
    # A staged section is indented as a whole. The released writer left the later
    # lines of a criterion flush with its bullet, so there every other line is one.
    staged = section.startswith("    ")
    items: list[str] = []
    blank, block = 0, False  # blank lines since the item's last line; inside its block
    for line in textwrap.dedent(section).splitlines():
        stripped = line.strip()
        bullet = re.match(r"^[-*+]\s+", line)
        if not stripped:
            blank += 1
        elif bullet:
            items.append(line[bullet.end() :].rstrip())
            blank, block = 0, False
        elif items and (staged or line[:1].isspace()):
            if block or blank or not line[:1].isspace() or _BLOCK_START.match(stripped):
                items[-1] += "\n" * (blank + 1) + line
                block = True
            else:
                items[-1] += " " + stripped
            blank = 0
    return items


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
    criteria = _bullets(_raw_section(spec, "Verification"))
    steps_text = _section(plan_text, "Steps")
    steps: list[str] = []
    step_lines = steps_text.splitlines()
    for line, fenced in zip(step_lines, fenced_lines(step_lines), strict=True):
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
            for part in (_section(intent, "Problem"), _section(intent, "Proposed outcome"))
            if part
        ),
        source_format="factory-artifacts",
        source_channel="mcp",
        content_trust="untrusted_user_content",
        target_kind="software",
        raw_text="\n\n".join(artifacts[stage] for stage in ("intent", "spec", "plan")),
        criteria=[Criterion(id=f"AC{i}", text=value) for i, value in enumerate(criteria, 1)],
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
            body += "\n\n## Tests\n" + _section(plan_text, "Tests")
            body += "\n\n## Rollback\n" + _section(plan_text, "Rollback")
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
