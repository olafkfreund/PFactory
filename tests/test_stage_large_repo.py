"""Stage setup against a repository over the lookup limits, with real git (#1250)."""

from __future__ import annotations

import logging
import subprocess
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import plan.recon.clone as clone_mod
import plan.stage_machine as sm
from plan.service import PlanService
from plan.stage_policy import STAGES, StageJobState, StagePolicy, StageSetupError, load_stage_policy
from tests.conftest import persist
from tests.fake_session_store import FakeSessionStore
from tests.test_issue_stage_machine import Comment, Provider as ApprovalProvider

_WHO = ["-c", "user.name=t", "-c", "user.email=t@example.test"]


def _git(cwd, *args: str) -> str:
    return subprocess.run(
        ["git", *_WHO, *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(src, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(src, "add", "-A")
    _git(src, "commit", "-qm", "files")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A local remote on branch ``dev``; git may use ``file://`` for this test only."""
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q", "-b", "dev")
    _git(src, "config", "uploadpack.allowFilter", "true")
    _commit(
        src,
        {
            ".factory.yml": "approvers: ['@lead']\n",
            ".github/CODEOWNERS": "* @owner\n",
            "a.txt": "a\n",
            "docs/big.txt": "b\n",
        },
    )
    real = clone_mod._hardened_env

    def local_env(home, token=""):
        return {**real(home, token), "GIT_ALLOW_PROTOCOL": "file"}

    monkeypatch.setattr(clone_mod, "_hardened_env", local_env)
    monkeypatch.setattr(sm, "_hardened_env", local_env)
    return src


class Provider:
    """Fails the first PR call, as a setup that pushed and then stopped."""

    def __init__(self) -> None:
        self.fail = True

    async def create_pr(self, **_kwargs):
        if self.fail:
            self.fail = False
            raise RuntimeError("PR API down")
        return {"number": 7, "web_url": "https://example.test/7"}

    async def fetch_prs(self, _filters):
        return []


def _state(src) -> StageJobState:
    return StageJobState(
        "tenant",
        "gitlab",
        f"file://{src}",
        5,
        base_ref="dev",
        source_branch="factory/5-fix",
        artifact_slug="slug",
        stage_status="bootstrap_pending",
    )


async def _setup(state, provider):
    def remember(sha):
        state.pending_head_sha = sha

    return await sm.bootstrap_intent_pr(
        state, provider, "Fix", title="Fix", intent_markdown="text\n", before_push=remember
    )


async def _pushed(src) -> tuple[StageJobState, Provider]:
    state, provider = _state(src), Provider()
    with pytest.raises(RuntimeError, match="PR API down"):
        await _setup(state, provider)
    return state, provider


def test_policy_of_a_repository_over_the_limits_is_read(repo, monkeypatch):
    monkeypatch.setattr(clone_mod, "_MAX_FILES", 2)

    policy = load_stage_policy(f"file://{repo}", "dev")

    assert policy.approvers["intent"] == ("@lead",)
    assert policy.codeowners == (("*", ("@owner",)),)


def test_policy_of_a_repository_without_policy_files_is_read(repo):
    _git(repo, "rm", "-rq", ".factory.yml", ".github")
    _git(repo, "commit", "-qm", "no policy")

    policy = load_stage_policy(f"file://{repo}", "dev")

    assert (policy.approvers, policy.codeowners) == ({}, ())
    assert policy.stages == STAGES


def test_policy_file_left_out_of_the_checkout_is_an_error(repo, monkeypatch):
    monkeypatch.setattr(clone_mod, "_sparse_patterns", lambda _paths: ["/a.txt"])

    with pytest.raises(StageSetupError, match="missing a requested file"):
        load_stage_policy(f"file://{repo}", "dev")


@pytest.mark.parametrize("link", ["x", "x/y"])
def test_symlinked_ancestor_is_checked_out_at_any_depth(repo, link):
    _commit(repo, {"real/y/z.txt": "z\n", "x/other.txt": "o\n"})
    if link == "x":
        _git(repo, "rm", "-rq", "x")
    (repo / link).parent.mkdir(parents=True, exist_ok=True)
    (repo / link).symlink_to(repo / "real")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "link")

    with clone_mod.clone_for_recon(f"file://{repo}", "dev", only=("x/y/z.txt",)) as clone:
        assert clone.ok, clone.error
        assert (clone.path / link).is_symlink()
        assert not (clone.path / "a.txt").exists()
        assert not (clone.path / "x" / "other.txt").exists()


def test_symlinked_codeowners_directory_is_still_refused(repo):
    _git(repo, "mv", ".github", "elsewhere")
    (repo / ".github").symlink_to("elsewhere")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "link")

    with pytest.raises(StageSetupError, match="regular file"):
        load_stage_policy(f"file://{repo}", "dev")


def test_oversize_policy_file_gives_the_reason(repo, monkeypatch):
    monkeypatch.setattr(clone_mod, "_MAX_REPO_MB", 0)

    with pytest.raises(StageSetupError, match="could not be read: repo exceeds 0 MB"):
        load_stage_policy(f"file://{repo}", "dev")


@pytest.mark.asyncio
async def test_retry_finds_its_pushed_branch_over_the_limits(repo, monkeypatch):
    state, provider = await _pushed(repo)
    pushed = _git(repo, "rev-parse", "factory/5-fix")
    monkeypatch.setattr(clone_mod, "_MAX_FILES", 2)
    # A real retry is later, so a second commit of the same text would not be the same one.
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2031-01-01T00:00:00 +0000")

    result = await _setup(state, provider)

    assert (result.pr_number, result.head_sha) == (7, pushed)
    assert _git(repo, "rev-parse", "factory/5-fix") == pushed


@pytest.mark.asyncio
async def test_foreign_commit_is_refused_over_the_limits(repo, monkeypatch):
    state, provider = await _pushed(repo)
    _git(repo, "checkout", "-q", "factory/5-fix")
    _commit(repo, {"theirs.txt": "x\n"})
    theirs = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "dev")
    monkeypatch.setattr(clone_mod, "_MAX_FILES", 2)

    with pytest.raises(StageSetupError, match="not the pending commit"):
        await _setup(state, provider)

    assert _git(repo, "rev-parse", "factory/5-fix") == theirs


