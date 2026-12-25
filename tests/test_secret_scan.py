"""Plain wording is not a hardcoded secret; anything value-like still is (#1278)."""

from __future__ import annotations

import pytest

from plan.decompose.models import EpicPlan
from plan.models import NormalizedPlan
from plan.review.lenses.security import SecurityLens
from plan.review.rules.engine import run_rules
from plan.review.secret_scan import find_secret

# Fake values, built at run time so that secret scanners do not flag this file.
_MIXED = "".join(["Sup3r", "S3cr3t", "!x"])
_WORD = "".join(["sword", "fish"])
_HEX = "0a1b2c3d" * 4
_AKIA = "AKIA" + "ABCDEFGH12345678"

SECRETS = [
    f"password: {_MIXED}",
    f"Password: {_WORD}",
    f"password: {_WORD} for the admin user",
    f"password: correct {_WORD} battery staple",
    f"pwd={_WORD}",
    "password = at least this",
    f"api_key: {_HEX}",
    f"API-KEY:{_HEX} is used by the job",
    f"token: ghp_{_HEX}",
    f"secret: '{_MIXED}'",
    f"client secret:\n  {_MIXED}",
    f"token: <{_MIXED}>",
    f"token: <jwt>{_HEX}",
    f"Password: is {_MIXED}",
    f"password: set to {_MIXED} on first boot",
    f"token: the value is {'x' * 24}",
    "aws_secret_access_key: " + _HEX,
    "-----BEGIN RSA " + "PRIVATE KEY-----",
    f"the key is {_AKIA}",
    # prose first, real value later: every match is looked at
    f"Password: at least 12 characters.\npassword: {_MIXED}",
    f"secret: read it from Vault, token={_HEX}",
    "password: required",
    # hard-wrapped: the value is on a later line of the same paragraph
    f"password: set to\n{_MIXED} on first boot",
    f"client secret: use the\n  {_MIXED}",
    f"token: is this\n{_HEX} for now",
    f"Password: the value is\n`{_MIXED}`",
    f"password: must be\nthe one below\n{_MIXED}",
    # a placeholder does not excuse what follows it
    f"password: <br> {_MIXED}",
    f"password=<pw> {_MIXED}",
    f"token: <jwt>\n{_HEX}",
    # short, numeric and passphrase values
    "password: is " + "abc" + "123",
    "password: is " + "abc" + "!de",
    "password: is " + "8374" * 2,
    "password: use " + "Welcome" + "!",
    "password: use " + "-".join(["Tiger", "Lily", "Rose"]),
    "secret: set to " + "_".join(["blue", "horse"]),
    # a list item still includes its wrapped lines and nested items
    f"- password: set to\n  {_MIXED}\n- next",
    f"- token: use these\n  - {_HEX}",
    f"token: `<{_MIXED}>`",
    # a paragraph too long to read as one sentence
    "Password: at least " + "very " * 500,
]

PROSE = [
    "Password: at least 12 characters, rejected otherwise",
    "The response body is {token: <jwt>} on successful login",
    "Set the client secret: read it from Vault, never from the repo",
    "Password: must contain a digit",
    "Password: minimum 12 characters",
    "Token: expires after 1 hour",
    "Secret: stored in the secrets manager",
    "Password: hashed with bcrypt before storage",
    "api_key: required for every request",
    "API-Key: <your-api-key>",
    "PASSWORD=<your-password>",
    "**Password:** at least 12 characters",
    "Password: must not contain the user's name, case-sensitive",
    "token: `<jwt>`",
    'password="<your-password>"',
    '{token: "<jwt>"}',
    # the next list item or heading is another statement
    "- Password: at least 12 characters\n- POST /login returns 200",
    "1. Password: must contain a digit\n2. Sign-in also supports OAuth2",
    "  * Password: at least 12 characters\n## End-to-end tests",
    # a blank line ends the sentence, so a later identifier does not count
    f"Password: at least 12 characters\n\nBuild {_HEX} is deployed.",
]


def _hits(text: str) -> tuple[bool, bool]:
    plan = NormalizedPlan(
        plan_id="p",
        title="t",
        description=text,
        source_format="markdown",
        target_kind="software",
    )
    epic = EpicPlan(plan_id="p", epic_title="e", epic_body="", children=[])
    rule = any(f.source == "no-plaintext-secrets" for f in run_rules(plan, epic))
    return SecurityLens().evaluate(plan, epic).blocking, rule


@pytest.mark.parametrize("text", SECRETS)
def test_secret_is_reported(text: str) -> None:
    assert _hits(text) == (True, True)


@pytest.mark.parametrize("text", PROSE)
def test_prose_is_not_reported(text: str) -> None:
    assert _hits(text) == (False, False)


def test_criteria_are_separate_paragraphs() -> None:
    plan = NormalizedPlan(
        plan_id="p",
        title="t",
        description="Password: at least 12 characters",
        source_format="markdown",
        target_kind="software",
        criteria=[{"id": "AC1", "text": f"Build {_HEX} is deployed"}],
    )
    epic = EpicPlan(plan_id="p", epic_title="e", epic_body="", children=[])
    assert not SecurityLens().evaluate(plan, epic).blocking
    assert not any(f.source == "no-plaintext-secrets" for f in run_rules(plan, epic))


def test_the_finding_names_the_secret_not_the_sentence_before_it() -> None:
    found = find_secret(f"Password: at least 12 characters\n\npassword: {_MIXED}")
    assert found == f"password: {_MIXED}"
