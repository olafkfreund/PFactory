"""Canonical secret-pattern table + redaction/scanning for the Factory fleet.

Every factory shells out to authenticated APIs (GitHub/GitLab/Azure DevOps, the
PARR services) and every factory logs. The June-2026 audit found the *same*
credential-leak class in more than one repo: a token printed inline in argv, in
an error string, in a log line (e.g. AIFactory#599, TFactory's now-fixed PAT
leak). The fix each repo reached for was an ad-hoc regex, so the pattern table
itself was about to be duplicated four ways.

This module is the single source of truth for "what a secret looks like" and the
two operations on it:

* :func:`scan` - find secret-shaped substrings in text (for a leak gate).
* :func:`redact` - replace them with a stable placeholder (for safe logging).

It is **stdlib-only** so it can be imported anywhere (CI, a coder pod, a script)
with no third-party dependency, exactly like the rest of the deduped hub layer.

The table is deliberately conservative: it targets credential *shapes* with low
false-positive rates (provider-prefixed tokens, AWS access-key ids, PEM private
keys, `Authorization:`/`PRIVATE-TOKEN:` header values, URL userinfo). It is not a
general entropy scanner - that is a separate, noisier tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PLACEHOLDER = "***REDACTED***"


@dataclass(frozen=True)
class SecretPattern:
    """One credential shape.

    ``regex`` matches the secret. If a capture group named ``secret`` is present
    only that group is redacted (so surrounding context such as a header name or
    URL scheme survives); otherwise the whole match is redacted.
    """

    name: str
    regex: re.Pattern[str]
    description: str

    def redacted(self, match: re.Match[str]) -> str:
        """Return *match* with its secret span replaced by the placeholder."""
        groups = match.groupdict()
        if "secret" in groups and groups["secret"] is not None:
            whole = match.group(0)
            secret = groups["secret"]
            start = match.start("secret") - match.start(0)
            end = start + len(secret)
            return whole[:start] + PLACEHOLDER + whole[end:]
        return PLACEHOLDER


def _p(name: str, pattern: str, description: str, flags: int = 0) -> SecretPattern:
    return SecretPattern(name=name, regex=re.compile(pattern, flags), description=description)


# The private-key rule before #4039, kept so ``redact()`` still removes what it
# removed: the rule below ends a block only at the BEGIN line's own label.
_FIRST_END_KEY = _p(
    "private-key-block",
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY(?: BLOCK)?-----"
    r"(?:[\s\S]*?-----END (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY(?: BLOCK)?-----"
    r"|[\s\S]*)",
    "The private-key rule before #4039.",
)

# Canonical pattern table (single source of truth for the fleet).
#
# Every pattern reads the original text. The order also matters: ``redact()``
# still applies them one after another for its second view (#4039). Patterns
# that wrap a credential in context (headers, URL userinfo) use a named ``secret``
# group so the context is preserved in redacted output.
SECRET_PATTERNS: tuple[SecretPattern, ...] = (
    _p(
        "github-pat",
        r"gh[pousr]_[A-Za-z0-9]{36,255}",
        "GitHub personal-access / OAuth / refresh / server / user token (ghp_, gho_, ...).",
    ),
    _p(
        "github-fine-grained-pat",
        r"github_pat_[A-Za-z0-9_]{22,255}",
        "GitHub fine-grained personal-access token (github_pat_...).",
    ),
    _p(
        "anthropic-api-key",
        r"sk-ant-[A-Za-z0-9_-]{10,}",
        "Anthropic API / OAuth key (sk-ant-...).",
    ),
    _p(
        "gitlab-pat",
        r"glpat-[A-Za-z0-9_-]{20,}",
        "GitLab personal-access token (glpat-...).",
    ),
    _p(
        "slack-token",
        r"xox[baprs]-[A-Za-z0-9-]{10,}",
        "Slack bot/user/app token (xoxb-, xoxp-, ...).",
    ),
    _p(
        "aws-access-key-id",
        r"(?:A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}",
        "AWS access key id.",
    ),
    # The second branch redacts a key cut off before its footer; without it,
    # many BEGIN lines with no END take quadratic time (Factory#4033).
    # The END marker must carry the BEGIN line's label (#4039).
    _p(
        "private-key-block",
        r"-----BEGIN (?P<label>[A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?)-----"
        r"(?:[\s\S]*?-----END (?P=label)-----|[\s\S]*)",
        "PEM/OpenSSH private key, header through the footer with the same label "
        "(or to the end of the text when there is none).",
    ),
    _p(
        "authorization-bearer",
        r"(?i:authorization)\s*[:=]\s*(?i:bearer)\s+(?P<secret>[A-Za-z0-9._~+/=-]{8,})",
        "HTTP Authorization: Bearer <token> header value.",
    ),
    _p(
        "authorization-basic",
        r"(?i:authorization)\s*[:=]\s*(?i:basic)\s+(?P<secret>[A-Za-z0-9+/=]{8,})",
        "HTTP Authorization: Basic <base64> header value.",
    ),
    _p(
        "private-token-header",
        r"(?i:private-token)\s*[:=]\s*(?P<secret>[A-Za-z0-9._-]{8,})",
        "GitLab PRIVATE-TOKEN header value.",
    ),
    # The scheme part starts at the LAST letter before "://" (one letter, then only
    # digits and "+.-"), so a long run is read once. Widening the class back to
    # [A-Za-z0-9+.-] finds the same secrets in quadratic time (Factory#4023).
    # The letter is either case: schemes are case-insensitive (Factory#4024).
    _p(
        "url-userinfo",
        r"(?P<scheme>[A-Za-z][0-9+.-]*://)(?P<user>[^:@/\s]+):(?P<secret>[^@/\s]+)@",
        "Credential embedded in a URL (scheme://user:secret@host).",
    ),
)
_IN_TURN = tuple(_FIRST_END_KEY if p.name == "private-key-block" else p for p in SECRET_PATTERNS)


def scan(text: str) -> list[tuple[str, str]]:
    """Return ``(pattern_name, matched_text)`` for every secret-shaped span.

    The matched text is the raw secret span (the named ``secret`` group when
    present, else the whole match) - callers wanting to *display* findings should
    redact first. This is the primitive a leak gate builds on.
    """
    findings: list[tuple[str, str]] = []
    for pattern in SECRET_PATTERNS:
        for match in pattern.regex.finditer(text):
            groups = match.groupdict()
            span = groups["secret"] if groups.get("secret") is not None else match.group(0)
            findings.append((pattern.name, span))
    return findings


def _starred(text: str, spans: list[tuple[int, int]]) -> str:
    """*text* with *spans*, which may overlap, replaced by the same length of ``*``."""
    parts, done = [], 0
    for start, end in sorted(spans):
        if end > done:
            begin = max(start, done)
            parts += [text[done:begin], "*" * (end - begin)]
            done = end
    return "".join([*parts, text[done:]])


def _spans(text: str) -> list[tuple[int, int]]:
    """Sorted, non-overlapping spans of *text* that ``redact`` removes."""
    spans: list[tuple[int, int]] = []

    def span(match: re.Match[str]) -> tuple[int, int]:
        return match.span("secret") if match.groupdict().get("secret") is not None else match.span()

    def mask(match: re.Match[str]) -> str:
        start, end = span(match)
        spans.append((start, end))
        whole, at = match.group(0), match.start()
        return whole[: start - at] + "*" * (end - start) + whole[end - at :]

    keys: list[tuple[int, int]] = []
    for pattern in SECRET_PATTERNS:
        found = list(map(span, pattern.regex.finditer(text)))
        spans += found
        if pattern.name == "private-key-block":
            keys = found
    masked = text  # what was removed before #4039, with offsets unchanged
    for pattern in _IN_TURN:
        masked = pattern.regex.sub(mask, masked)
    if not spans:
        return []
    # The current rules also run in turn, so a URL password around a key block is
    # still seen: over the text with every span found so far removed, then with only
    # the key blocks removed (a Bearer value can run into the scheme and hide it in
    # the first). Not over the copy above: a token there can run into a key's
    # header or END line.
    for removed in filter(None, (spans, keys)):
        masked = _starred(text, removed)
        for pattern in SECRET_PATTERNS:
            masked = pattern.regex.sub(mask, masked)
    # In turn, a plain Bearer value still hides the URL rule with only the keys
    # removed, so there every rule also reads that text on its own.
    if keys:
        bare = _starred(text, keys)
        spans += [span(m) for p in SECRET_PATTERNS for m in p.regex.finditer(bare)]
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:  # overlap; touching spans stay two
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def redact(text: str) -> str:
    """Return *text* with every recognised secret replaced by the placeholder.

    Safe to wrap any log line / error string / argv with. Context around a
    credential (header names, URL scheme + user) is preserved; only the secret
    span is replaced. Every rule reads the original text, and overlapping
    matches become one placeholder.
    """
    parts, done = [], 0
    for start, end in _spans(text):
        parts += [text[done:start], PLACEHOLDER]
        done = end
    return "".join([*parts, text[done:]])


def contains_secret(text: str) -> bool:
    """True if *text* contains at least one recognised secret shape."""
    return any(pattern.regex.search(text) for pattern in SECRET_PATTERNS)
