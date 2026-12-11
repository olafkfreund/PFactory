"""
PR data service.

Wraps gh CLI commands for PR listing, merging, assigning, and commenting.
Provides a clean service layer between the FastAPI routes and the GitHub CLI,
following the same singleton pattern as changelog_service.py.

All operations accept a project_path parameter so that `gh` runs with
the correct working directory (and therefore the correct GitHub remote).
"""

import json
import logging
from pathlib import Path
from typing import Any

from server.error_ref import error_message

logger = logging.getLogger(__name__)


# ============================================================================
# gh CLI helper (shared with routes/github.py)
# ============================================================================


def _run_gh(args: list[str], cwd: str | None = None, timeout: int = 30) -> dict:
    """Run a gh CLI command and return the result.

    Kept as a module-level function so it can be used by both the service
    class and any other callers that need raw gh access.
    """
    import subprocess

    try:
        result = subprocess.run(
            ["gh"] + args,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=timeout,
        )
        if result.returncode != 0:
            return {"success": False, "error": result.stderr.strip()}
        return {"success": True, "output": result.stdout.strip()}
    except FileNotFoundError:
        return {"success": False, "error": "GitHub CLI (gh) not installed"}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Command timed out"}
    except Exception as e:
        # routes/github.py returns this "error" to the browser, so `str(e)` would
        # publish an OSError naming the workspace path, or a connection error
        # naming an internal host and port (CWE-209).
        return {
            "success": False,
            "error": error_message(
                logger, f"gh {args[:2]} failed in {cwd}", e, "the gh command failed"
            ),
        }


# ============================================================================
# PR field mapping
# ============================================================================

# Fields fetched from gh CLI for PR listing
_PR_JSON_FIELDS = (
    "number,title,body,state,author,headRefName,baseRefName,"
    "additions,deletions,changedFiles,files,assignees,createdAt,updatedAt,url"
)


def _map_gh_pr(pr: dict) -> dict:
    """Map gh CLI PR JSON to the frontend PRData shape."""
    author = pr.get("author", {}) or {}
    assignees = pr.get("assignees", []) or []
    files = pr.get("files", []) or []

    return {
        "number": pr.get("number", 0),
        "title": pr.get("title", ""),
        "body": pr.get("body", ""),
        "state": (pr.get("state", "OPEN") or "OPEN").lower(),
        "author": {
            "login": author.get("login", "") if isinstance(author, dict) else str(author),
        },
        "headRefName": pr.get("headRefName", ""),
        "baseRefName": pr.get("baseRefName", ""),
        "additions": pr.get("additions", 0),
        "deletions": pr.get("deletions", 0),
        "changedFiles": pr.get("changedFiles", 0),
        "assignees": [
            {
                "login": a.get("login", "") if isinstance(a, dict) else str(a),
            }
            for a in assignees
        ],
        "files": [
            {
                "path": f.get("path", ""),
                "additions": f.get("additions", 0),
                "deletions": f.get("deletions", 0),
                "status": f.get("status", ""),
            }
            for f in files
        ],
        "createdAt": pr.get("createdAt", ""),
        "updatedAt": pr.get("updatedAt", ""),
        "htmlUrl": pr.get("url", ""),
    }


# ============================================================================
# Service class
# ============================================================================


