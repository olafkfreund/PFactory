"""Safe, read-only checkout of the target repo for reconnaissance (RFC-0010).

The bright line (RFC-0010 §2): the planner reads target-repo code **statically**
and **never executes** it. This module clones the repo into a throwaway temp dir
with every code-execution vector disabled, hands the path to the caller for
static parsing, and tears the clone down afterwards.

Disabled execution vectors:

* **git hooks** — ``core.hooksPath=/dev/null`` (a malicious repo can ship a
  ``post-checkout`` hook; we never let it run).
* **system/global git config** — ``GIT_CONFIG_NOSYSTEM=1`` + an empty
  ``HOME`` so a repo can't lean on host config / aliases.
* **submodules** — never fetched/updated (their URLs and hooks are untrusted);
  their presence is recorded as a fact by the reconnoiter, not acted on.
* **no build/install** — this module only clones; nothing in reconnaissance
  runs ``npm install`` / ``terraform init`` / build scripts.

Everything is best-effort: a failure (private repo, bad ref, network, oversize)
yields ``CloneResult(ok=False, error=...)`` so planning degrades to greenfield
rather than raising.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from plan.repo_ref import PROVIDER_GIT_HOST, parse_repo_ref

logger = logging.getLogger(__name__)

# Guardrails: reconnaissance must stay cheap and bounded.
_CLONE_TIMEOUT_S = 90
_MAX_REPO_MB = 500
_MAX_FILES = 50_000

# Conventional placeholder username for a GitHub PAT. This module's token comes
# from the process environment, not from the ``git_credentials`` table, so no
# username is carried alongside it.
_RECON_USERNAME = "x-access-token"
_CRED_PREFIX = f"https://{_RECON_USERNAME}@"


@dataclass
class CloneResult:
    """Outcome of a reconnaissance clone."""

    ok: bool
    path: Path | None = None
    commit: str | None = None  # resolved HEAD SHA
    error: str | None = None


def _git_url(repo: str) -> str:
    """Build an https clone URL, injecting a scoped read-only token if present.

    ``repo`` is the contract's ``provenance.repo``, which since RFC-0020 3.5 may
    be PROVIDER-QUALIFIED (``gitlab:group/project``) — or a full clone URL, which
    is passed through untouched.

    **The host comes from the qualification** (Factory#366). It used to come only
    from ``PFACTORY_RECON_GIT_HOST``, defaulting to ``github.com``, so a GitLab
    tenant's plan was reconnoitred against a github.com repo that did not exist
    and silently degraded to greenfield. An unqualified reference still means
    GitHub, so nothing about an existing deployment changes.

    ``PFACTORY_RECON_GIT_HOST`` remains the override, for a self-hosted instance
    of whichever provider — it is simply no longer the only answer. Explicitly
    setting it still wins, because a self-hosted GitLab has a host this table
    cannot know.

    A token from ``PFACTORY_RECON_TOKEN`` / ``GH_TOKEN`` / ``GITHUB_TOKEN``
    enables private-repo reconnaissance; without one, public repos still work and
    private repos degrade to greenfield. The QUALIFICATION IS NOT A CREDENTIAL:
    it says where the code lives, and the token is still the environment's.

    The token is deliberately NOT embedded in the URL (PFactory#615, the same
    shape as #602/#576 and TFactory's fork). This URL becomes an argv element
    of the ``git clone`` child, and argv is world-readable via
    ``/proc/<pid>/cmdline`` to every uid on the host for the lifetime of the
    clone -- an exposure no amount of care on the error path can reach. The URL
    carries the USERNAME only, which is what makes git ask for a password; the
    password is supplied out-of-band by :func:`_hardened_env` via
    ``GIT_ASKPASS``.
    """
    if "://" in repo:
        return repo
    provider, project = parse_repo_ref(repo) or ("github", repo)
    host = os.environ.get("PFACTORY_RECON_GIT_HOST", "").strip() or PROVIDER_GIT_HOST.get(
        provider, "github.com"
    )
    if _recon_token():
        return f"https://{_RECON_USERNAME}@{host}/{project}.git"
    return f"https://{host}/{project}.git"


def _recon_token() -> str:
    """The environment's read-only reconnaissance token, if any."""
    return (
        os.environ.get("PFACTORY_RECON_TOKEN")
        or os.environ.get("GH_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
        or ""
    ).strip()


# Tiny POSIX askpass helper. git invokes it as ``<script> "<prompt>"`` and reads
# the answer from stdout. Both values come from the environment -- never argv --
# so the token never appears in any process command line.
# ``/proc/<pid>/environ`` is owner-only; ``/proc/<pid>/cmdline`` is
# world-readable, and that asymmetry is the whole point of the move.
_GIT_ASKPASS_SCRIPT = """#!/bin/sh
case "$1" in
  Username*) printf '%s' "$GIT_USER" ;;
  *)         printf '%s' "$GIT_PASS" ;;
esac
"""


def _hardened_env(home: str, token: str = "") -> dict[str, str]:
    """A git env with host config and credential prompts neutralised.

    When ``token`` is set, an askpass helper is written into ``home`` (the
    caller's throwaway temp dir, removed with everything else on exit) and the
    token is passed in ``GIT_PASS`` for it to read. That keeps the credential
    out of the child's argv (PFactory#615).
    """
    env = dict(os.environ)
    env.pop("SSH_ASKPASS", None)
    # Empty, not dropped: git then skips core.askPass from any config file too (#1259).
    env["GIT_ASKPASS"] = ""
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"  # never block on a credential prompt
    env["GIT_ALLOW_PROTOCOL"] = "https"  # no file://, ext::, ssh shell-outs
    env["HOME"] = home  # isolate from ~/.gitconfig aliases/hooks
    if token:
        script = Path(home) / "git-askpass.sh"
        script.write_text(_GIT_ASKPASS_SCRIPT, encoding="utf-8")
        script.chmod(stat.S_IRWXU)  # 0700 -- owner-only rwx
        env["GIT_ASKPASS"] = str(script)
        env["GIT_USER"] = _RECON_USERNAME
        env["GIT_PASS"] = token
    return env


def _run_git(args: list[str], *, cwd: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    """Run git with no shell, hooks disabled, bounded time. Raises on failure."""
    return subprocess.run(  # noqa: S603 - fixed argv, no shell, hardened env
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=_CLONE_TIMEOUT_S,
        check=True,
    )


def _within_limits(root: Path) -> str | None:
    """Return an error string if the checkout is too big to reconnoiter cheaply."""
    total_bytes = 0
    files = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if ".git" in dirnames:
            dirnames.remove(".git")  # don't count pack files
        for name in filenames:
            files += 1
            if files > _MAX_FILES:
                return f"repo exceeds {_MAX_FILES} files"
            fp = Path(dirpath) / name
            with contextlib.suppress(OSError):
                if not fp.is_symlink():
                    total_bytes += fp.stat().st_size
    if total_bytes > _MAX_REPO_MB * 1024 * 1024:
        return f"repo exceeds {_MAX_REPO_MB} MB"
    return None


def _sparse_patterns(paths: Sequence[str]) -> list[str]:
    """Sparse-checkout patterns for ``paths``, keeping a symlinked ancestor visible."""
    patterns: list[str] = []
    for path in paths:
        parts = path.split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            if f"/{parent}" not in patterns:
                # The entry itself (so a symlink is seen and refused), none of its files.
                patterns += [f"/{parent}", f"!/{parent}/*"]
        patterns.append(f"/{path}")
    return patterns


@contextlib.contextmanager
def clone_for_recon(
    repo: str, base_ref: str | None = None, *, only: Sequence[str] = ()
) -> Iterator[CloneResult]:
    """Context manager yielding a read-only checkout of ``repo`` at ``base_ref``.

    Shallow, single-branch, blobless-history clone (only the working tree we
    parse). The temp dir is always removed on exit. Never raises — failures are
    reported on the yielded :class:`CloneResult`.

    ``only`` checks out just those files (those that exist), so a large
    repository can be asked what a few files hold (#1250). The limits apply to
    what is checked out.

    Usage::

        with clone_for_recon("owner/name", "main") as c:
            if c.ok:
                ...  # statically parse files under c.path
    """
    tmp = tempfile.mkdtemp(prefix="pfactory-recon-")
    work = Path(tmp) / "repo"
    url = _git_url(repo)
    # The askpass credential is offered only to a URL this module BUILT (the
    # ones carrying the ``x-access-token`` username). A caller-supplied full
    # clone URL still gets no token -- same as before, and it matters more now
    # that the credential travels in the env rather than in the URL: an
    # unconditional GIT_PASS would hand the environment's token to whatever
    # host that URL names.
    env = _hardened_env(home=tmp, token=_recon_token() if url.startswith(_CRED_PREFIX) else "")
    try:
        args = ["clone", "--depth", "1", "--single-branch", "--filter=blob:none"]
        if only:
            args.append("--no-checkout")
        if base_ref:
            args += ["--branch", base_ref]
        args += [url, str(work)]
        try:
            _run_git(args, cwd=tmp, env=env)
            if only:
                patterns = _sparse_patterns(only)
                _run_git(["sparse-checkout", "set", "--no-cone", *patterns], cwd=str(work), env=env)
                _run_git(["checkout"], cwd=str(work), env=env)
                # A file the branch has but the checkout lacks must not read as absent.
                listed = _run_git(
                    ["ls-tree", "--name-only", "HEAD", "--", *only], cwd=str(work), env=env
                ).stdout.splitlines()
                if not all(os.path.lexists(work / name) for name in listed):
                    yield CloneResult(ok=False, error="clone is missing a requested file")
                    return
        except subprocess.TimeoutExpired:
            yield CloneResult(ok=False, error="clone timed out")
            return
        except subprocess.CalledProcessError as exc:
            # The URL carries no token since PFactory#615, but stderr is still
            # remote-controlled text (git prints a server's own ``remote:``
            # lines verbatim) -- it belongs in the operator log, not on the
            # CloneResult a caller may render.
            yield CloneResult(ok=False, error="clone failed (repo unreachable or ref not found)")
            logger.info("recon clone failed for %s@%s: rc=%s", repo, base_ref, exc.returncode)
            return

        limit_err = _within_limits(work)
        if limit_err:
            yield CloneResult(ok=False, error=limit_err)
            return

        commit: str | None = None
        with contextlib.suppress(subprocess.SubprocessError):
            commit = _run_git(["rev-parse", "HEAD"], cwd=str(work), env=env).stdout.strip() or None

        yield CloneResult(ok=True, path=work, commit=commit)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
