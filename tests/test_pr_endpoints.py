"""
Tests for PR endpoints in the web-server.

Validates all PR-related routes in github.py project_router:
- GET  /api/projects/{projectId}/github/prs          - List PRs
- POST /api/projects/{projectId}/github/prs/{n}/comment  - Post comment
- POST /api/projects/{projectId}/github/prs/{n}/merge    - Merge PR
- POST /api/projects/{projectId}/github/prs/{n}/assign   - Assign user

All tests mock the gh CLI subprocess calls and use a TestClient
with auth bypassed to isolate endpoint logic.
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Ensure server package is importable
# ---------------------------------------------------------------------------
_ws = Path(__file__).resolve().parent.parent / "apps" / "web-server"
if str(_ws) not in sys.path:
    sys.path.insert(0, str(_ws))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_singletons():
    """Reset singleton service instances between tests."""
    import server.services.pr_data_service as pds

    pds._pr_data_service = None
    yield
    pds._pr_data_service = None


@pytest.fixture()
def project_dir(tmp_path: Path) -> Path:
    """Create a temporary project directory with .pfactory structure."""
    proj = tmp_path / "my-project"
    proj.mkdir()
    (proj / ".git").mkdir()
    (proj / ".pfactory" / "github" / "pr").mkdir(parents=True)
    return proj


@pytest.fixture()
def _mock_load_projects(project_dir: Path):
    """Patch load_projects so that 'test-proj' resolves to project_dir."""
    projects_dict = {"test-proj": {"path": str(project_dir), "name": "Test Project"}}
    with (
        patch(
            "server.routes.github._resolve_project_path",
            side_effect=lambda pid: (
                Path(projects_dict[pid]["path"]) if pid in projects_dict else None
            ),
        ),
        patch("server.services.project_paths.load_projects", return_value=projects_dict),
    ):
        yield


@pytest.fixture()
def client(_mock_load_projects):
    """FastAPI TestClient with auth disabled via settings."""
    from fastapi.testclient import TestClient
    from server.config import get_settings

    settings = get_settings()
    original_disable = settings.DISABLE_AUTH
    settings.DISABLE_AUTH = True

    from server.main import create_app

    app = create_app()

    yield TestClient(app)

    settings.DISABLE_AUTH = original_disable


# ---------------------------------------------------------------------------
# Sample gh CLI response data
# ---------------------------------------------------------------------------

_SAMPLE_PR_RAW = {
    "number": 42,
    "title": "Add feature X",
    "body": "Description of the PR",
    "state": "OPEN",
    "author": {"login": "octocat"},
    "headRefName": "feature-x",
    "baseRefName": "main",
    "additions": 10,
    "deletions": 3,
    "changedFiles": 2,
    "files": [
        {"path": "src/app.py", "additions": 8, "deletions": 2, "status": "modified"},
        {"path": "tests/test_app.py", "additions": 2, "deletions": 1, "status": "modified"},
    ],
    "assignees": [{"login": "reviewer1"}],
    "createdAt": "2026-01-15T10:00:00Z",
    "updatedAt": "2026-01-16T12:00:00Z",
    "url": "https://github.com/org/repo/pull/42",
}


# ===================================================================
# GET /api/projects/{projectId}/github/prs
# ===================================================================


class TestListPRs:
    """Tests for the PR list endpoint."""

    def test_list_prs_success(self, client, project_dir):
        """Returns mapped PRData list on success."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": json.dumps([_SAMPLE_PR_RAW])},
        ):
            resp = client.get("/api/projects/test-proj/github/prs")

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        prs = data["data"]
        assert len(prs) == 1
        pr = prs[0]
        assert pr["number"] == 42
        assert pr["title"] == "Add feature X"
        assert pr["state"] == "open"
        assert pr["author"]["login"] == "octocat"
        assert pr["headRefName"] == "feature-x"
        assert pr["htmlUrl"] == "https://github.com/org/repo/pull/42"

    def test_list_prs_with_state_filter(self, client, project_dir):
        """Passes state filter to gh CLI."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "[]"},
        ) as mock_gh:
            resp = client.get("/api/projects/test-proj/github/prs?state=closed")

        assert resp.status_code == 200
        # Verify state was forwarded
        call_args = mock_gh.call_args[0][0]
        assert "--state" in call_args
        assert "closed" in call_args

    def test_list_prs_gh_failure(self, client, project_dir):
        """Returns error when gh CLI fails."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": False, "error": "Not authenticated"},
        ):
            resp = client.get("/api/projects/test-proj/github/prs")

        data = resp.json()
        assert data["success"] is False
        assert "Not authenticated" in data.get("error", "")

    def test_list_prs_project_not_found(self, client):
        """Returns error for unknown project ID."""
        resp = client.get("/api/projects/nonexistent/github/prs")
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()

    def test_list_prs_empty_list(self, client, project_dir):
        """Returns empty array when no PRs exist."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "[]"},
        ):
            resp = client.get("/api/projects/test-proj/github/prs")

        data = resp.json()
        assert data["success"] is True
        assert data["data"] == []

    def test_list_prs_invalid_json(self, client, project_dir):
        """Returns empty list for unparseable gh output."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "not-json"},
        ):
            resp = client.get("/api/projects/test-proj/github/prs")

        data = resp.json()
        assert data["success"] is True
        assert data["data"] == []


# ===================================================================
# POST /api/projects/{projectId}/github/prs/{prNumber}/comment
# ===================================================================


