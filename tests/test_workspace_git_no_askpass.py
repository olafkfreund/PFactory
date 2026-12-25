"""The web server's git calls start no askpass program and no prompt (#1259)."""

import asyncio

from server.services.project_workspace_service import _run_git


def test_workspace_git_env_allows_no_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("SSH_ASKPASS", "/desktop")
    monkeypatch.setenv("GIT_ASKPASS", "/desktop")
    # The test runner may export these; _run_git must set them itself.
    monkeypatch.delenv("GIT_TERMINAL_PROMPT", raising=False)
    monkeypatch.delenv("SSH_ASKPASS_REQUIRE", raising=False)
    out = tmp_path / "env"
    git = tmp_path / "git"
    git.write_text(f"#!/bin/sh\nenv > {out}\n")
    git.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    for extra_env, askpass in ((None, ""), ({"GIT_ASKPASS": "/helper"}, "/helper")):
        asyncio.run(_run_git(["fetch"], cwd=tmp_path, timeout=30, extra_env=extra_env))
        env = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
        assert env["GIT_ASKPASS"] == askpass
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["SSH_ASKPASS_REQUIRE"] == "never"
        assert "SSH_ASKPASS" not in env
