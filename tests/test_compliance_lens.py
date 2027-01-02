"""Unit tests for the compliance review lens.

The recurring defect this suite guards against is the pass-shaped empty
measurement: a lens that scores 1.0 on a spec with no retention policy is a
broken lens, so these tests assert the FINDING, not the absence of a crash —
and the run_gates integration test proves the lens actually runs when wired
(a lens that never runs and one that finds nothing must not look identical:
the emitted contract distinguishes them via ``compliance.available``, tested
in test_compliance_contract.py).

Run: apps/backend/.venv/bin/pytest tests/test_compliance_lens.py
"""

from __future__ import annotations

import pytest

from plan.decompose.models import EpicPlan
from plan.models import Criterion, NormalizedPlan
from plan.review import extension_registry
from plan.review.gates import run_gates
from plan.review.lenses import compliance as compliance_module
from plan.review.lenses.base import default_lenses
from plan.review.lenses.compliance import (
    ComplianceLens,
    declared_jurisdictions,
    detect_data_classes,
    has_jurisdictions_section,
    processes_personal_data,
    signal_scan_text,
)

SOCIAL_SPEC = (
    "MyFriends is a native iOS and Android app for finding and connecting "
    "with people nearby who are open to making new friends. Users create a "
    "profile with photos and interests, see suggested friends via a matching "
    "algorithm, and chat with their matches. Distributed via the App Store "
    "and Play Store."
)


def _plan(*, title="MyFriends mobile app", description=SOCIAL_SPEC, criteria=None, **kw):
    return NormalizedPlan(
        plan_id="001-x",
        title=title,
        description=description,
        source_format="markdown",
        target_kind="software",
        criteria=[Criterion(id=f"AC#{i}", text=t) for i, t in enumerate(criteria or [], 1)],
        **kw,
    )


def _epic() -> EpicPlan:
    return EpicPlan(plan_id="001-x", epic_title="x", children=[])


def _run(plan):
    return ComplianceLens().evaluate(plan, _epic())


def _titles(score):
    return [f.title for f in score.findings]


# ── the signal → finding table, asserted per row ──────────────────────────


def test_social_spec_raises_every_expected_finding() -> None:
    """The full consumer-social spec trips all eight signal rows."""
    score = _run(_plan())
    titles = _titles(score)
    expected = [
        "Lawful basis and purpose limitation not stated",
        "Location data handling not specified",
        "Automated matching without profiling transparency",
        "User-to-user contact without trust and safety controls",
        "No retention or deletion policy stated",
        "Store distribution without in-app account deletion",
        "No age assurance stated",
        "No target jurisdiction stated - applicable law cannot be determined",
    ]
    for title in expected:
        assert title in titles, f"missing finding: {title}"
    assert score.blocking
    assert score.score < 0.75  # cannot clear the gate threshold


def test_no_retention_policy_must_not_score_one() -> None:
    """A lens that scores 1.0 on a spec with no retention policy is broken."""
    plan = _plan(description="Users create an account with a personal profile.")
    score = _run(plan)
    assert score.score < 1.0
    assert "No retention or deletion policy stated" in _titles(score)


def test_missing_jurisdiction_and_age_are_blocking_on_social() -> None:
    score = _run(_plan())
    by_title = {f.title: f for f in score.findings}
    juris = by_title["No target jurisdiction stated - applicable law cannot be determined"]
    age = by_title["No age assurance stated"]
    assert juris.blocking and juris.severity == "high"
    assert age.blocking and age.severity == "high"
    # The rest of the table is medium/low, never blocking.
    for f in score.findings:
        if f.title not in (juris.title, age.title):
            assert f.severity in ("medium", "low")
            assert not f.blocking


def test_age_gap_is_not_blocking_without_user_contact() -> None:
    """Age assurance is high+blocking only on a social (user-to-user) app."""
    plan = _plan(description="A photo backup service where users store personal photos.")
    score = _run(plan)
    age = next(f for f in score.findings if f.title == "No age assurance stated")
    assert not age.blocking
    assert age.severity == "medium"