class TestPostPRComment:
    """Tests for posting general PR comments."""

    def test_post_comment_success(self, client, project_dir):
        """Posts comment and returns success."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "Comment posted"},
        ):
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/comment",
                json={"body": "Great work on this PR!"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["data"]["posted"] is True

    def test_post_comment_empty_body_400(self, client, project_dir):
        """Returns 400 for empty comment body."""
        resp = client.post(
            "/api/projects/test-proj/github/prs/42/comment",
            json={"body": "   "},
        )

        assert resp.status_code == 400
        data = resp.json()
        assert "cannot be empty" in data["error"].lower()

    def test_post_comment_gh_failure(self, client, project_dir):
        """Returns 500 when gh CLI fails."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": False, "error": "Network error"},
        ):
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/comment",
                json={"body": "A comment"},
            )

        assert resp.status_code == 500

    def test_post_comment_project_not_found(self, client):
        """Returns 404 for unknown project."""
        resp = client.post(
            "/api/projects/nonexistent/github/prs/42/comment",
            json={"body": "Hello"},
        )
        assert resp.status_code == 404


# ===================================================================
# POST /api/projects/{projectId}/github/prs/{prNumber}/merge
# ===================================================================


class TestMergePR:
    """Tests for merging PRs."""

    def test_merge_squash_success(self, client, project_dir):
        """Merges PR with squash method."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "Merged"},
        ) as mock_gh:
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/merge",
                json={"mergeMethod": "squash"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["data"]["merged"] is True
        assert data["data"]["method"] == "squash"

        # Verify --squash was passed to gh
        call_args = mock_gh.call_args[0][0]
        assert "--squash" in call_args

    def test_merge_rebase_method(self, client, project_dir):
        """Merges PR with rebase method."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "Merged"},
        ) as mock_gh:
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/merge",
                json={"mergeMethod": "rebase"},
            )

        assert resp.status_code == 200
        call_args = mock_gh.call_args[0][0]
        assert "--rebase" in call_args

    def test_merge_default_method_squash(self, client, project_dir):
        """Defaults to squash when no method specified."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "Merged"},
        ):
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/merge",
                json={},
            )

        assert resp.status_code == 200
        assert resp.json()["data"]["method"] == "squash"

    def test_merge_invalid_method_400(self, client, project_dir):
        """Returns 400 for invalid merge method."""
        resp = client.post(
            "/api/projects/test-proj/github/prs/42/merge",
            json={"mergeMethod": "yolo"},
        )

        assert resp.status_code == 400
        data = resp.json()
        assert "Invalid merge method" in data["error"]

    def test_merge_gh_failure(self, client, project_dir):
        """Returns 500 when gh merge fails."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": False, "error": "Merge conflict"},
        ):
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/merge",
                json={"mergeMethod": "merge"},
            )

        assert resp.status_code == 500

    def test_merge_project_not_found(self, client):
        """Returns 404 for unknown project."""
        resp = client.post(
            "/api/projects/nonexistent/github/prs/42/merge",
            json={"mergeMethod": "squash"},
        )
        assert resp.status_code == 404


# ===================================================================
# POST /api/projects/{projectId}/github/prs/{prNumber}/assign
# ===================================================================


class TestAssignPR:
    """Tests for assigning users to PRs."""

    def test_assign_success(self, client, project_dir):
        """Assigns user and returns success."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": True, "output": "Assigned"},
        ) as mock_gh:
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/assign",
                json={"username": "octocat"},
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["data"]["assigned"] is True
        assert data["data"]["username"] == "octocat"

        # Verify --add-assignee was passed
        call_args = mock_gh.call_args[0][0]
        assert "--add-assignee" in call_args
        assert "octocat" in call_args

    def test_assign_empty_username_400(self, client, project_dir):
        """Returns 400 for empty username."""
        resp = client.post(
            "/api/projects/test-proj/github/prs/42/assign",
            json={"username": "   "},
        )

        assert resp.status_code == 400
        data = resp.json()
        assert "cannot be empty" in data["error"].lower()

    def test_assign_gh_failure(self, client, project_dir):
        """Returns 500 when gh CLI fails."""
        with patch(
            "server.services.pr_data_service._run_gh",
            return_value={"success": False, "error": "User not found"},
        ):
            resp = client.post(
                "/api/projects/test-proj/github/prs/42/assign",
                json={"username": "ghost"},
            )

        assert resp.status_code == 500

    def test_assign_project_not_found(self, client):
        """Returns 404 for unknown project."""
        resp = client.post(
            "/api/projects/nonexistent/github/prs/42/assign",
            json={"username": "octocat"},
        )
        assert resp.status_code == 404


# ===================================================================
# PRDataService unit tests (service layer)
# ===================================================================


class TestPRDataServiceUnit:
    """Direct unit tests for PRDataService methods."""

    def test_map_gh_pr_handles_missing_fields(self):
        """_map_gh_pr handles partial/missing data gracefully."""
        from server.services.pr_data_service import _map_gh_pr

        minimal = {"number": 1}
        mapped = _map_gh_pr(minimal)
        assert mapped["number"] == 1
        assert mapped["title"] == ""
        assert mapped["state"] == "open"
        assert mapped["author"]["login"] == ""
        assert mapped["files"] == []
        assert mapped["assignees"] == []

    def test_map_gh_pr_lowercases_state(self):
        """_map_gh_pr lowercases the state field."""
        from server.services.pr_data_service import _map_gh_pr

        pr = {"number": 1, "state": "MERGED"}
        mapped = _map_gh_pr(pr)
        assert mapped["state"] == "merged"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
