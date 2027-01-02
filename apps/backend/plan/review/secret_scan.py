"""Plaintext-secret detection shared by the security lens and the policy rule.

``keyword: value`` is also how requirements are written ("Password: at least 12
characters"). A match is ignored only when it is clearly not a value; in doubt it
is reported (#1278).
"""

from __future__ import annotations

import re

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:password|passwd|pwd)\s*(?P<sep>[:=])[*_]*\s*(?P<value>\S+)"),
    re.compile(r"(?i)\b(?:api[_-]?key|secret|token)\s*(?P<sep>[:=])[*_]*\s*(?P<value>\S+)"),
    re.compile(r"(?i)\baws_secret_access_key\s*[:=]\s*\S+"),
    re.compile(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bAKIA[0-9A-Z]{16}\b"),
)

# "<jwt>", "`<your-password>`}" — letters only, so "<S3cr3t>" is still reported.
_PLACEHOLDER_RE = re.compile(r"""["'`]?<[A-Za-z][A-Za-z_-]*>[}\])"'`,.;:]*""")

# Words that open a requirement sentence rather than being the secret itself.
_SENTENCE_STARTERS = frozenset(
    """a an and any are at be been by can cannot each every expires for from
    generated hashed in is it its kept loaded maximum minimum must never no not
    of on only or passed read required rotated set should stored the their this
    to use used uses via when will with""".split()  # noqa: SIM905
)


# A word, also "user's" or "case-sensitive". Two hyphens or "_" is a passphrase.
_WORD_RE = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)?")

_OPAQUE_LEN = 20  # this long is a value whatever it is made of
_MIXED_LEN = 6  # this long and not a plain word is one too

_MORE_WORDS_RE = re.compile(r"[ \t]+[A-Za-z0-9]")
_PARAGRAPH_END_RE = re.compile(r"\n[ \t\r]*\n")
_LIST_ITEM_RE = re.compile(r"([ \t]*)(?:[-*+]|\d+[.)])[ \t]")
# How far a sentence is read. A longer paragraph is reported (in doubt), and the
# bound keeps the scan linear in the size of the text.
_MAX_SENTENCE = 2000


def _looks_like_value(token: str) -> bool:
    # "!" and "?" are kept: "Welcome!" is a likely password.
    token = token.strip(""".,;:()[]{}<>"'`""")
    if len(token) >= _OPAQUE_LEN:
        return True
    return len(token) >= _MIXED_LEN and not _WORD_RE.fullmatch(token)


def _sentence_end(text: str, pos: int) -> re.Pattern[str]:
    """A blank line; on a list item also the next sibling item or heading."""
    item = _LIST_ITEM_RE.match(text, text.rfind("\n", 0, pos) + 1)
    if not item:
        return _PARAGRAPH_END_RE
    sibling = rf"[ \t]{{0,{len(item[1])}}}(?:[-*+]|\d+[.)]|#{{1,6}})[ \t]"
    return re.compile(rf"\n(?:[ \t\r]*\n|{sibling})")


def _is_wording(match: re.Match[str]) -> bool:
    groups = match.groupdict()
    value = groups.get("value")
    if not value:
        return False
    text, end = match.string, match.end()
    if not _PLACEHOLDER_RE.fullmatch(value):
        # A sentence: ":" then a starter word and more words on the same line.
        if groups["sep"] != ":" or value.lower() not in _SENTENCE_STARTERS:
            return False
        if not _MORE_WORDS_RE.match(text, end):
            return False
    # Nothing value-like to the end of the paragraph or list item: hard-wrapped
    # text puts the value on a later line.
    window = text[end : end + _MAX_SENTENCE + 1]
    rest = _sentence_end(text, match.start()).split(window, maxsplit=1)[0]
    return len(rest) <= _MAX_SENTENCE and not any(_looks_like_value(t) for t in rest.split())


def find_secret(text: str) -> str | None:
    """Return the first matched text that looks like a hardcoded secret."""
    for pattern in _PATTERNS:
        for match in pattern.finditer(text):
            if not _is_wording(match):
                return match.group(0)
    return None
