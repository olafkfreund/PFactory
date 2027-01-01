"""#1350: the web server starts on a clean copy, without PYTHONPATH."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

WEB_SERVER = Path(__file__).resolve().parents[1] / "apps" / "web-server"


def test_the_server_imports_without_pythonpath(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["HOME"] = str(tmp_path)
    run = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-c", "import server.main"],
        cwd=WEB_SERVER,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