class PRDataService:
    """Service class wrapping gh CLI commands for PR operations.

    Provides a clean API surface for:
    - Listing PRs
    - Posting review findings to GitHub
    - Posting general PR comments
    - Merging PRs
    - Assigning users to PRs
    - Checking for new commits since last review
    - Reading / writing stored review results

    All methods are synchronous (they call subprocess.run) except where
    noted.  The FastAPI route handlers can call them directly since the
    gh CLI calls are fast (< 30 s timeout).
    """

    # ------------------------------------------------------------------
    # PR listing
    # ------------------------------------------------------------------

    def list_prs(
        self,
        project_path: Path,
        state: str | None = None,
    ) -> dict[str, Any]:
        """List pull requests for the project's GitHub repo.

        Args:
            project_path: Filesystem path to the project root.
            state: Filter by state (open, closed, merged, all).

        Returns:
            ``{"success": True, "data": [PRData, ...]}`` on success, or
            ``{"success": False, "error": "..."}`` on failure.
        """
        args = [
            "pr",
            "list",
            "--json",
            _PR_JSON_FIELDS,
            "--limit",
            "100",
        ]
        if state and state in ("open", "closed", "merged", "all"):
            args.extend(["--state", state])

        result = _run_gh(args, cwd=str(project_path))
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Failed to fetch pull requests")}

        try:
            prs_raw = json.loads(result["output"])
        except json.JSONDecodeError:
            return {"success": True, "data": []}

        prs = [_map_gh_pr(pr) for pr in prs_raw]
        return {"success": True, "data": prs}

    # ------------------------------------------------------------------
    # Post general comment
    # ------------------------------------------------------------------

    def post_comment(
        self,
        project_path: Path,
        pr_number: int,
        body: str,
    ) -> dict[str, Any]:
        """Post a general comment on a PR via ``gh pr comment``.

        Args:
            project_path: Filesystem path to the project root.
            pr_number: The PR number.
            body: Comment body text.

        Returns:
            ``{"success": True, "data": {"posted": True}}`` on success,
            or ``{"success": False, "error": "..."}`` on failure.
        """
        if not body or not body.strip():
            return {"success": False, "error": "Comment body cannot be empty"}

        result = _run_gh(
            ["pr", "comment", str(pr_number), "--body", body],
            cwd=str(project_path),
        )
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Failed to post comment")}

        return {"success": True, "data": {"posted": True}}

    # ------------------------------------------------------------------
    # Approve PR
    # ------------------------------------------------------------------

    def approve_pr(
        self,
        project_path: Path,
        pr_number: int,
        body: str = "",
    ) -> dict[str, Any]:
        """Approve a PR via ``gh pr review --approve``.

        This marks the PR as "Approved" in GitHub's review system (green
        checkmark), unlike ``post_comment()`` which only adds a plain text
        comment.

        Args:
            project_path: Filesystem path to the project root.
            pr_number: The PR number.
            body: Optional review body text.

        Returns:
            ``{"success": True, "data": {"approved": True}}`` on success,
            or ``{"success": False, "error": "..."}`` on failure.
        """
        args = ["pr", "review", str(pr_number), "--approve"]
        if body and body.strip():
            args.extend(["--body", body])

        result = _run_gh(args, cwd=str(project_path))
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Failed to approve PR")}

        return {"success": True, "data": {"approved": True}}

    # ------------------------------------------------------------------
    # Merge PR
    # ------------------------------------------------------------------

    def merge_pr(
        self,
        project_path: Path,
        pr_number: int,
        method: str = "squash",
    ) -> dict[str, Any]:
        """Merge a PR with configurable merge method.

        Args:
            project_path: Filesystem path to the project root.
            pr_number: The PR number.
            method: One of ``merge``, ``squash``, ``rebase``.

        Returns:
            ``{"success": True, "data": {"merged": True, ...}}`` on
            success, or ``{"success": False, "error": "..."}`` on failure.
        """
        if method not in ("merge", "squash", "rebase"):
            return {
                "success": False,
                "error": f"Invalid merge method: {method}. Must be one of: merge, squash, rebase",
            }

        result = _run_gh(
            ["pr", "merge", str(pr_number), f"--{method}"],
            cwd=str(project_path),
        )
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Failed to merge PR")}

        return {"success": True, "data": {"merged": True, "method": method}}

    # ------------------------------------------------------------------
    # Assign user to PR
    # ------------------------------------------------------------------

    def assign_pr(
        self,
        project_path: Path,
        pr_number: int,
        username: str,
    ) -> dict[str, Any]:
        """Assign a user to a PR via ``gh pr edit --add-assignee``.

        Args:
            project_path: Filesystem path to the project root.
            pr_number: The PR number.
            username: GitHub username to assign.

        Returns:
            ``{"success": True, "data": {"assigned": True, ...}}`` on
            success, or ``{"success": False, "error": "..."}`` on failure.
        """
        if not username or not username.strip():
            return {"success": False, "error": "Username cannot be empty"}

        result = _run_gh(
            ["pr", "edit", str(pr_number), "--add-assignee", username],
            cwd=str(project_path),
        )
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Failed to assign user")}

        return {"success": True, "data": {"assigned": True, "username": username}}


# ============================================================================
# Singleton
# ============================================================================

_pr_data_service: PRDataService | None = None


def get_pr_data_service() -> PRDataService:
    """Get the singleton PRDataService instance."""
    global _pr_data_service
    if _pr_data_service is None:
        _pr_data_service = PRDataService()
    return _pr_data_service
