"""Any image that upgrades packages must be able to re-run that upgrade.

CFactory#440 hit this twice, one level apart:

1. The backend image ran `apt-get upgrade`, but every workflow built it with
   `cache-from`, so the layer was served from cache and never re-ran. The
   upgrade was real; its result was frozen at whatever the distro shipped the
   day the layer was first built. Trivy failed on CVE-2026-14456 (openssl).
2. Fixing that left the FRONTEND image still failing -- it had no upgrade
   layer at all. A guard that only looked at the root Dockerfile could not see
   it.

So the rule is per-build, not per-repo: follow each cached build step to the
Dockerfile it names, and if that Dockerfile upgrades packages, require the
cache-bust arg on both sides. Images with no upgrade layer are out of scope
here (a separate policy question) rather than silently passing as "fine".

On the chainguard root image the refreshing layer is `apk add`, not
`apk upgrade` (a no-op there, #733), so `apk add` counts as upgrading.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_WORKFLOWS = _ROOT / ".github/workflows"
_STEP = re.compile(r"^(\s*)- (?:name|id|uses):.*$", re.M)
_FILE = re.compile(r"^\s*file:\s*(\S+)\s*$", re.M)
# `apk add` counts too (#733): on the chainguard base `apk upgrade` is a no-op
# (every package is pinned in /etc/apk/world), so the layer that actually
# refreshes packages is `apk add`, and it freezes under cache-from the same way.
_UPGRADE = re.compile(r"(apt-get|apk)\s+upgrade|apk\s+add")


def _cached_builds():
    """Yield (workflow, dockerfile_path, step_body) for cached image builds."""
    for wf in sorted(_WORKFLOWS.glob("*.yml")):
        text = wf.read_text()
        steps = list(_STEP.finditer(text))
        for i, m in enumerate(steps):
            end = steps[i + 1].start() if i + 1 < len(steps) else len(text)
            body = text[m.start() : end]
            fm = _FILE.search(body)
            if not fm or "cache-from" not in body:
                continue
            yield wf.name, _ROOT / fm.group(1), body


def test_every_cached_upgrade_layer_can_be_rebuilt():
    offenders = []
    for wf, dockerfile, body in _cached_builds():
        if not dockerfile.is_file():
            continue
        if not _UPGRADE.search(dockerfile.read_text()):
            continue  # no upgrade layer to freeze
        if "SECURITY_REFRESH" not in body:
            offenders.append(f"{wf} -> {dockerfile.relative_to(_ROOT)} (build arg missing)")

    assert not offenders, (
        "cached build of an image that upgrades packages, with no cache-bust: "
        f"the upgrade will never re-run: {offenders}"
    )


def test_the_arg_is_consumed_where_it_is_declared():
    """Declared but never referenced busts nothing."""
    inert = []
    for _wf, dockerfile, _body in _cached_builds():
        if not dockerfile.is_file():
            continue
        body = dockerfile.read_text()
        if "ARG SECURITY_REFRESH" in body and "${SECURITY_REFRESH}" not in body:
            inert.append(str(dockerfile.relative_to(_ROOT)))

    assert not inert, f"SECURITY_REFRESH declared but never referenced: {inert}"


def test_the_scan_is_not_vacuous():
    """A checker that inspects nothing looks identical to one that finds nothing."""
    assert list(_cached_builds()), "no cached image builds found at all"


# --- runner images -------------------------------------------------------
# These are built from a MATRIX (`file: docker/...-${{ matrix.runner }}/...`),
# so the workflow-based checks above cannot resolve them to a real path. They
# get a direct file-level check instead, rather than being quietly uncovered.

_RUNNERS = sorted((_ROOT / "docker").glob("*/Dockerfile"))


def test_apt_based_runner_images_upgrade_their_packages():
    """These images shipped no upgrade layer at all, so they carried whatever
    the pinned base tag was built with, indefinitely."""
    missing = []
    for f in _RUNNERS:
        body = f.read_text()
        if "apt-get" not in body:
            continue  # not a Debian/Ubuntu base (e.g. nixos/nix)
        if not _UPGRADE.search(body):
            missing.append(f.parent.name)

    assert not missing, f"runner image with no security-upgrade layer: {missing}"


def test_runner_upgrade_layers_can_be_rebuilt():
    """An upgrade layer with no cache-bust runs once and then freezes."""
    frozen = []
    for f in _RUNNERS:
        body = f.read_text()
        if not _UPGRADE.search(body):
            continue
        if "ARG SECURITY_REFRESH" not in body or "${SECURITY_REFRESH}" not in body:
            frozen.append(f.parent.name)

    assert not frozen, f"runner upgrade layer with no cache-bust: {frozen}"


# --- application image (Factory#3880) ------------------------------------
# Release builds must not pull from Chainguard. Wolfi packages are installed
# in docker/base.Dockerfile; the root Dockerfile starts from the GHCR base.
_PACKAGE_INDEX = re.compile(
    r"\bapk\s+(?:add|upgrade|del)\b|^\s*FROM\s+(?:--\S+\s+)*cgr\.dev/",
    re.M | re.I,
)


def _instructions(dockerfile: str) -> str:
    """The Dockerfile without comment lines, continuations joined."""
    lines = [ln for ln in dockerfile.splitlines() if not ln.lstrip().startswith("#")]
    return re.sub(r"\\[ \t]*\n", " ", "\n".join(lines))


def test_the_application_dockerfile_does_not_touch_the_package_index():
    # Not vacuous: the pattern matches each form, and the scan read a real file.
    for bad in (
        "RUN apk add --no-cache curl\n",
        "RUN apk \\\n    # why\n    add curl\n",
        "RUN apk upgrade\n",
        "RUN apk del pip\n",
        "FROM cgr.dev/chainguard/python:latest-dev AS runtime\n",
        "FROM --platform=$BUILDPLATFORM cgr.dev/chainguard/python AS runtime\n",
    ):
        assert _PACKAGE_INDEX.search(_instructions(bad)), bad
    assert not _PACKAGE_INDEX.search(_instructions("# RUN apk add curl\n"))
    text = _instructions((_ROOT / "Dockerfile").read_text())
    assert re.search(r"^FROM \S+ AS runtime$", text, re.M)

    hits = [m.group(0).strip() for m in _PACKAGE_INDEX.finditer(text)]
    assert not hits, (
        f"root Dockerfile touches the Chainguard package index: {hits}. "
        "Install packages in docker/base.Dockerfile (Factory#3880)."
    )


def test_the_base_image_unpins_world_before_upgrading():
    """The chainguard base pins every package in /etc/apk/world, so `apk upgrade`
    alone moves nothing (#733) and glibc kept CVE-2026-136270 (#1216)."""
    text = _instructions((_ROOT / "docker/base.Dockerfile").read_text())
    assert re.search(r"sed -i\b[^&]*/etc/apk/world\s+&&\s+apk upgrade\b", text), (
        "docker/base.Dockerfile must strip /etc/apk/world constraints and then apk upgrade"
    )


def test_the_application_installs_the_wheel_the_base_builds() -> None:
    # real_ladybug has no cp315 wheel: the base builds it, the application
    # must take it from there and never compile it (Factory#4000).
    base = _instructions((_ROOT / "docker/base.Dockerfile").read_text())
    assert re.search(r"^COPY --from=ladybug-wheel /wheels /opt/wheels$", base, re.M)
    app = _instructions((_ROOT / "Dockerfile").read_text())
    install = [ln for ln in app.splitlines() if "pip install" in ln]
    assert len(install) == 1, install
    steps = [" ".join(step.partition("pip install ")[2].split()) for step in install[0].split("&&")]
    # Everything else from the lock, by hash and ready-made (Factory#4091).
    lock = "/home/projects/MagesticAI/requirements.lock"
    assert steps[:2] == [
        f"--no-cache-dir --only-binary=:all: --require-hashes -r {lock}",
        "--no-cache-dir --no-index --no-deps /opt/wheels/real_ladybug-*.whl",
    ]
    # The source archive the base compiles is pinned by hash, not a version floor.
    build = [ln for ln in base.splitlines() if "pip wheel" in ln]
    assert len(build) == 1, build
    assert re.search(r"real_ladybug==\S+ --hash=sha256:[0-9a-f]{64}\b", build[0])
    assert "--require-hashes" in build[0]


def test_base_bumps_merge_themselves_only_while_the_required_job_builds_them() -> None:
    # Dependabot bumps of docker/base.Dockerfile merge without a person
    # (Factory#4000). That is safe only while a required job builds the
    # base and the application on it.
    automerge = (_WORKFLOWS / "dependabot-digest-automerge.yml").read_text()
    patterns = re.findall(r"grep -qvE '([^']+)'", automerge)
    assert len(patterns) == 1, patterns
    only_dockerfiles = re.compile(patterns[0])
    assert only_dockerfiles.search("Dockerfile")
    assert only_dockerfiles.search("docker/base.Dockerfile")
    assert not only_dockerfiles.search("apps/backend/x.py")
    # Only the base is built by the required job; other *.Dockerfile wait for a person.
    assert not only_dockerfiles.search("docker/runners/python.Dockerfile")
    assert not only_dockerfiles.search("docker/runners/base.Dockerfile")

    ci = (_WORKFLOWS / "ci.yml").read_text()
    job = ci[ci.index("\n  docker-acceptance:\n") + 1 :]
    following = re.search(r"^  [A-Za-z0-9_-]+:\s*$", job[1:], re.M)
    job = job[: following.start() + 1] if following else job
    assert "name: docker (P0 acceptance)" in job  # the required check's name
    assert "fetch-depth: 2" in job
    # The whole gate: skipped off pull requests or for an unchanged base only.
    assert (
        "set -euo pipefail\n"
        '          if [ "$GITHUB_EVENT_NAME" != pull_request ] || '
        "git diff --quiet HEAD^1 HEAD -- docker/base.Dockerfile; then\n"
    ) in job
    assert "-f docker/base.Dockerfile --target runtime" in job
    # The application is built on that base and imports the wheel there.
    assert '|FROM pfactory-base:pr AS runtime|\' "$work/Dockerfile"' in job
    assert '-t pfactory:base-pr "$work"' in job
    assert re.search(
        r"docker run --rm pfactory:base-pr \S+ \\\n\s+-c 'import sys, real_ladybug;", job
    )
