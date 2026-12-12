"""The Decompose prompt can carry the repository's org context pack (#1198).

Off by default (``PFACTORY_ORG_CONTEXT``). The pack is read from the read-only
reconnaissance checkout and travels to the prompt like the outcome history.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_ROOT = Path(__file__).parent.parent
for _p in (_ROOT / "apps" / "backend", _ROOT / "apps" / "web-server"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytest.importorskip("pydantic")
pytest.importorskip("yaml")

import plan.service as plan_service  # noqa: E402
from plan.decompose.planner import (  # noqa: E402
    build_decompose_prompt,
    heuristic_decompose,
)
from plan.models import Criterion, NormalizedPlan  # noqa: E402
from plan.plan_types import select_for  # noqa: E402
from plan.recon.models import RepoMap  # noqa: E402
from plan.recon.org_context import read_org_context  # noqa: E402
from plan.service import PlanService  # noqa: E402

FLAG = "PFACTORY_ORG_CONTEXT"
LEAD_IN = "Organisation context for this repository"
CONTRIB_MARK = "contrib-mark-7f3a"
OWNERS_MARK = "owners-mark-2c9d"
PROMPT_MARK = "prompt-mark-51be"
SERVICE_MARK = "service-mark-e044"
TAIL_MARK = "tail-mark-a6d8"

# SHA-256 of today's prompt for _plan(), computed on origin/dev (aaf8f01f)
# before the org_context parameter existed.
GOLDEN_SHA256 = "f0779d20ce3727897ca99747ae3aa639784addf3c4ad7023550d4eb2a1614c33"
GOLDEN_TAIL = "Acceptance criteria:\n- AC#1: returns 200\n- AC#2: rejects bad input\n"


def _plan(repo_map: RepoMap | None = None) -> NormalizedPlan:
    return NormalizedPlan(
        plan_id="001-add-api",
        title="Add API",
        description="Add a REST API endpoint.",
        source_format="markdown",
        target_kind="software",
        criteria=[
            Criterion(id="AC#1", text="returns 200"),
            Criterion(id="AC#2", text="rejects bad input"),
        ],
        repo_map=repo_map,
    )


def _fake_clone(
    monkeypatch: pytest.MonkeyPatch, path: Path | None, *, ok: bool = True
) -> list[tuple[str, str | None]]:
    """Replace the recon clone with a fixed directory; return the calls made."""
    calls: list[tuple[str, str | None]] = []

    @contextlib.contextmanager
    def _clone(repo: str, base_ref: str | None = None) -> Iterator[SimpleNamespace]:
        calls.append((repo, base_ref))
        yield SimpleNamespace(ok=ok, path=path, error=None if ok else "boom")

    monkeypatch.setattr("plan.recon.clone.clone_for_recon", _clone)
    return calls


# ── The prompt ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("kwargs", [{}, {"org_context": ""}])
def test_without_a_pack_the_prompt_is_todays_prompt(kwargs: dict[str, str]) -> None:
    plan = _plan()
    prompt = build_decompose_prompt(plan, select_for(plan), **kwargs)
    assert hashlib.sha256(prompt.encode()).hexdigest() == GOLDEN_SHA256
    assert prompt.endswith(GOLDEN_TAIL)


def test_a_pack_is_appended_after_the_criteria(capsys: pytest.CaptureFixture[str]) -> None:
    plan = _plan()
    pack = f"<org-context>\n{PROMPT_MARK}\n</org-context>\n"
    prompt = build_decompose_prompt(plan, select_for(plan), org_context=pack)
    criteria_at = prompt.index("Acceptance criteria:")
    assert prompt.index(LEAD_IN) > criteria_at
    assert prompt.count(PROMPT_MARK) == 1 and prompt.index(PROMPT_MARK) > criteria_at
    assert prompt.endswith("</org-context>\n") and not prompt.endswith("\n\n")
    assert capsys.readouterr() == ("", "")


# ── The reader ──────────────────────────────────────────────────────────


def test_flag_unset_reads_nothing_and_clones_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(FLAG, raising=False)

    def _never(*_a: Any, **_k: Any) -> None:
        raise AssertionError("clone_for_recon called with the flag unset")

    monkeypatch.setattr("plan.recon.clone.clone_for_recon", _never)
    assert read_org_context("o/r", "main") == ""


def test_flag_on_returns_the_pack_with_both_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(FLAG, "TRUE")
    (tmp_path / "CONTRIBUTING.md").write_text(f"Use small PRs. {CONTRIB_MARK}\n")
    (tmp_path / "CODEOWNERS").write_text(f"* @team  # {OWNERS_MARK}\n")
    calls = _fake_clone(monkeypatch, tmp_path)

    text = read_org_context("o/r", "main")

    assert calls == [("o/r", "main")]
    assert "<org-context>" in text and CONTRIB_MARK in text and OWNERS_MARK in text
    assert capsys.readouterr() == ("", "")


def test_flag_on_cuts_a_large_claude_md_and_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv("USE_CLAUDE_MD", raising=False)
    (tmp_path / "CLAUDE.md").write_text("x" * 20_000 + TAIL_MARK)
    _fake_clone(monkeypatch, tmp_path)

    text = read_org_context("o/r")

    assert "[truncated: CLAUDE.md cut at 16000 bytes]" in text
    assert TAIL_MARK not in text


def test_flag_on_with_nothing_to_read_returns_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(FLAG, "true")
    _fake_clone(monkeypatch, tmp_path)  # empty checkout
    assert read_org_context("o/r") == ""
    _fake_clone(monkeypatch, None, ok=False)  # failed clone
    assert read_org_context("o/r") == ""
    assert read_org_context(None) == ""


def test_flag_on_with_a_broken_builder_logs_and_returns_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(FLAG, "true")
    (tmp_path / "CONTRIBUTING.md").write_text(CONTRIB_MARK)
    _fake_clone(monkeypatch, tmp_path)

    def _boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("builder broke")

    monkeypatch.setattr("factory_common.org_context.build_org_context", _boom)
    with caplog.at_level(logging.WARNING, logger="plan.recon.org_context"):
        assert read_org_context("o/r") == ""
    assert [r for r in caplog.records if "builder broke" in r.getMessage()]


# ── The plan service ────────────────────────────────────────────────────


def _service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[PlanService, Any, list[tuple[str | None, str | None]]]:
    svc = PlanService(store_dir=tmp_path)
    session = svc.ingest_text(
        "# Refund API\n\n## Acceptance Criteria\n\n- refunds are idempotent\n", title="Refund API"
    )
    session.repo = "o/r"
    calls: list[tuple[str | None, str | None]] = []

    def _read(repo: str | None, base_ref: str | None = None) -> str:
        calls.append((repo, base_ref))
        return SERVICE_MARK

    monkeypatch.setattr(plan_service, "read_org_context", _read)
    return svc, session, calls


def test_the_service_reads_the_pack_only_for_an_llm_and_a_read_repository(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc, session, calls = _service(monkeypatch, tmp_path)
    llm = object()

    assert svc._org_context(session, _plan(RepoMap(available=True)), llm) == SERVICE_MARK
    assert calls == [("o/r", session.base_ref)]

    assert svc._org_context(session, _plan(RepoMap(available=True)), None) == ""
    assert svc._org_context(session, _plan(None), llm) == ""
    assert svc._org_context(session, _plan(RepoMap(available=False)), llm) == ""
    assert len(calls) == 1


def test_the_service_passes_the_pack_to_decompose(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    svc, session, _calls = _service(monkeypatch, tmp_path)
    plan = _plan(RepoMap(available=True))
    descriptor = select_for(plan)
    seen: dict[str, Any] = {}

    def _decompose(p: NormalizedPlan, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return heuristic_decompose(p, descriptor)

    monkeypatch.setattr(plan_service, "decompose", _decompose)
    svc._decompose(session, plan, descriptor, llm=object())
    assert seen["org_context"] == SERVICE_MARK
