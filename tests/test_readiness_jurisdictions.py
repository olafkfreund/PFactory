"""Tests for the jurisdictions-declared readiness check.

Both directions are asserted — red on a personal-data spec with no
``## Jurisdictions`` section, green once one is added — because a
one-directional test proves nothing about the check's teeth.

Run: apps/backend/.venv/bin/pytest tests/test_readiness_jurisdictions.py
"""

from __future__ import annotations

from plan.decompose.models import ChildIssue, EpicPlan
from plan.models import Criterion, NormalizedPlan
from plan.review.lenses.compliance import declared_jurisdictions, has_jurisdictions_section
from plan.review.models import PlanReview
from plan.review.readiness.checks import run_readiness
from plan.review.readiness.waiver import waive

PERSONAL_SPEC = "Users sign up, create a personal profile with photos, and chat with people nearby."


def _plan(
    description: str = PERSONAL_SPEC,
    *,
    title: str = "MyFriends app",
    criterion: str = "Users can create a profile",
) -> NormalizedPlan:
    return NormalizedPlan(
        plan_id="001-x",
        title=title,
        description=description,
        source_format="markdown",
        target_kind="software",
        criteria=[Criterion(id="AC#1", text=criterion)],
    ).with_hash()


def _epic() -> EpicPlan:
    return EpicPlan(plan_id="001-x", epic_title="x", children=[ChildIssue(key="C1", title="y")])


def _result(plan):
    return run_readiness(plan, _epic()).result("jurisdictions-declared")


def test_red_when_personal_data_and_no_jurisdictions_section() -> None:
    """Direction one: the check must FAIL on the incomplete spec."""
    r = _result(_plan())
    assert r.status == "fail"
    assert r.hard is True
    assert r.waivable is True
    assert r.severity == "high"
    assert "## Jurisdictions" in r.remediation
    assert r.evidence == {"jurisdictions": [], "jurisdictions_section": False}


def test_green_once_a_jurisdictions_section_is_added() -> None:
    """Direction two: the same spec plus a section must PASS."""
    r = _result(_plan(PERSONAL_SPEC + "\n\n## Jurisdictions\nUK, EU, US-California.\n"))
    assert r.status == "pass"
    assert "jurisdictions-section" not in r.evidence["jurisdictions"]
    assert "UK" in r.evidence["jurisdictions"]
    assert r.evidence["jurisdictions_section"] is True


def test_named_markets_without_a_heading_also_pass() -> None:
    r = _result(_plan(PERSONAL_SPEC + " Target markets: United Kingdom and Germany."))
    assert r.status == "pass"


def test_not_applicable_without_personal_data() -> None:
    r = _result(
        _plan(
            "Rotate the TLS certificates on the ingress controllers.",
            title="Rotate the TLS certificates",
            criterion="New certs are served on every ingress",
        )
    )
    assert r.status == "not_applicable"


def test_not_applicable_for_technical_message_and_match_wording() -> None:
    """A CLI's "error message" and "regex matching" are not personal data (#1135)."""
    r = _result(
        _plan(
            "A stdlib-only CLI that prints the top N words. Tokenisation uses regex "
            "matching; pattern matching is case-insensitive.",
            title="wordfreq: deterministic word-frequency CLI",
            criterion="A missing file prints an error message and the output matches the spec",
        )
    )
    assert r.status == "not_applicable"


def test_hard_failure_blocks_and_a_waiver_clears_it() -> None:
    """The customer can consciously override; the waiver is recorded."""
    plan = _plan()
    review = PlanReview(plan_id=plan.plan_id, gates_passed=True)
    review.readiness = run_readiness(plan, _epic())
    failures = [r.check_id for r in review.readiness.hard_failures()]
    assert "jurisdictions-declared" in failures
    waive(
        review,
        plan,
        check_ids=["jurisdictions-declared"],
        reason="Markets to be declared at contract stage",
        waived_by="customer",
    )
    unwaived = [r.check_id for r in review.readiness.unwaived_hard_failures(plan)]
    assert "jurisdictions-declared" not in unwaived
    assert review.readiness.waivers
    assert review.readiness.waivers[0].covers("jurisdictions-declared")


def test_empty_jurisdictions_heading_does_not_satisfy_the_hard_gate() -> None:
    """A heading with no markets under it must still FAIL (#690 review).

    ``declared_jurisdictions()`` used to append a "jurisdictions-section" marker
    when it saw the heading, and every caller reads a non-empty list as
    "declared" — so an empty ``## Jurisdictions`` heading passed this hard gate
    and suppressed the lens's blocking finding. A heading is not a declaration.
    """
    plan = _plan(PERSONAL_SPEC + "\n\n## Jurisdictions\n\n(to be decided)")
    assert has_jurisdictions_section(plan) is True, "fixture must carry the heading"
    assert declared_jurisdictions(plan) == [], "a heading alone names no market"

    r = _result(plan)
    assert r.status == "fail", f"an empty heading must not pass: {r.detail}"
    assert r.hard is True
    assert r.evidence == {"jurisdictions": [], "jurisdictions_section": True}
    assert "empty heading declares nothing" in r.remediation
