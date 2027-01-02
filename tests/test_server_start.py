"""#1350: the web server starts on a clean copy, without PYTHONPATH."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

WEB_SERVER = Path(__file__).resolve().parents[1] / "apps" / "web-server"
_START_LIMIT = 120


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2):  # noqa: S310 - local test server
            return True
    except urllib.error.HTTPError:
        return True  # it serves, whatever it says to an anonymous caller
    except OSError:
        return False


def test_the_server_starts_without_pythonpath(tmp_path):
    for package in ("fastapi", "uvicorn", "sqlalchemy"):  # apps/web-server/requirements.txt
        pytest.importorskip(package)
    port = _free_port()
    # Only what a fresh shell has: no PYTHONPATH, DATABASE_URL or other CI settings.
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    env |= {"APP_HOST": "127.0.0.1", "APP_PORT": str(port)}
    log = tmp_path / "server.log"
    with log.open("w") as out:
        server = subprocess.Popen(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "server.main"],
            cwd=WEB_SERVER,
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + _START_LIMIT
            ready = False
            while not ready and server.poll() is None and time.monotonic() < deadline:
                ready = _answers(f"http://127.0.0.1:{port}/api/health")
                time.sleep(0.2)
        finally:
            server.terminate()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    assert ready, log.read_text()[-3000:]
