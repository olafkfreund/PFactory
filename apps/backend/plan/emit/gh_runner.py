"""Concrete ``gh`` runner for live plan emit (#52).

Implements the :class:`~plan.emit.github_emitter.GhRunner` contract by shelling
out to the GitHub CLI — the same dry-run-first, injected-``runner_fn`` pattern as
:mod:`tools.pr_comment`. Used by :meth:`plan.service.PlanService.emit` when a
human has approved a live emit; side-effects stay opt-in (dry-run by default) per
the no-automatic-pushes policy.

Command shapes:
  gh issue create -R <owner/repo> --title <t> --body-file - [--label <l> ...]
  gh api repos/<owner/repo>/issues/<child> --jq .id            (resolve db id)
  gh api --method POST repos/<owner/repo>/issues/<parent>/sub_issues -F sub_issue_id=<id>

Issue bodies are piped via stdin (``--body-file -``) to avoid shell-quoting
issues. ``gh issue create`` prints the new issue's URL on stdout; the trailing
path segment is the issue number.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Protocol

# Hard limit on one ``gh`` process; a live emit also caps it at half its lease (#1234).
GH_CALL_TIMEOUT_SECONDS = 60


class GhRunnerError(RuntimeError):
    """Raised when a ``gh`` invocation fails."""


class _SubprocessResultLike(Protocol):
    @property
    def returncode(self) -> int: ...
    @property
    def stdout(self) -> str: ...
    @property
    def stderr(self) -> str: ...


def _default_runner_fn(
    argv: list[str],
    *,
    cwd: Path,
    stdin: str | None = None,
    timeout: float = GH_CALL_TIMEOUT_SECONDS,
) -> _SubprocessResultLike:
    """Default runner that ACTUALLY shells out."""
    import subprocess

    try:
        return subprocess.run(
            argv,
            cwd=str(cwd),
            input=stdin if stdin is not None else None,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        # No argv in the text: a title must not make this look retryable (#1234).
        raise GhRunnerError("gh timed out") from None


def _parse_issue_number(stdout: str) -> int:
    """Extract the issue number from ``gh issue create`` stdout (an issue URL)."""
    url = (stdout or "").strip().splitlines()[-1].strip() if stdout.strip() else ""
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    if not tail.isdigit():
        raise GhRunnerError(f"could not parse issue number from gh output: {url!r}")
    return int(tail)


class GhCliRunner:
    """A :class:`GhRunner` that creates issues via the ``gh`` CLI.

    Args:
        repo_slug: ``owner/repo`` the issues are created in (passed via ``-R``).
        repo_dir: cwd for the ``gh`` invocations (default: current directory).
        runner_fn: injected subprocess seam (defaults to a real ``subprocess.run``);
            tests pass a fake that records argv and returns canned results.
    """

    def __init__(
        self,
        repo_slug: str,
        *,
        repo_dir: Path | None = None,
        runner_fn: Callable[..., _SubprocessResultLike] | None = None,
        before_call: Callable[[], None] | None = None,
        timeout: float = GH_CALL_TIMEOUT_SECONDS,
    ) -> None:
        if not repo_slug:
            raise GhRunnerError("repo_slug ('owner/repo') is required for live emit")
        self._repo = repo_slug
        self._cwd = repo_dir or Path.cwd()
        self._run = runner_fn or partial(_default_runner_fn, timeout=timeout)
        self._before_call = before_call

    def _call(self, argv: list[str], *, stdin: str | None = None) -> _SubprocessResultLike:
        """Run one ``gh`` command, after ``before_call`` (which may refuse it)."""
        if self._before_call:
            self._before_call()
        return self._run(argv, cwd=self._cwd, stdin=stdin)

    def _ensure_labels(self, labels: list[str]) -> None:
        """Best-effort: create any labels that don't exist yet so a later
        ``gh issue create --label X`` does not hard-fail with
        ``could not add label: 'X' not found``.

        PFactory's label taxonomy is open-ended and partly dynamic — fixed
        families (``type:``/``plan-type:``/``priority:``/``sev:``) plus
        per-component ``area:``/``service:`` labels derived from the plan's
        children — so a target repo will rarely have them all pre-seeded.
        ``gh label create --force`` is idempotent (creates if absent, updates
        the colour if present). Never raises: a failed label bootstrap leaves
        ``gh issue create`` to report it exactly as before — this only removes
        the common "missing label aborts the whole emit" failure mode.
        """
        for label in labels:
            try:
                self._call(
                    [
                        "gh",
                        "label",
                        "create",
                        label,
                        "-R",
                        self._repo,
                        "--color",
                        "ededed",
                        "--force",
                    ],
                )
            except Exception:  # noqa: BLE001 — label bootstrap is best-effort
                pass

    def create_issue(self, title: str, body: str, labels: list[str]) -> int:
        # Self-bootstrap the label set so emit doesn't 500 on a repo that is
        # missing one of the taxonomy labels (see _ensure_labels).
        if labels:
            self._ensure_labels(labels)
        argv = ["gh", "issue", "create", "-R", self._repo, "--title", title, "--body-file", "-"]
        for label in labels:
            argv += ["--label", label]
        res = self._call(argv, stdin=body)
        if res.returncode != 0:
            raise GhRunnerError(f"gh issue create failed: {(res.stderr or '').strip()[:300]}")
        return _parse_issue_number(res.stdout)

    def link_sub_issue(self, parent: int, child: int) -> None:
        """Link ``child`` under ``parent`` via the GitHub sub-issues API.

        Best-effort: the sub-issues endpoint needs the child's *database id*, so
        this resolves it first. Any failure raises ``GhRunnerError`` — the emitter
        records it as a (non-fatal) warning and the emit still succeeds.
        """
        res = self._call(
            ["gh", "api", f"repos/{self._repo}/issues/{child}", "--jq", ".id"],
        )
        if res.returncode != 0:
            raise GhRunnerError(
                f"resolve issue #{child} id failed: {(res.stderr or '').strip()[:200]}"
            )
        child_id = (res.stdout or "").strip()
        res2 = self._call(
            [
                "gh",
                "api",
                "--method",
                "POST",
                f"repos/{self._repo}/issues/{parent}/sub_issues",
                "-F",
                f"sub_issue_id={child_id}",
            ],
        )
        if res2.returncode != 0:
            raise GhRunnerError(
                f"link sub-issue #{child}→#{parent} failed: {(res2.stderr or '').strip()[:200]}"
            )
