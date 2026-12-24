"""The Dockerfile step that installs rmux stops at the first failure."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest


def _rmux_step() -> str:
    """The shell text of the rmux `RUN`, as Docker reads it."""
    dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
    lines = dockerfile.read_text(encoding="utf-8").splitlines()
    text = "\n".join(x for x in lines if not x.lstrip().startswith("#"))
    [run] = [
        x
        for x in text.replace("\\\n", " ").splitlines()
        if x.startswith("RUN ") and "rmux.tar.gz" in x
    ]
    return run.removeprefix("RUN ")


def _shim(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def test_the_rmux_download_is_retried() -> None:
    assert "curl -fsSL --retry 5 --retry-max-time 300 " in _rmux_step()


@pytest.mark.parametrize(
    ("case", "with_rmux", "ok", "unpacked"),
    [
        ("good", "true", True, True),
        ("wrong checksum", "true", False, False),
        ("failed download", "true", False, False),
        ("no binary", "true", False, True),
        ("failed unpack", "true", False, True),
        ("good", "false", True, False),
    ],
)
def test_the_rmux_step_stops_at_the_first_failure(
    tmp_path: Path, case: str, with_rmux: str, ok: bool, unpacked: bool
) -> None:
    """The Dockerfile's own rmux `RUN`, with a fake download."""
    bin_dir, shims = tmp_path / "bin", tmp_path / "shims"
    bin_dir.mkdir()
    shims.mkdir()
    # Every path the step writes to moves into tmp_path.
    script = _rmux_step().replace("/usr/local/bin", str(bin_dir))
    script = script.replace("/tmp/rmux", f"{tmp_path}/work-rmux")  # noqa: S108
    assert "/usr/local/bin" not in script and "/tmp/rmux" not in script  # noqa: S108

    member = tmp_path / "member"
    _shim(member, "echo rmux")
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(member, arcname="other" if case == "no binary" else "rmux")
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()

    fetch = 'while [ "$1" != -o ]; do shift; done; cp "$ARCHIVE" "$2"'
    _shim(shims / "curl", "exit 22" if case == "failed download" else fetch)
    _shim(shims / "uname", "echo x86_64")
    tar_ran = tmp_path / "tar-ran"
    unpack = f'touch "{tar_ran}"; "{shutil.which("tar")}" "$@"'
    # A tar that fails after writing the binary: only `set -e` sees that.
    _shim(shims / "tar", unpack + ("; exit 2" if case == "failed unpack" else ""))

    result = subprocess.run(  # noqa: S603 - the repository's own Dockerfile step
        ["sh", "-c", script],  # noqa: S607
        check=False,
        cwd=tmp_path,
        capture_output=True,
        timeout=60,
        env={
            "PATH": f"{shims}{os.pathsep}{os.environ['PATH']}",
            "ARCHIVE": str(archive),
            "WITH_RMUX": with_rmux,
            "RMUX_VERSION": "0.0.0",
            "RMUX_SHA256_AMD64": "0" * 64 if case == "wrong checksum" else sha,
        },
    )

    assert (result.returncode == 0) is ok, result.stderr
    assert tar_ran.exists() is unpacked
    assert (bin_dir / "rmux").exists() is (ok and with_rmux == "true")