def test_every_change_requesting_finding_carries_a_resolvable_citation() -> None:
    score = _run(_plan())
    assert score.findings
    for f in score.findings:
        assert f.citations, f"finding without citations: {f.title}"
        assert any(c.uri.startswith("https://") for c in f.citations), (
            f"no resolvable https uri on {f.title}"
        )
        for c in f.citations:
            assert c.uri, f"citation with empty uri on {f.title}"
            assert c.why, f"citation without a why on {f.title}"


def test_findings_word_the_not_legal_advice_scope() -> None:
    score = _run(_plan())
    for f in score.findings:
        assert "not legal advice" in f.detail, f.title


# ── addressed obligations suppress their findings ─────────────────────────


def test_fully_addressed_spec_is_clean() -> None:
    addressed = (
        "Users create a profile (lawful basis: consent; purpose limitation "
        "stated). Location uses explicit consent with coarse precision "
        "minimisation. The matching algorithm's profiling is disclosed with "
        "automated processing transparency. Users can block and report users; "
        "moderation is in scope. Age verification gates sign-up at 16+. Data "
        "retention is 12 months with erasure on request and in-app account "
        "deletion. Distributed in the App Store.\n\n"
        "## Jurisdictions\nUK, EU, and US-California (U.S.).\n"
    )
    score = _run(_plan(description=addressed))
    assert score.findings == []
    assert score.score == 1.0
    assert not score.blocking


def test_non_personal_plan_is_clean_and_not_flagged() -> None:
    plan = _plan(
        title="Rotate the TLS certificates",
        description="Replace the expiring certs on the ingress controllers.",
        criteria=["New certs are served", "Old certs are revoked"],
    )
    score = _run(plan)
    assert score.findings == []
    assert score.score == 1.0


# ── shared helpers ────────────────────────────────────────────────────────


def test_processes_personal_data_detection() -> None:
    assert processes_personal_data(_plan())
    assert not processes_personal_data(
        _plan(title="Tune the CI cache", description="Speed up the build.", criteria=[])
    )


def test_declared_jurisdictions_returns_markets_only_never_the_section_marker() -> None:
    """The heading is structure; only named markets count as a declaration.

    An earlier version appended a "jurisdictions-section" marker to this list,
    and every caller reads a non-empty list as "declared" — so an empty heading
    satisfied the blocking finding and the hard readiness gate (#690 review).
    """
    plan = _plan(description=SOCIAL_SPEC + "\n\n## Jurisdictions\nUK and the European Union.")
    found = declared_jurisdictions(plan)
    assert "jurisdictions-section" not in found
    assert "UK" in found
    assert any(j.lower() == "european union" for j in found)
    assert has_jurisdictions_section(plan) is True


def test_lowercase_prose_never_counts_as_a_market_acronym() -> None:
    plan = _plan(description="let us build the profile page for eu users")
    assert declared_jurisdictions(plan) == []


# ── constitution grounding: the customer's own enforceable clauses ─────────

# The seven enforceable clauses of the pfactory-friends-demo constitution,
# abridged (each bullet must be one physical line for parse_constitution) but
# keeping the operative wording each clause classifies on.
DEMO_CONSTITUTION = """# Engineering constitution

- **P1 (enforceable):** anything stored about a person states how long it is kept.
- **P2 (enforceable):** a person can delete their account from inside the app.
- **P3 (enforceable):** features reachable by someone under 18 state age assurance.
- **P4 (enforceable):** location only with explicit consent at minimum precision.
- **P5 (enforceable):** person-to-person surfaces ship blocking and reporting.
- **P6 (enforceable):** a plan processing personal data names its markets.
- **P7 (enforceable):** an unrun verification lane is never reported as passed.
"""