@pytest.mark.asyncio
async def test_foreign_branch_without_the_intent_file_is_refused(repo, monkeypatch):
    _git(repo, "checkout", "-q", "-b", "factory/5-fix")
    _commit(repo, {"theirs.txt": "x\n"})
    theirs = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "dev")
    monkeypatch.setattr(clone_mod, "_MAX_FILES", 2)

    with pytest.raises(StageSetupError, match="not the pending commit"):
        await _setup(_state(repo), Provider())

    assert _git(repo, "rev-parse", "factory/5-fix") == theirs


@pytest.mark.asyncio
async def test_refused_push_gives_a_reason_and_keeps_the_branch(repo):
    _git(repo, "branch", "factory/5-fix", "dev")
    _git(repo, "checkout", "-q", "factory/5-fix")
    _commit(repo, {"theirs.txt": "x\n"})
    theirs = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "dev")
    state = _state(repo)
    state.stage_status = "draft"  # skip the lookup: it could not see the branch

    with pytest.raises(StageSetupError, match="push of factory/5-fix was refused"):
        await _setup(state, Provider())

    assert _git(repo, "rev-parse", "factory/5-fix") == theirs


def test_poller_logs_the_reason(monkeypatch, caplog):
    from server.background import stage_poller

    monkeypatch.setattr(
        stage_poller, "get_settings", lambda: SimpleNamespace(ISSUE_STAGES_ENABLED=True)
    )
    session = SimpleNamespace(
        session_id="s1",
        status="draft",
        bootstrap_owed=False,
        rejected_text=None,
        stage_state={"stage_status": "bootstrap_pending"},
    )

    class Service:
        def _list_sessions(self):
            return [session], 1

        def bootstrap_issue_stage(self, *_args, **_kwargs):
            raise StageSetupError("delete factory/5-fix")

    with caplog.at_level(logging.WARNING):
        stage_poller.poll_active_issue_stages(Service())

    assert "delete factory/5-fix" in caplog.text


