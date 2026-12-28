"""A resumed emit reuses only issues made for this plan and this repository (#1296)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND = Path(__file__).parent.parent / "apps" / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

pytest.importorskip("pydantic")
pytest.importorskip("yaml")

from plan.decompose.models import ChildIssue, EpicPlan  # noqa: E402
from plan.service import PlanService, PlanServiceError  # noqa: E402
from tests.fake_session_store import FakeSessionStore  # noqa: E402

_PLAN = """# Refund API
Add a REST API endpoint to the payments microservice with auth and a Kubernetes
Helm deploy.
## Acceptance Criteria
- User can request a refund through the API
- Refunds are written to the audit log
- The endpoint requires a valid JWT
"""
_NEW_CRITERIA = [
    {"id": "AC1", "text": "An admin can export all users as CSV"},
    {"id": "AC2", "text": "Exports are rate limited"},
]


class _Gh:
    """Stand-in provider: records titles, fails from the Nth create on."""

    def __init__(self, *, fail_from: int = 10**6):
        self.titles: list[str] = []
        self._fail_from = fail_from

    def create_issue(self, title, body, labels):  # noqa: ARG002 - GhRunner shape
        if len(self.titles) + 1 >= self._fail_from:
            raise RuntimeError("boom")
        self.titles.append(title)
        return 100 + len(self.titles)

    def link_sub_issue(self, parent, child):
        pass


def _approved(tmp_path, store=None) -> tuple[PlanService, str]:
    svc = PlanService(store_dir=tmp_path, persist=True, session_store=store)
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    svc.process(sid)
    svc.approve(sid, approver="olaf")
    return svc, sid


def _live(svc, sid, gh, repo="acme/widget"):
    return svc.emit(sid, repo=repo, dry_run=False, gh=gh)


def _replan(svc, sid):
    svc.update_plan(sid, criteria=_NEW_CRITERIA)
    svc.process(sid)
    svc.approve(sid, approver="olaf")


@pytest.mark.parametrize("fail_from", [2, 3], ids=["epic-only", "epic-and-child"])
def test_emit_after_a_new_plan_reuses_nothing_and_is_refused(tmp_path, fail_from):
    svc, sid = _approved(tmp_path)
    before = _live(svc, sid, _Gh(fail_from=fail_from)).emit_result
    _replan(svc, sid)

    preview = svc.emit(sid, repo="acme/widget", dry_run=True).emit_result
    assert any("earlier version of this plan" in e for e in preview["errors"])
    gh = _Gh()
    with pytest.raises(PlanServiceError, match="earlier version of this plan"):
        _live(svc, sid, gh)
    assert gh.titles == []
    kept = svc.get(sid).emit_result
    assert kept["child_numbers"] == before["child_numbers"]
    assert kept["plan_hash"] == before["plan_hash"]


def test_emit_to_another_repository_is_refused(tmp_path):
    svc, sid = _approved(tmp_path)
    _live(svc, sid, _Gh(fail_from=3))
    preview = svc.emit(sid, repo="acme/other", dry_run=True).emit_result
    assert any("already created in acme/widget" in e for e in preview["errors"])
    gh = _Gh()
    with pytest.raises(PlanServiceError, match="already created in acme/widget"):
        _live(svc, sid, gh, repo="acme/other")
    assert gh.titles == []
    assert svc.get(sid).emit_repo == "acme/widget"


@pytest.mark.parametrize("shared", [False, True], ids=["local", "shared-store"])
def test_an_emitted_session_does_not_move_to_another_repository(tmp_path, monkeypatch, shared):
    monkeypatch.delenv("DATABASE_URL", raising=False)  # no job store with the fake
    svc, sid = _approved(tmp_path, FakeSessionStore() if shared else None)
    assert _live(svc, sid, _Gh()).status == "emitted"
    gh = _Gh()
    with pytest.raises(PlanServiceError, match="already created in acme/widget") as err:
        _live(svc, sid, gh, repo="acme/other")
    assert "new session" in str(err.value)
    assert "discard" not in str(err.value)  # an emitted session cannot be discarded
    assert gh.titles == []


@pytest.mark.parametrize("stored_hash", [True, False], ids=["new-record", "old-record"])
def test_an_interrupted_emit_resumes_without_duplicates(tmp_path, stored_hash):
    svc, sid = _approved(tmp_path)
    first = _Gh(fail_from=3)
    _live(svc, sid, first)
    if not stored_hash:  # a session stored before #1296
        session = svc.get(sid)
        session.emit_result.pop("plan_hash", None)
        svc._save(session)  # a shared store hands out copies
    svc.process(sid)  # the same plan again gives the same issues
    svc.approve(sid, approver="olaf")
    svc.emit(sid, repo="acme/widget", dry_run=True)
    second = _Gh()
    out = _live(svc, sid, second, repo="Acme/Widget")
    assert out.status == "emitted"
    assert len(first.titles) + len(second.titles) == 1 + len(out.epic.children)
    assert out.emit_result["plan_hash"]


@pytest.mark.parametrize(
    "stored",
    [
        "github.com/acme/widget",
        "https://github.com/Acme/Widget/",
        "acme/widget.git",
        "git@github.com:acme/widget.git",
        "ssh://git@github.com:22/acme/widget",
        "github:acme/widget",
    ],
)
def test_an_older_spelling_of_the_same_repository_resumes(tmp_path, stored):
    svc, sid = _approved(tmp_path)
    _live(svc, sid, _Gh(fail_from=3))
    session = svc.get(sid)  # as the route stored it before #1099
    session.emit_repo = stored
    session.emit_result.pop("plan_hash", None)
    svc._save(session)
    assert _live(svc, sid, _Gh()).status == "emitted"


@pytest.mark.parametrize("stored", [None, ""])
@pytest.mark.parametrize("fail_from", [3, 10**6], ids=["partial", "emitted-shared-store"])
def test_a_session_with_no_recorded_repository_still_emits(
    tmp_path, monkeypatch, stored, fail_from
):
    monkeypatch.delenv("DATABASE_URL", raising=False)  # no job store with the fake
    svc, sid = _approved(tmp_path, FakeSessionStore() if fail_from > 3 else None)
    first = _Gh(fail_from=fail_from)
    _live(svc, sid, first)
    session = svc.get(sid)  # as stored before #1775
    session.emit_repo = stored
    session.emit_result.pop("plan_hash", None)
    svc._save(session)
    second = _Gh()
    out = _live(svc, sid, second)
    assert out.status == "emitted"
    assert len(first.titles) + len(second.titles) == 1 + len(out.epic.children)


def test_the_ssh_form_of_another_host_is_compared_with_its_host():
    from plan.service import _other_repo  # noqa: PLC0415 - absent before #1296

    stored = "git@ghe.corp:acme/widget.git"
    assert not _other_repo(stored, "ghe.corp/acme/widget")
    assert _other_repo(stored, "acme/widget")


def test_a_killed_emit_still_records_the_plan_version(tmp_path):
    class _Killed(_Gh):
        def create_issue(self, title, body, labels):
            if len(self.titles) == 2:
                raise KeyboardInterrupt
            return super().create_issue(title, body, labels)

    svc, sid = _approved(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        _live(svc, sid, _Killed())
    _replan(svc, sid)
    gh = _Gh()
    with pytest.raises(PlanServiceError, match="earlier version of this plan"):
        _live(svc, sid, gh)
    assert gh.titles == []


@pytest.mark.parametrize(
    "field", ["epic_title", "epic_body", "title", "body", "acceptance_criteria"]
)
def test_every_text_an_issue_is_written_from_changes_the_hash(field):
    from plan.service import _plan_hash  # noqa: PLC0415 - absent before #1296

    child = ChildIssue(key="C1", title="t", body="b", acceptance_criteria=["a"])
    epic = EpicPlan(plan_id="p", epic_title="e", epic_body="eb", children=[child])
    before = _plan_hash(epic)
    target = epic if field.startswith("epic_") else child
    setattr(target, field, ["x"] if field == "acceptance_criteria" else "x")
    assert _plan_hash(epic) != before