def test_enforceable_clause_upgrades_finding_to_blocking() -> None:
    """A silent plan under an enforceable retention clause: blocking, citing P1."""
    constitution = "- **P1 (enforceable):** state how long personal data is kept.\n"
    plan = _plan(
        description="Users create an account with a personal profile.",
        constitution_md=constitution,
    )
    score = _run(plan)
    retention = next(f for f in score.findings if "retention" in f.title.lower())
    assert retention.blocking is True
    assert retention.severity == "high"
    assert "P1" in retention.detail
    assert retention.citations[0].source.startswith("constitution:")
    assert retention.citations[0].uri == ".factory/constitution.md"
    # The generic regulation citation still rides along, resolvable.
    assert any(c.uri.startswith("https://") for c in retention.citations)


def test_addressed_clause_produces_no_finding() -> None:
    """A plan that satisfies the clause is not flagged for it."""
    constitution = "- **P1 (enforceable):** state how long personal data is kept.\n"
    plan = _plan(
        description=(
            "Users create an account with a personal profile. Data retention "
            "is 12 months with erasure on request."
        ),
        constitution_md=constitution,
    )
    score = _run(plan)
    assert not any("retention" in f.title.lower() for f in score.findings)


def test_unmapped_enforceable_clause_is_surfaced_not_dropped() -> None:
    constitution = (
        "- **P7 (enforceable):** a verification lane that could not run is "
        "reported as not run, never as passed.\n"
    )
    plan = _plan(constitution_md=constitution)
    score = _run(plan)
    note = next(f for f in score.findings if "not machine-checked" in f.title)
    assert note.severity == "info"
    assert not note.blocking
    assert "P7" in note.detail


def test_demo_constitution_all_seven_clauses_against_silent_social_plan() -> None:
    """The demo scenario: six clauses produce blocking findings, P7 is surfaced."""
    score = _run(_plan(constitution_md=DEMO_CONSTITUTION))
    by_title = {f.title: f for f in score.findings}
    constitution_backed = [
        "No retention or deletion policy stated",  # P1
        "Store distribution without in-app account deletion",  # P2
        "No age assurance stated",  # P3
        "Location data handling not specified",  # P4
        "User-to-user contact without trust and safety controls",  # P5
        "No target jurisdiction stated - applicable law cannot be determined",  # P6
    ]
    for title in constitution_backed:
        f = by_title[title]
        assert f.blocking, f"clause-backed finding not blocking: {title}"
        assert f.severity == "high"
        assert f.citations[0].source.startswith("constitution:"), title
    note = by_title["Enforceable constitution clauses not machine-checked at plan time"]
    assert "P7" in note.detail
    assert score.blocking
    assert score.score == 0.0


def test_without_constitution_behaviour_is_unchanged() -> None:
    """No constitution: the fixed table alone decides severity/blocking."""
    score = _run(_plan())
    retention = next(f for f in score.findings if "retention" in f.title.lower())
    assert retention.severity == "medium"
    assert not retention.blocking
    assert not any("not machine-checked" in f.title for f in score.findings)


# ── wiring: registry + default lens order + the gate actually runs it ─────


def test_registry_declares_compliance_review_enabled() -> None:
    entry = extension_registry.get_extension("compliance-review")
    assert entry is not None
    assert entry["enabled"] is True
    assert entry["category"] == "review"
    assert entry["effect"] == "read-only"
    assert entry["owner_service"] == "pfactory"


def test_default_lenses_include_compliance() -> None:
    names = [lens.name for lens in default_lenses()]
    assert "compliance" in names


def test_run_gates_actually_runs_the_compliance_lens() -> None:
    """Negative-control companion: the wired pipeline must show the lens ran.

    If the lens were registered but dropped from run_gates, this test — not a
    unit test on the lens object — is the one that goes red.
    """
    review = run_gates(_plan(), _epic())
    compliance = next((ls for ls in review.lenses if ls.lens == "compliance"), None)
    assert compliance is not None, "the compliance lens never ran in run_gates"
    assert compliance.findings, "the social spec must produce findings through the gate"
    assert compliance.has_blocking_finding()
    assert not review.gates_passed


