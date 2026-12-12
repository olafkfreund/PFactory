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
    _bound_prompt_host,
    _git_askpass_env,
    _no_credential_helper_env,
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


def test_askpass_env_disables_credential_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_CONFIG_PARAMETERS", raising=False)
    for kwargs in ({}, {"host": "github.com"}):
        with _git_askpass_env("x-access-token", "tok", **kwargs) as env:
            assert env["GIT_CONFIG_PARAMETERS"] == (
                "'credential.helper=' 'credential.useHttpPath=false'"
            )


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


def test_bound_prompt_host_follows_git_spelling():
    """The bound host is spelled as git prints it; other URLs stay unbound (diff review r1)."""
    assert _bound_prompt_host("https://github.com/o/r.git", "x-access-token") == "github.com"
    assert _bound_prompt_host("https://GitHub.com/o/r/", "x-access-token") == "GitHub.com"
    assert _bound_prompt_host("https://git.example.com:8443/o/r", "u") is None
    assert _bound_prompt_host("http://host.test/o/r", "u") is None
    assert _bound_prompt_host("https://github.com/o/r", "a+b") is None


def test_askpass_matches_the_exact_prompt():
    """Only git's exact prompt gets the password, for a mixed-case host too."""
    with _git_askpass_env("x-access-token", "tok", host="GitHub.com") as env:
        assert (
            _run_askpass(env, "Password for 'https://x-access-token@GitHub.com': ").stdout == "tok"
        )
        longer = _run_askpass(env, "Password for 'https://x-access-token@GitHub.com.evil.test': ")
        assert (longer.stdout, longer.returncode) == ("", 1)
        suffixed = _run_askpass(env, "Password for 'https://x-access-token@GitHub.com': extra")
        assert (suffixed.stdout, suffixed.returncode) == ("", 1)


def test_unbound_credential_ignores_an_inherited_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    """An inherited GIT_PASS_PROMPT never binds a credential given no host."""
    monkeypatch.setenv("GIT_PASS_PROMPT", "Password for 'https://u@elsewhere.test'")
    with _git_askpass_env("u", "tok") as env:
        assert env["GIT_PASS_PROMPT"] == ""
        assert _run_askpass(env, "Password for 'https://u@git.example.com:8443': ").stdout == "tok"


def test_credential_helper_reset_wins_over_inherited_git_config(monkeypatch, tmp_path):
    """Git's effective config: an inherited helper is reset last; useHttpPath is off."""
    monkeypatch.setenv(
        "GIT_CONFIG_PARAMETERS", "'credential.helper=cache' 'credential.useHttpPath=true'"
    )
    env = {**os.environ, **_no_credential_helper_env()}

    def git_config(*args: str) -> list[str]:
        out = subprocess.run(  # noqa: S603 - fixed git argv in a test
            ["git", "config", *args],  # noqa: S607 - git from PATH, as the service runs it
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return out.stdout.splitlines()

    assert git_config("--get-all", "credential.helper")[-1] == ""
    assert git_config("--get", "credential.useHttpPath") == ["false"]
