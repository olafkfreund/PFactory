"""The signature checks wait for a late registry, and a release can be rerun on its own tag."""

# Runs the repository's own scripts with fake tools.
# ruff: noqa: S603, S607

import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / ".github" / "scripts"
WORKFLOWS = ROOT / ".github" / "workflows"
DIGEST = "sha256:" + "a" * 64
SIG = "sha256-" + "a" * 64 + ".sig"

# Fails until call FAKE_OK_FROM (0 = always), like a registry that is late.
FAKE_COSIGN = f"""#!/usr/bin/env bash
echo x >> "$FAKE_LOG/cosign"
n=$(wc -l < "$FAKE_LOG/cosign")
if [ "$FAKE_OK_FROM" -gt 0 ] && [ "$n" -ge "$FAKE_OK_FROM" ]; then
  echo "Signatures for an image tag: repo:{SIG}"
  exit 0
fi
echo "${{FAKE_MISS:-no signatures found}}"
exit "${{FAKE_MISS_RC:-10}}"
"""
FAKE_SLEEP = '#!/usr/bin/env bash\necho "$1" >> "$FAKE_LOG/sleep"\n'


def _env(tmp_path: Path, **fakes: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in fakes.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    return {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(tmp_path),
    }


def _calls(tmp_path: Path, name: str) -> int:
    log = tmp_path / name
    return len(log.read_text().splitlines()) if log.exists() else 0


def _signature(tmp_path: Path, script: str, *args: str, ok_from: int, **extra: str):
    env = _env(tmp_path, cosign=FAKE_COSIGN, sleep=FAKE_SLEEP)
    env.update(FAKE_OK_FROM=str(ok_from), **extra)
    return subprocess.run(
        ["bash", str(SCRIPTS / script), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _assert_location(tmp_path: Path, **kwargs):
    return _signature(tmp_path, "assert-signature-location.sh", "repo", DIGEST, **kwargs)


@pytest.mark.parametrize(("ok_from", "sleeps"), [(1, 0), (3, 2), (7, 6)])
def test_signature_location_passes_when_the_tag_appears(tmp_path, ok_from, sleeps):
    run = _assert_location(tmp_path, ok_from=ok_from)
    assert run.returncode == 0, run.stdout + run.stderr
    assert (_calls(tmp_path, "cosign"), _calls(tmp_path, "sleep")) == (ok_from, sleeps)


@pytest.mark.parametrize(
    ("miss", "rc"),
    [
        ("No Supply Chain Security Related Artifacts found", "0"),
        (f"GET .../manifests/{SIG}: MANIFEST_UNKNOWN", "1"),
        ("Signatures for an image tag: repo:sha256-" + "b" * 64 + ".sig", "0"),
    ],
    ids=["never-appears", "error-naming-the-tag", "another-digest"],
)
def test_signature_location_still_fails(tmp_path, miss, rc):
    run = _assert_location(tmp_path, ok_from=0, FAKE_MISS=miss, FAKE_MISS_RC=rc)
    assert run.returncode == 1
    assert "NOT at the legacy tag" in run.stdout and miss in run.stdout
    assert (_calls(tmp_path, "cosign"), _calls(tmp_path, "sleep")) == (7, 6)


def test_retry_passes_a_late_verify(tmp_path):
    run = _signature(tmp_path, "retry-signature-check.sh", "cosign", "verify", ok_from=4)
    assert run.returncode == 0, run.stdout + run.stderr
    assert (_calls(tmp_path, "cosign"), _calls(tmp_path, "sleep")) == (4, 3)


def test_retry_keeps_the_failure_of_a_wrong_signature(tmp_path):
    run = _signature(
        tmp_path,
        "retry-signature-check.sh",
        "cosign",
        "verify",
        ok_from=0,
        FAKE_MISS="no matching signatures",
        FAKE_MISS_RC="12",
    )
    assert run.returncode == 12
    assert (_calls(tmp_path, "cosign"), _calls(tmp_path, "sleep")) == (7, 6)
    assert run.stdout.count("no matching signatures") == 7


def test_retry_refuses_no_command(tmp_path):
    assert _signature(tmp_path, "retry-signature-check.sh", ok_from=1).returncode == 2


def test_wired_every_cosign_verify_is_retried():
    lines = [
        line.strip()
        for wf in sorted(WORKFLOWS.glob("*.yml"))
        for line in wf.read_text().splitlines()
        if re.search(r"cosign verify(?![-\w])", line) and not line.strip().startswith("#")
    ]
    assert lines
    for line in lines:
        assert line.startswith("./.github/scripts/retry-signature-check.sh cosign verify"), line
    for name in ("assert-signature-location.sh", "retry-signature-check.sh"):
        assert os.access(SCRIPTS / name, os.X_OK), name


# --- release tag ---

FAKE_GH = """#!/usr/bin/env bash
case "$FAKE_GH" in
  missing) echo "release not found" >&2; exit 1 ;;
  exists) echo '{"tagName":"v1.2.3"}' ;;
  *) echo "HTTP 500: Server Error" >&2; exit 1 ;;
esac
"""


def _git(cwd: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "tag.gpgSign=false"]
    identity += ["-c", "commit.gpgSign=false"]
    subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "origin.git")
    _git(tmp_path, "init", "-q", "work")
    _git(work, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(work, "commit", "-q", "--allow-empty", "-m", "one")
    return work


def _push_tag(work: Path, *annotate: str, name: str = "v1.2.3") -> None:
    _git(work, "tag", *annotate, name)
    _git(work, "push", "-q", "origin", name)
    _git(work, "tag", "-d", name)  # the workflow checkout has no local tags


def _tag_check(tmp_path: Path, work: Path, gh: str):
    env = _env(tmp_path, gh=FAKE_GH)
    output = tmp_path / "output"
    output.write_text("")
    env.update(FAKE_GH=gh, GITHUB_OUTPUT=str(output))
    run = subprocess.run(
        ["bash", str(SCRIPTS / "check-release-tag.sh"), "1.2.3"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return run, output.read_text()


def test_tag_absent_passes(tmp_path):
    work = _repo(tmp_path)
    _push_tag(work, name="v1.2.3-rc1")  # shares the prefix, is not this tag
    run, output = _tag_check(tmp_path, work, "error")
    assert (run.returncode, output) == (0, "exists=false\n"), run.stdout + run.stderr


@pytest.mark.parametrize("annotate", [("-a", "-m", "r"), ()], ids=["annotated", "light"])
def test_tag_on_this_commit_without_release_passes(tmp_path, annotate):
    work = _repo(tmp_path)
    _push_tag(work, *annotate)
    run, output = _tag_check(tmp_path, work, "missing")
    assert (run.returncode, output) == (0, "exists=true\n"), run.stdout + run.stderr


@pytest.mark.parametrize(
    ("gh", "message"),
    [("exists", "already has a release"), ("error", "Could not check")],
)
def test_tag_on_this_commit_fails_otherwise(tmp_path, gh, message):
    work = _repo(tmp_path)
    _push_tag(work, "-a", "-m", "r")
    run, output = _tag_check(tmp_path, work, gh)
    assert (run.returncode, output) == (1, "")
    assert message in run.stdout


def test_tag_on_another_commit_fails(tmp_path):
    work = _repo(tmp_path)
    _push_tag(work, "-a", "-m", "r")
    _git(work, "commit", "-q", "--allow-empty", "-m", "two")
    run, output = _tag_check(tmp_path, work, "missing")
    assert (run.returncode, output) == (1, "")
    assert "another commit" in run.stdout


def test_tag_check_fails_when_origin_is_unreachable(tmp_path):
    work = _repo(tmp_path)
    _git(work, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    run, output = _tag_check(tmp_path, work, "missing")
    assert run.returncode != 0 and output == ""


def test_tag_check_is_wired_into_the_release_workflow():
    text = (WORKFLOWS / "release.yml").read_text()
    assert "./.github/scripts/check-release-tag.sh" in text
    step = text.split("- name: Create + push tag", 1)[1].split("run:", 1)[0]
    assert "steps.tag.outputs.exists != 'true'" in step
    assert os.access(SCRIPTS / "check-release-tag.sh", os.X_OK)


@pytest.mark.parametrize("newer", ["v1.2.20", "v1.10.0", "v2.0.0"])
def test_rerun_of_a_superseded_release_fails(tmp_path, newer):
    work = _repo(tmp_path)
    _push_tag(work, "-a", "-m", "r")
    _push_tag(work, name=newer)
    run, output = _tag_check(tmp_path, work, "missing")
    assert (run.returncode, output) == (1, ""), run.stdout + run.stderr
    assert f"superseded by {newer}" in run.stdout


def test_rerun_ignores_older_and_prerelease_tags(tmp_path):
    work = _repo(tmp_path)
    for name in ("v1.2.3", "v1.2.2", "v0.10.0", "v9.0.0-rc1"):
        _push_tag(work, name=name)
    run, output = _tag_check(tmp_path, work, "missing")
    assert (run.returncode, output) == (0, "exists=true\n"), run.stdout + run.stderr


def _commit_check(tmp_path: Path, work: Path):
    return subprocess.run(
        ["bash", str(SCRIPTS / "check-release-tag.sh"), "--commit-only", "1.2.3"],
        cwd=work,
        env=_env(tmp_path, gh=FAKE_GH),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_commit_only_passes_on_this_commit(tmp_path):
    work = _repo(tmp_path)
    _push_tag(work, "-a", "-m", "r")
    run = _commit_check(tmp_path, work)
    assert run.returncode == 0, run.stdout + run.stderr


def test_commit_only_fails_when_the_tag_moved(tmp_path):
    work = _repo(tmp_path)
    _git(work, "commit", "-q", "--allow-empty", "-m", "two")
    _push_tag(work, "-a", "-m", "r")
    _git(work, "reset", "-q", "--hard", "HEAD~1")
    run = _commit_check(tmp_path, work)
    assert run.returncode == 1
    assert "another commit" in run.stdout


def test_commit_only_fails_when_the_tag_is_gone(tmp_path):
    run = _commit_check(tmp_path, _repo(tmp_path))
    assert run.returncode == 1
    assert "not on origin" in run.stdout


def test_release_page_is_made_only_after_the_commit_is_checked_again():
    text = (WORKFLOWS / "release.yml").read_text()
    step = text.split("- name: Create GitHub release", 1)[1].split("- name:", 1)[0]
    check = step.index('check-release-tag.sh --commit-only "$V"')
    assert check < step.index('gh release create "v$V"')


@pytest.mark.parametrize("newer", ["v1.2.4", "v1.2.20", "v1.10.0"])
def test_a_free_tag_older_than_a_tagged_version_fails(tmp_path, newer):
    work = _repo(tmp_path)
    _push_tag(work, name=newer)
    run, output = _tag_check(tmp_path, work, "error")
    assert (run.returncode, output) == (1, ""), run.stdout + run.stderr
    assert f"superseded by {newer}" in run.stdout


def test_a_free_tag_newer_than_every_tag_passes(tmp_path):
    work = _repo(tmp_path)
    for name in ("v1.2.2", "v0.10.0", "v9.0.0-rc1"):
        _push_tag(work, name=name)
    run, output = _tag_check(tmp_path, work, "error")
    assert (run.returncode, output) == (0, "exists=false\n"), run.stdout + run.stderr


def _release_steps() -> list[str]:
    return (WORKFLOWS / "release.yml").read_text().split("\n      - name: ")[1:]


def test_latest_moves_only_after_the_release_exists():
    steps = _release_steps()
    release = next(i for i, s in enumerate(steps) if s.startswith("Create GitHub release"))
    move = [i for i, s in enumerate(steps) if "imagetools create" in s]
    assert len(move) == 1
    assert move[0] > release
    assert not [s.splitlines()[0] for s in steps[: release + 1] if "pfactory:latest" in s]


def _move_step(tmp_path: Path, answers: str):
    """Run the move step's script against a fake docker that answers ``answers``."""
    step = next(s for s in _release_steps() if "imagetools create" in s)
    assert "if: steps.detect.outputs.should_release == 'true'" in step
    script = textwrap.dedent(step.split("run: |\n", 1)[1])
    for name, value in {
        "${{ github.repository_owner }}": "o",
        "${{ steps.build.outputs.digest }}": "sha256:main",
        "${{ steps.build_rmux.outputs.digest }}": "sha256:rmux",
    }.items():
        script = script.replace(name, value)
    fake = (
        "#!/usr/bin/env bash\n"
        'echo "$*" >> "$FAKE_LOG"\n'
        'if [ "$3" = inspect ]; then\n'
        '  case "$FAKE_ANSWERS" in\n'
        '    same) case "${@: -1}" in *-rmux) echo sha256:rmux ;; *) echo sha256:main ;; esac ;;\n'
        "    other) echo sha256:else ;;\n"
        "  esac\n"
        "fi\n"
    )
    env = _env(tmp_path, docker=fake)
    env.update(FAKE_ANSWERS=answers, FAKE_LOG=str(tmp_path / "log"))
    run = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return run, (tmp_path / "log").read_text()


def test_the_move_points_latest_at_the_built_digests(tmp_path):
    run, log = _move_step(tmp_path, "same")
    assert run.returncode == 0, run.stdout + run.stderr
    repo = "ghcr.io/o/pfactory"
    assert f"buildx imagetools create -t {repo}:latest {repo}@sha256:main" in log
    assert f"buildx imagetools create -t {repo}:latest-rmux {repo}@sha256:rmux" in log


@pytest.mark.parametrize("answers", ["other", "empty"])
def test_the_move_fails_when_the_tag_reads_back_differently(tmp_path, answers):
    run, _log = _move_step(tmp_path, answers)
    assert run.returncode == 1, run.stdout + run.stderr
    assert "imagetools create" in run.stdout  # the command to finish by hand