# ── the escape patterns, per branch, bare and inflected (#800) ─────────────
#
# Every _*_OK_RE suppresses a finding, four of them blocking ones, so a branch
# that cannot match the ordinary phrasing REFUSES a brief that satisfied it.
# Four shipped that way: each wrapped its alternation in \b(...)\b with an
# alternative ending in a word stem, and the closing \b then rejected the "-ing"
# and "-s" forms. "legitimate interests" -- the GDPR term as it is normally
# written -- was told it had not stated a lawful basis.
#
# This is the FOURTH boundary defect in compliance.py (see the #397 note on
# _LANGUAGE_SIGNALS for "untrusted", and the '16+' comment sitting directly above
# the regex that was still broken for "age gates"). A warning comment did not
# stop it recurring, so the branches are pinned here instead: every branch of all
# seven escapes, bare and inflected, plus negatives proving the escapes did not
# become patterns that match anything.

_ESCAPE_CASES: list[tuple[str, str, bool]] = [
    # _LAWFUL_BASIS_OK_RE
    ("_LAWFUL_BASIS_OK_RE", "lawful basis", True),
    ("_LAWFUL_BASIS_OK_RE", "lawful bases", True),  # irregular plural
    ("_LAWFUL_BASIS_OK_RE", "legal basis", True),
    ("_LAWFUL_BASIS_OK_RE", "legal bases are listed", True),
    ("_LAWFUL_BASIS_OK_RE", "purpose limitation", True),
    ("_LAWFUL_BASIS_OK_RE", "purpose limitations", True),
    ("_LAWFUL_BASIS_OK_RE", "legitimate interest", True),
    ("_LAWFUL_BASIS_OK_RE", "legitimate interests", True),  # the #800 report's sibling
    ("_LAWFUL_BASIS_OK_RE", "we store some data", False),
    ("_LAWFUL_BASIS_OK_RE", "basis", False),
    ("_LAWFUL_BASIS_OK_RE", "interests of users", False),
    # _PROFILING_OK_RE
    ("_PROFILING_OK_RE", "profiling", True),
    ("_PROFILING_OK_RE", "automated decision", True),
    ("_PROFILING_OK_RE", "automated decisions", True),
    ("_PROFILING_OK_RE", "automated decision-making", True),
    ("_PROFILING_OK_RE", "automated processing", True),
    ("_PROFILING_OK_RE", "article 22", True),
    ("_PROFILING_OK_RE", "art. 22", True),
    ("_PROFILING_OK_RE", "we match users", False),
    ("_PROFILING_OK_RE", "decisions were made", False),
    # _SAFETY_OK_RE — the branch #800 reported
    ("_SAFETY_OK_RE", "blocking and report", True),
    ("_SAFETY_OK_RE", "blocking and reporting", True),  # the reported false block
    ("_SAFETY_OK_RE", "blocking and reports", True),
    ("_SAFETY_OK_RE", "block and reporting", True),
    ("_SAFETY_OK_RE", "blocking users", True),
    ("_SAFETY_OK_RE", "block users", True),
    ("_SAFETY_OK_RE", "reporting abuse", True),
    ("_SAFETY_OK_RE", "report abuse", True),
    ("_SAFETY_OK_RE", "moderation queue", True),
    ("_SAFETY_OK_RE", "notice-and-action", True),
    ("_SAFETY_OK_RE", "a social feed for friends", False),
    # report\w* must stay inside the block...and branch, not be hoisted:
    ("_SAFETY_OK_RE", "reporting to investors", False),
    ("_SAFETY_OK_RE", "blocking the request", False),
    # _AGE_OK_RE
    ("_AGE_OK_RE", "age gate", True),
    ("_AGE_OK_RE", "age gates", True),
    ("_AGE_OK_RE", "age gating", True),  # gat+ing, not gate+ing
    ("_AGE_OK_RE", "age assurance", True),
    ("_AGE_OK_RE", "age verification", True),
    ("_AGE_OK_RE", "age checks", True),
    ("_AGE_OK_RE", "minimum age", True),
    ("_AGE_OK_RE", "16+", True),  # must not sit before a closing \b
    ("_AGE_OK_RE", "under 18", True),
    ("_AGE_OK_RE", "coppa", True),
    ("_AGE_OK_RE", "age-appropriate", True),
    ("_AGE_OK_RE", "parental consent", True),
    ("_AGE_OK_RE", "anyone can sign up", False),
    ("_AGE_OK_RE", "the average age", False),
    # the three that measured clean — pinned so they stay that way
    ("_LOCATION_OK_RE", "consent for coarse location", True),
    ("_LOCATION_OK_RE", "coarse location with consent", True),
    ("_LOCATION_OK_RE", "we use gps", False),
    ("_RETENTION_OK_RE", "retention", True),
    ("_RETENTION_OK_RE", "erasure", True),
    ("_RETENTION_OK_RE", "storage limitation", True),
    ("_RETENTION_OK_RE", "deleting profile data", True),
    ("_RETENTION_OK_RE", "data lifecycle", True),
    ("_RETENTION_OK_RE", "we keep things", False),
    ("_ACCOUNT_DELETION_OK_RE", "account deletion", True),
    ("_ACCOUNT_DELETION_OK_RE", "delete their account", True),
    ("_ACCOUNT_DELETION_OK_RE", "accounts exist", False),
]


