"""Image, CI and the developer shell install the one committed lock (Factory#4091)."""

import re
from pathlib import Path

from packaging.requirements import Requirement

_ROOT = Path(__file__).resolve().parent.parent
_INPUTS = ("apps/backend/requirements.txt", "apps/web-server/requirements.txt")
# docker/base.Dockerfile builds the first (Factory#4000); the second is for Python < 3.11.
_NOT_LOCKED = {"real-ladybug", "tomli"}


def _read(path: str) -> str:
    return (_ROOT / path).read_text(encoding="utf-8")


def _names(text: str) -> set[str]:
    found = re.findall(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", text, re.M)
    return {re.sub(r"[-_.]+", "-", name).lower() for name in found}


def test_every_declared_package_is_locked_with_hashes() -> None:
    lock = _read("requirements.lock")
    declared = set().union(*(_names(_read(path)) for path in _INPUTS))
    assert declared - _names(lock) == _NOT_LOCKED
    for entry in re.split(r"^(?=[a-z0-9-]+==)", lock, flags=re.M)[1:]:
        assert "--hash=sha256:" in entry, entry


def test_the_wheel_of_the_base_image_satisfies_the_requirement() -> None:
    # The lock leaves it out, so only this compares the two.
    built = re.search(r"real_ladybug==(\S+)", _read("docker/base.Dockerfile"))
    lines = _read(_INPUTS[0]).splitlines()
    wanted = [Requirement(line.split("#")[0]) for line in lines if line.startswith("real_ladybug")]
    assert built and wanted
    assert all(req.specifier.contains(built[1]) for req in wanted)


def test_every_ci_job_on_the_shipped_python_installs_the_lock() -> None:
    jobs = re.split(r"^(?=  [a-z0-9-]+:$)", _read(".github/workflows/ci.yml"), flags=re.M)
    shipped = [job for job in jobs if 'python-version: "3.15"' in job]
    assert shipped
    for job in shipped:
        assert "uv pip install -r requirements.txt" not in job, job.splitlines()[0]
        if "web-server" in job and "uv pip install" in job:
            assert "--require-hashes -r ../../requirements.lock" in job, job.splitlines()[0]


def test_the_shell_has_the_python_and_node_of_the_image() -> None:
    flake = _read("flake.nix")
    assert set(re.findall(r"python3\d\d", flake)) == {"python315"}
    assert set(re.findall(r"--python python(\S+)", flake)) == {"3.15"}
    assert set(re.findall(r"nodejs_(\d+)", flake)) == {_read(".nvmrc").strip()}
    assert set(re.findall(r"^FROM \S*node:(\d+)", _read("Dockerfile"), re.M)) == {
        _read(".nvmrc").strip()
    }


def test_the_test_files_the_shell_names_exist() -> None:
    named = re.findall(r"tests/test_\w+\.py", _read("flake.nix"))
    assert named and [path for path in named if not (_ROOT / path).is_file()] == []
