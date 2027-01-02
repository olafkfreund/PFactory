"""CI tests the service on the Python its image ships (Factory#4000)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
# One job stays on the oldest Python a user can run on (CONTRIBUTING.md).
FLOOR_JOB, FLOOR = "critical-fast", "3.12"


def test_service_test_jobs_run_on_the_shipped_python():
    base = (ROOT / "docker/base.Dockerfile").read_text()
    shipped = re.search(r'"python-(3\.\d+)>=', base)[1]
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    versions = {
        name: step["with"]["python-version"]
        for name, job in jobs.items()
        if "requirements-test.txt" in str(job["steps"])
        for step in job["steps"]
        if "python-version" in step.get("with", {})
    }
    assert FLOOR_JOB in versions
    assert versions == {n: FLOOR if n == FLOOR_JOB else shipped for n in versions}