@pytest.mark.parametrize(("regex_name", "phrase", "expected"), _ESCAPE_CASES)
def test_every_compliance_escape_matches_the_way_people_write_it(
    regex_name: str, phrase: str, expected: bool
) -> None:
    """Each escape's branches, bare and inflected, with negatives per regex."""
    pattern = getattr(compliance_module, regex_name)
    assert bool(pattern.search(phrase)) is expected, (
        f"{regex_name} {'should' if expected else 'must not'} match {phrase!r}; "
        f"pattern: {pattern.pattern}"
    )


# ── everyday prose vs personal-data signals (#1135) ───────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "prints an error message on bad input",
        "the output matches the spec",
        "uses regex matching to split words",
        "pattern matching over file names",
        "the CLI matches you with the right config",
        "publish events to a messaging platform such as Kafka",
        "shows an error message to users",
        "returns a message to users",
        "send a message to users on failure",
        "sends a notification message to users",
        "send messages to users when the export finishes",
        "forward the message to another service",
    ],
)
def test_everyday_words_are_not_personal_data_signals(text: str) -> None:
    plan = _plan(title="Word counter CLI", description=text, criteria=[])
    assert processes_personal_data(plan) is False
    score = _run(plan)
    for title in _titles(score):
        lower = title.lower()
        assert not any(kw in lower for kw in ("profiling", "contact", "age", "jurisdiction")), (
            f"unexpected finding for everyday prose: {title}"
        )


def test_wordfreq_cli_has_no_blocking_compliance_finding() -> None:
    plan = _plan(
        title="Word counter CLI",
        description=(
            "A stdlib CLI that counts word frequencies in a text file, "
            "prints an error message on bad input, and the output matches "
            "the golden file."
        ),
        criteria=[],
    )
    score = _run(plan)
    assert not score.blocking
    assert not any(f.blocking for f in score.findings)


