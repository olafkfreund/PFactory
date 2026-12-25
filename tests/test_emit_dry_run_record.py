"""A dry run or a refused emit keeps what a live emit created (#1273)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND = Path(__file__).parent.parent / "apps" / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

pytest.importorskip("pydantic")
pytest.importorskip("yaml")

from plan.service import PlanService, PlanServiceError  # noqa: E402

_PLAN = """# Refund API
Add a REST API endpoint to the payments microservice with auth and a Kubernetes
Helm deploy.
## Acceptance Criteria
- User can request a refund through the API
- Refunds are written to the audit log
- The endpoint requires a valid JWT
"""


class _Gh:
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


def _approved(tmp_path) -> tuple[PlanService, str, int]:
    svc = PlanService(store_dir=tmp_path, persist=True)
    sid = svc.ingest_text(_PLAN, title="Refund API").session_id
    svc.process(sid)
    svc.approve(sid, approver="olaf")
    return svc, sid, len(svc.get(sid).epic.children)


def _live(svc, sid, gh):
    return svc.emit(sid, repo="acme/widget", dry_run=False, gh=gh)


@pytest.mark.parametrize("fail_from", [3, 10**6], ids=["partial", "full"])
def test_live_emit_after_a_dry_run_creates_no_duplicates(tmp_path, fail_from):
    svc, sid, children = _approved(tmp_path)
    first = _Gh(fail_from=fail_from)  # 3: epic and one child, then failures
    before = _live(svc, sid, first).emit_result

    preview = svc.emit(sid, repo="acme/widget", dry_run=True).emit_result
    assert preview["dry_run"] is True
    assert len(preview["planned"]) == 1 + children
    second = _Gh()
    out = _live(svc, sid, second)
    assert out.status == "emitted"
    assert len(first.titles) + len(second.titles) == 1 + children  # each issue once
    assert preview["epic_number"] == before["epic_number"]
    assert preview["child_numbers"] == before["child_numbers"]


def test_a_refused_live_emit_keeps_the_record(tmp_path, monkeypatch):
    svc, sid, _ = _approved(tmp_path)
    before = _live(svc, sid, _Gh(fail_from=3)).emit_result

    with monkeypatch.context() as m:
        m.setattr("plan.review.models.PlanReview.ready_to_emit", lambda *_, **__: False)
        refused = _live(svc, sid, _Gh()).emit_result
    assert refused["errors"]
    assert refused["child_numbers"] == before["child_numbers"]
    assert refused["epic_number"] == before["epic_number"]


def test_live_emit_is_refused_when_an_older_dry_run_lost_the_record(tmp_path):
    svc, sid, _ = _approved(tmp_path)
    _live(svc, sid, _Gh(fail_from=3))
    # What a dry run stored before #1273: no epic number, no child numbers.
    session = svc.get(sid)
    session.emit_result = {"dry_run": True, "child_numbers": {}, "errors": []}
    svc._save(session)

    preview = svc.emit(sid, repo="acme/other", dry_run=True).emit_result
    assert "Part of #101" in preview["errors"][0]  # the preview says it too
    assert "acme/widget" in preview["errors"][0]  # where the epic lives
    gh = _Gh()
    with pytest.raises(PlanServiceError, match="#101"):
        _live(svc, sid, gh)
    assert gh.titles == []


def test_a_lost_record_with_no_children_to_create_is_not_refused(tmp_path, monkeypatch):
    svc, sid, _ = _approved(tmp_path)
    session = svc.get(sid)
    session.epic.children = []
    session.emitted_issue_number = 101  # an epic, and no record beside it
    svc._save(session)

    # An emptied plan fails readiness; this test is about the record guard only.
    monkeypatch.setattr("plan.review.models.PlanReview.ready_to_emit", lambda *_, **__: True)
    gh = _Gh()
    out = _live(svc, sid, gh)
    assert out.status == "emitted"
    assert gh.titles == []
