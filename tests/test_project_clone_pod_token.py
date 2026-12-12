#!/usr/bin/env python3
"""Tests for #1190 (Factory#3890) — pod GitHub token fallback for private repo clones."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

_WEB_SERVER = Path(__file__).parent.parent / "apps" / "web-server"
if str(_WEB_SERVER) not in sys.path:
    sys.path.insert(0, str(_WEB_SERVER))

from server.routes.projects import ProjectCreate, create_project  # noqa: E402
from server.services import auto_fix_service  # noqa: E402
from server.services.project_workspace_service import (  # noqa: E402
    _git_askpass_env,
    pod_github_credential,
)


def _run_askpass(env: dict[str, str], prompt: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - test executes its own generated askpass helper
        [env["GIT_ASKPASS"], prompt],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_pod_credential_url_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.delenv("GH_TOKEN", raising=False)

    valid_urls = [
        "https://github.com/o/r",
        "https://github.com/o/r.git",
        "https://GitHub.com/o/r/",
    ]
    for url in valid_urls:
        assert pod_github_credential(url) == ("x-access-token", "tok"), url

    rejected_urls = [
        "http://github.com/o/r",
        "https://gitlab.com/o/r",
        "https://github.com.evil.test/o/r",
        "https://g\u0131thub.com/o/r",  # dotless i; (?i) would fold it
        "https://github.com:443/o/r",
        "https://github.com:/o/r",
        "https://u@github.com/o/r",
        "https://github.com/o/r?x=1",
        "https://github.com/o/r#f",
        "https://github.com/o/r/extra",
        "git@github.com:o/r.git",
    ]
    for url in rejected_urls:
        assert pod_github_credential(url) is None, url

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert pod_github_credential("https://github.com/o/r") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("env_var", ["GITHUB_TOKEN", "GH_TOKEN"])
async def test_create_project_uses_pod_token(
    env_var: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = "GH_TOKEN" if env_var == "GITHUB_TOKEN" else "GITHUB_TOKEN"
    monkeypatch.delenv(other, raising=False)
    monkeypatch.setenv(env_var, "tok")

    recorded: dict[str, object] = {}

    def fake_load_projects() -> dict:
        return {}

    def fake_save_projects(data: dict) -> None:
        pass

    async def fake_clone(**kwargs: object) -> Path:
        recorded.update(kwargs)
        path = tmp_path / "o-r"
        path.mkdir(exist_ok=True)
        return path

    monkeypatch.setattr("server.routes.projects.load_projects", fake_load_projects)
    monkeypatch.setattr("server.routes.projects.save_projects", fake_save_projects)
    monkeypatch.setattr("server.routes.projects.clone_or_update", fake_clone)

    await create_project(ProjectCreate(gitUrl="https://github.com/o/r.git"))

    assert recorded["credential"] == ("x-access-token", "tok")


@pytest.mark.asyncio
async def test_stored_credential_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.delenv("GH_TOKEN", raising=False)

    recorded: dict[str, object] = {}

    def fake_load_projects() -> dict:
        return {}

    def fake_save_projects(data: dict) -> None:
        pass

    async def fake_resolve(cred_id: str) -> tuple[str, str]:
        assert cred_id == "c1"
        return ("user", "stored")

    async def fake_clone(**kwargs: object) -> Path:
        recorded.update(kwargs)
        path = tmp_path / "o-r"
        path.mkdir(exist_ok=True)
        return path

    monkeypatch.setattr("server.routes.projects.load_projects", fake_load_projects)
    monkeypatch.setattr("server.routes.projects.save_projects", fake_save_projects)
    monkeypatch.setattr("server.routes.projects._resolve_git_credential", fake_resolve)
    monkeypatch.setattr("server.routes.projects.clone_or_update", fake_clone)

    await create_project(ProjectCreate(gitUrl="https://github.com/o/r.git", gitCredentialId="c1"))

    assert recorded["credential"] == ("user", "stored")


def test_askpass_answers_only_the_bound_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_PASS_PROMPT", raising=False)

    with _git_askpass_env("x-access-token", "tok", host="github.com") as env:
        good = _run_askpass(env, "Password for 'https://x-access-token@github.com': ")
        assert good.returncode == 0
        assert good.stdout == "tok"

        evil = _run_askpass(env, "Password for 'https://x-access-token@evil.test': ")
        assert evil.returncode == 1
        assert evil.stdout == ""

        user = _run_askpass(env, "Username for 'https://github.com': ")
        assert user.returncode == 0
        assert user.stdout == "x-access-token"

    with _git_askpass_env("x-access-token", "tok") as env:
        unbound = _run_askpass(env, "Password for 'https://x-access-token@evil.test': ")
        assert unbound.returncode == 0
        assert unbound.stdout == "tok"


def test_askpass_env_disables_credential_helpers() -> None:
    for kwargs in ({}, {"host": "github.com"}):
        with _git_askpass_env("x-access-token", "tok", **kwargs) as env:
            assert env["GIT_CONFIG_COUNT"] == "1"
            assert env["GIT_CONFIG_KEY_0"] == "credential.helper"
            assert env["GIT_CONFIG_VALUE_0"] == ""


@pytest.mark.asyncio
async def test_pull_clone_uses_pod_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.delenv("GH_TOKEN", raising=False)

    gh_path = tmp_path / "o-r"
    gh_path.mkdir()
    gl_path = tmp_path / "o-gl"
    gl_path.mkdir()

    projects_fixture = {
        "proj-gh": {
            "path": str(gh_path),
            "name": "r",
            "clonedFrom": "https://github.com/o/r.git",
        },
        "proj-gl": {
            "path": str(gl_path),
            "name": "gl",
            "clonedFrom": "https://gitlab.com/o/gl.git",
        },
    }

    with (
        patch("server.routes.projects.load_projects", return_value=projects_fixture),
        patch(
            "server.services.project_workspace_service.clone_or_update",
            new=AsyncMock(return_value=gh_path),
        ) as mock_clone,
    ):
        await auto_fix_service._pull_clone_if_any("proj-gh")
        assert mock_clone.await_args is not None
        assert mock_clone.await_args.kwargs["credential"] == ("x-access-token", "tok")

        mock_clone.reset_mock()
        await auto_fix_service._pull_clone_if_any("proj-gl")
        assert mock_clone.await_args is not None
        assert mock_clone.await_args.kwargs["credential"] is None
