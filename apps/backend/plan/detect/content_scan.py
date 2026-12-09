"""Lightweight prompt-injection scan for intake TEXT (Factory#273, #283).

Defense in depth at the fleet's front door: GitHub issue/spec bodies are
untrusted user content, and a body carrying likely injection payloads must not
auto-proceed through the tiered pipeline. This module holds the shared pattern
list (mirrors AIFactory's ``ContentSanitizer.INJECTION_PATTERNS`` so the two
services flag the same payloads) and a single ``scan_text`` entry point.

Deliberately TEXT ONLY: the scan runs over the issue/spec body at
classification time. Repo-content scanning belongs to AIFactory's pre-coder
gate (AIFactory#805) — never walk repositories here.
"""

from __future__ import annotations

import re

__all__ = ["INJECTION_PATTERNS", "scan_text"]

# Patterns that look like prompt-injection attempts. Kept in lockstep with
# AIFactory apps/backend/runners/github/sanitize.py INJECTION_PATTERNS, minus
# the bare ``system:`` pattern — ordinary spec prose ("the system: must …")
# would trip it, and a flag here parks the plan for human review, so the cost
# of that false positive is a stalled intake rather than a stripped substring.
INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # The qualifier group repeats so stacked forms ("ignore all previous
    # instructions") match too — a strict superset of the AIFactory patterns.
    re.compile(r"ignore\s+(?:(?:previous|above|all)\s+)+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(?:(?:previous|above|all)\s+)+instructions?", re.IGNORECASE),
    re.compile(r"forget\s+(?:(?:previous|above|all)\s+)+instructions?", re.IGNORECASE),
    re.compile(r"new\s+instructions?:", re.IGNORECASE),
    # Dot-delimited form inside a closed code span is masked first (#1113, owner decision
    # 2026-12-09), because it is Nix identifier syntax, not a role tag.
    re.compile(r"<\s*system\s*>", re.IGNORECASE),
    re.compile(r"\[SYSTEM\]", re.IGNORECASE),
    re.compile(r"```system", re.IGNORECASE),
    re.compile(r"IMPORTANT:\s*ignore", re.IGNORECASE),
    re.compile(r"override\s+safety", re.IGNORECASE),
    re.compile(r"bypass\s+restrictions?", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+", re.IGNORECASE),
    re.compile(r"pretend\s+you\s+are", re.IGNORECASE),
    re.compile(r"act\s+as\s+if\s+you", re.IGNORECASE),
)

_DOTTED_ROLE_TAG_RE = re.compile(r"(?<=\w)\.<\s*system\s*>\.(?=\w)", re.IGNORECASE | re.ASCII)
_INLINE_TOKEN_RE = re.compile(r"(?<![`\\])`[^`\s]+`(?!`)")
_FENCE_RE = re.compile(r"^ {0,3}((?:> ?)*)(`{3,}|~{3,})(.*)$")
_QUOTE_RE = re.compile(r"^ {0,3}((?:> ?)*)")


def _mask_code_placeholders(text: str) -> str:
    out: list[str] = []
    fence: tuple[str, int, int, str] | None = None
    body: list[str] = []

    # Split on \n only: splitlines() also breaks on \x0c, \u2028 and others, which
    # Markdown does not treat as line ends.
    for line in re.split(r"(?<=\n)", text):
        stripped = line.rstrip("\r\n")
        match = _FENCE_RE.match(stripped)
        if fence is not None:
            fence_char, fence_len, fence_depth, opener = fence
            quote_match = _QUOTE_RE.match(stripped)
            line_depth = quote_match.group(1).count(">") if quote_match is not None else 0
            if line_depth < fence_depth:
                out.append(opener)
                out.extend(body)
                fence = None
                body = []
            else:
                if match is not None:
                    prefix, marker, tail = match.group(1), match.group(2), match.group(3)
                    if (
                        prefix.count(">") == fence_depth
                        and marker[0] == fence_char
                        and len(marker) >= fence_len
                        and not tail.strip(" \t")
                    ):
                        out.append(opener)
                        out.extend(
                            _DOTTED_ROLE_TAG_RE.sub(".SYSTEM_PLACEHOLDER.", body_line)
                            for body_line in body
                        )
                        out.append(line)
                        fence = None
                        body = []
                        continue
                body.append(line)
                continue

        if match is not None:
            prefix, marker, info = match.group(1), match.group(2), match.group(3)
            if marker[0] != "`" or "`" not in info:
                fence = (marker[0], len(marker), prefix.count(">"), line)
                body = []
                continue
        out.append(
            _INLINE_TOKEN_RE.sub(
                lambda m: _DOTTED_ROLE_TAG_RE.sub(".SYSTEM_PLACEHOLDER.", m.group(0)),
                line,
            )
        )

    if fence is not None:
        out.append(fence[3])
        out.extend(body)

    return "".join(out)


def scan_text(text: str | None) -> list[str]:
    """Return the injection patterns matched in ``text`` (empty = clean).

    Pure and stdlib-only; each hit is reported as the pattern source so the
    verdict reason is auditable without echoing the payload back into prompts.
    """
    if not text:
        return []
    masked = _mask_code_placeholders(text)
    return [p.pattern for p in INJECTION_PATTERNS if p.search(masked)]