@pytest.mark.parametrize(
    ("text", "expected_class"),
    [
        ("users can send messages to other users", "user-contact"),
        ("a matching algorithm suggests partners", "profiling"),
        ("view their matches", "profiling"),
        ("users can message each other", "user-contact"),
        ("message other users", "user-contact"),
        ("a messaging app for teams", "user-contact"),
        ("matches you with people nearby", "profiling"),
        ("see your mutual matches", "profiling"),
        ("send a message to friends", "user-contact"),
        ("messages between users", "user-contact"),
        ("message to other members", "user-contact"),
        ("users exchange direct messages", "user-contact"),
        ("send messages to people nearby", "user-contact"),
        ("send messages to members of a group", "user-contact"),
        ("users send messages to each other", "user-contact"),
        ("send a message to another user", "user-contact"),
        ("send a message to another person", "user-contact"),
        ("message to another member", "user-contact"),
    ],
)
def test_people_messaging_and_matching_still_count(text: str, expected_class: str) -> None:
    plan = _plan(title="Word counter CLI", description=text, criteria=[])
    assert processes_personal_data(plan) is True
    assert expected_class in detect_data_classes(text)


ROOMBOOK = "A small web app that books meeting rooms. Bookings have a room, a start and an end."


@pytest.mark.parametrize(
    "said",
    [
        "Login, user accounts and authorization are out of scope.",
        "Login, user accounts\nand authorization are out of scope.",
        "User accounts are explicitly out of scope;",
        "Out of scope: login, user accounts, chat.",
        "There are no user accounts.",
        "The app has no accounts or profiles.",
        "Out of scope: date of birth.",
        "It stores no personal data.",
        "The service collects no personal information.",
        "No personal data is stored.",
        "## Out of scope\n### Payments\n- User accounts\n",
        "## Non-goals\n### User accounts\n- Logins\n",
        "## Out of scope\n- user accounts\n- profile photos\n\n## Rooms\nThree rooms.",
    ],
)
def test_what_is_out_of_scope_is_no_signal(said):
    plan = _plan(title="Rooms", description=f"{ROOMBOOK} {said}" if "#" not in said else said)
    assert not processes_personal_data(plan)
    assert detect_data_classes(signal_scan_text(plan)) == []
    assert _run(plan).findings == []


@pytest.mark.parametrize(
    "said",
    [
        "Users create accounts.",
        "User accounts are in scope.",
        "User accounts are needed, payments are out of scope.",
        "Users register profiles and payments are out of scope.",
        "Payments are out of scope. Users create accounts.",
        "Login is out of scope, but the app stores user accounts.",
        "There are no limits on user accounts.",
        "The app has no accounts without an email address.",
        "The app has no quotas and retains photos.",
        "It stores no personal data without consent.",
        "The service collects no personal data or photos.",
        "No user accounts or photos are kept;",
        "We keep no user photos or anonymize them.",
        "No messages between users are stored.",
        "We record no messages between users.",
        "We collect no photos and match users.",
        "The app has no photos and matches users.",
        "No consent needed, user photos are stored.",
        "It keeps no logs and stores user accounts.",
        "It keeps no personal data after 30 days.",
        "No personal data is stored unencrypted.",
        "No personal data is stored in the log.",
        "No photo is stored twice.",
        "There are no photo upload limits.",
        "There are no anonymous bookings: each requires a name, email address and signature.",
        "Each guest gives a name, email address, and payments are out of scope.",
        "The account has no spending limit.",
        "There are no limits on uploads, photos or chat.",
        "## Out of scope\nWe retain photos, but editing them is out of scope.",
        "## Out of scope\n- Payments\n\n  ## Requirements\nWe retain photos.",
        "## Out of scope\n- payments\n\n## Users\nUser accounts are kept.",
    ],
)
def test_a_real_use_of_personal_data_still_counts(said):
    plan = _plan(title="Rooms", description=f"{ROOMBOOK}\n\n{said}")
    assert processes_personal_data(plan)
    assert _run(plan).blocking


def test_each_field_of_the_plan_is_read_on_its_own():
    left_out = "## Out of scope\n- Billing"
    assert processes_personal_data(
        _plan(title="Rooms", description=left_out, criteria=["Members upload photos."])
    )
    assert not processes_personal_data(
        _plan(title="Rooms", description="There are no user accounts.")
    )