@pytest.mark.parametrize("state", ["bootstrap_pending", "draft"])
def test_poller_logs_only_a_safe_text(monkeypatch, caplog, state):
    from server.background import stage_poller

    monkeypatch.setattr(
        stage_poller, "get_settings", lambda: SimpleNamespace(ISSUE_STAGES_ENABLED=True)
    )
    raw = {"stage_status": state, "pr_number": 1, "current_stage": "spec"}
    sessions = [
        SimpleNamespace(
            session_id=name,
            status="draft",
            bootstrap_owed=False,
            rejected_text=None,
            stage_state=raw,
        )
        for name in ("s1", "s2")
    ]
    errors = {"s1": RuntimeError("secret-text"), "s2": StageSetupError("fix the policy")}

    class Service:
        def _list_sessions(self):
            return sessions, 2

        def bootstrap_issue_stage(self, session_id, **_kwargs):
            raise errors[session_id]

        def poll_issue_stage(self, session_id):
            raise errors[session_id]

    with caplog.at_level(logging.WARNING):
        stage_poller.poll_active_issue_stages(Service())

    assert "RuntimeError" in caplog.text
    assert "secret-text" not in caplog.text
    assert "fix the policy" in caplog.text


def test_only_never_checks_out_the_whole_repository(repo, monkeypatch):
    calls = []
    real = clone_mod._run_git

    def record(args, **kwargs):
        calls.append(args)
        return real(args, **kwargs)

    monkeypatch.setattr(clone_mod, "_run_git", record)

    load_stage_policy(f"file://{repo}", "dev")

    assert "--no-checkout" in calls[0]


def test_invalid_policy_gives_the_reason(repo):
    _commit(repo, {".factory.yml": "approvers: ['lead']\n"})

    with pytest.raises(StageSetupError, match="invalid stage approvers"):
        load_stage_policy(f"file://{repo}", "dev")


@pytest.mark.asyncio
async def test_base_clone_timeout_gives_a_reason(repo):
    state = _state(repo)
    state.stage_status = "draft"

    def slow(args, **_kwargs):
        raise subprocess.TimeoutExpired(args, 90)

    with pytest.raises(StageSetupError, match="base branch clone timed out"):
        await sm.bootstrap_intent_pr(
            state, Provider(), "Fix", title="Fix", intent_markdown="text\n", git_runner=slow
        )


def test_spec_approval_reads_its_branch_over_the_limits(repo, monkeypatch):
    _git(repo, "checkout", "-q", "-b", "factory/5-fix")
    svc = PlanService(persist=False, session_store=FakeSessionStore())
    session = svc.ingest_text(
        "# Fix\n## Acceptance Criteria\n- old behavior",
        provider="github",
        origin_issue_number=5,
    )
    spec = sm.render_stage_spec(session, "slug").replace("old behavior", "new behavior")
    _commit(repo, {"spec/slug.md": spec})
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "dev")
    state = _state(repo)
    state.provider, state.stage_status, state.current_stage = "github", "draft", "spec"
    state.pr_number, state.head_sha = 7, head
    state.last_comment_since = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    session.stage_state = asdict(state)
    persist(svc, session)

    class LiveProvider(ApprovalProvider):
        def __init__(self):
            super().__init__()
            self._gh_client = self

        async def fetch_pr(self, _number):
            return SimpleNamespace(state="open", target_branch="dev")

        async def get_pr_head_sha(self, _number):
            return head

        async def fetch_pr_comments(self, _number, since=None):
            user = {"user": {"id": 7}}
            return [Comment("c1", "alice", "/approve spec", datetime.now(UTC), user)]

    async def advance(state, _provider, _reviewed, **_kwargs):
        state.current_stage = "plan"
        return state

    monkeypatch.setattr(
        sm, "load_stage_policy", lambda *_args: StagePolicy("base", ("spec",), {}, ())
    )
    monkeypatch.setattr(sm, "advance_stage_on_pr", advance)
    monkeypatch.setattr(clone_mod, "_MAX_FILES", 2)

    result = svc.poll_issue_stage(session.session_id, provider=LiveProvider())

    assert "new behavior" in result.plan.raw_text
    assert result.stage_state["current_stage"] == "plan"
