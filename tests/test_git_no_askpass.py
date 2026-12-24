"""A git call without a token never starts an askpass program (#1259).

``git credential fill`` asks for a password the same way a clone does, offline.
"""

import os
import subprocess
from pathlib import Path

import pytest

from plan import stage_machine
from plan.recon import clone
from plan.recon.clone import _hardened_env


def _ask(env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=example.invalid\n\n",
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _desktop_askpass(tmp_path: Path, monkeypatch) -> Path:
    """Every place git looks for an askpass program, all writing one marker."""
    marker = tmp_path / "asked"
    script = tmp_path / "askpass.sh"
    script.write_text(f"#!/bin/sh\necho x >> {marker}\necho x\n")
    script.chmod(0o700)
    (tmp_path / "xdg" / "git").mkdir(parents=True)
    (tmp_path / "xdg" / "git" / "config").write_text(f"[core]\n\taskPass = {script}\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("SSH_ASKPASS", str(script))
    monkeypatch.setenv("GIT_ASKPASS", str(script))
    return marker


def test_recon_git_without_a_token_starts_no_askpass(tmp_path, monkeypatch):
    marker = _desktop_askpass(tmp_path, monkeypatch)
    env = _hardened_env(str(tmp_path))
    assert "SSH_ASKPASS" not in env
    result = _ask(env, tmp_path)
    assert not marker.exists()
    assert result.returncode != 0


def test_recon_git_with_a_token_uses_its_own_helper(tmp_path, monkeypatch):
    marker = _desktop_askpass(tmp_path, monkeypatch)
    result = _ask(_hardened_env(str(tmp_path), token="t0ken"), tmp_path)
    assert "password=t0ken" in result.stdout
    assert not marker.exists()


@pytest.mark.parametrize(
    "url", ["https://github.com/o/r.git", "https://dev.azure.com/o/r", "git@gitlab.com:o/r.git"]
)
def test_the_suite_does_not_clone_from_a_real_host(tmp_path, url):
    """The conftest fixture answers; git stays offline even if it is removed."""
    env = {**os.environ, "GIT_ALLOW_PROTOCOL": "file"}
    for run in (clone._run_git, stage_machine._run_git):
        with pytest.raises(subprocess.CalledProcessError) as err:
            run(["clone", url, "r"], cwd=str(tmp_path), env=env)
        assert err.value.stderr == "offline test"
