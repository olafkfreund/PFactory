"""#1357: an indented block after a blank line belongs to its criterion."""

from __future__ import annotations

import pytest

from spec_sources import parse_markdown

HEAD = "# Tool\n\nWhat it does.\n\n## Acceptance Criteria\n\n"


def _texts(body: str) -> list[str]:
    return [c.text for c in parse_markdown(HEAD + body).criteria]


def test_an_exact_output_block_stays_in_its_criterion():
    block = "\n\n        requests: 3\n        top paths:\n          2 600 /a\n\n  Two spaces first."
    assert _texts(f"- AC1: one\n- AC2: exactly these lines:{block}\n- AC3: three\n") == [
        "AC1: one",
        f"AC2: exactly these lines:{block}",
        "AC3: three",
    ]


def test_a_numbered_item_keeps_its_block():
    assert _texts("10. first\n\n    more\n") == ["first\n\n    more"]


@pytest.mark.parametrize(
    "after",
    [
        "\nProse after the list.\n",
        "\n less than the item\n",
        "\nProse.\n\n    indented under the prose\n",
        "\n### More\n\n    indented under a heading\n",
    ],
)
def test_what_does_not_belong_to_the_item_is_left_out(after):
    assert _texts("- one\n- two\n" + after) == ["one", "two"]


def test_a_wrapped_line_is_still_joined():
    assert _texts("- one\n  goes on\n- two\n") == ["one goes on", "two"]
