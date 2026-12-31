"""#1357: an indented block after a blank line belongs to its criterion."""

from __future__ import annotations

import pytest

from plan.annotate.annotate import _criterion_anchor
from plan.review.lenses.security import AUTH_RE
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


@pytest.mark.parametrize(
    "block",
    [
        "\n\n  ```yaml\n  - alpha\n  # note\n  ```",
        "\n\n      # comment\n      - alpha\n      value",
        "\n\n  first  \n  last",
    ],
    ids=["fence", "indented-code", "trailing-spaces"],
)
def test_a_block_is_kept_as_it_stands(block):
    assert _texts(f"- render{block}\n- next\n") == [f"render{block}", "next"]


def test_a_nested_list_is_still_read_as_criteria():
    assert _texts("- one\n\n  - nested\n") == ["one", "nested"]


def test_a_tab_reaches_the_next_fourth_column():
    assert _texts("-\tOutput\n\n    OK\n") == ["Output\n\n    OK"]
    assert _texts("1234. done\n\n\tNote outside the list\n") == ["done"]


def test_an_accepted_suggestion_keeps_the_whole_criterion():
    source = HEAD + "- AC#1: Return quickly:\n\n      OK\n"
    criteria = parse_markdown(source).criteria
    found = _criterion_anchor("AC#1", criteria, source.splitlines())
    assert found is not None
    assert found[2] == "AC#1: Return quickly:\n\n      OK"


@pytest.mark.parametrize(
    "words", ["no users or permissions beyond the caller's", "it reads no tokens"]
)
def test_the_plural_states_an_access_scope_too(words):
    assert AUTH_RE.search(words)
