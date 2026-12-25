#!/usr/bin/env python3
"""
Pytest Configuration and Shared Fixtures
=========================================

Provides common test fixtures for the Auto-Build Framework test suite.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Generator
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest

# =============================================================================
# SKIP WEB-SERVER TESTS WHEN THEIR DEPS LIVE IN A DIFFERENT VENV
# =============================================================================
# The mechanism itself lives in tests/missing_deps.py, because it is needed by
# TWO conftests: this one and apps/web-server/tests/conftest.py. A conftest's
# hooks apply to its own directory and below, so the copy that used to be
# inline here could never reach apps/web-server/tests/ — the sibling tree whose
# tests it was written to protect. See that module for the full rationale (#453).
# Loaded by path, not by name: prepending tests/ to sys.path here would put all
# of its top-level names ahead of apps/backend for the whole session.
_MECHANISM_SPEC = importlib.util.spec_from_file_location(
    "missing_deps", Path(__file__).parent / "missing_deps.py"
)
missing_deps = importlib.util.module_from_spec(_MECHANISM_SPEC)
_MECHANISM_SPEC.loader.exec_module(missing_deps)

_missing_dep_modules = missing_deps.MISSING
_DEP_IMPORT_RE = missing_deps.IMPORT_RE


def pytest_ignore_collect(collection_path, config):
    """Skip a test module that imports a web-server dep absent from this venv."""
    return missing_deps.should_ignore(collection_path)


# =============================================================================
# PRE-MOCK EXTERNAL SDK MODULES - Must happen BEFORE adding pfactory to path
# =============================================================================
# These SDK modules may not be installed, so we mock them before any imports
# that might trigger loading code that depends on them.


def _create_sdk_mock():
    """Create a comprehensive mock for SDK modules."""
    mock = MagicMock()
    mock.ClaudeAgentOptions = MagicMock
    mock.ClaudeSDKClient = MagicMock
    mock.HookMatcher = MagicMock
    return mock


# Pre-mock claude_agent_sdk if not installed
if "claude_agent_sdk" not in sys.modules:
    sys.modules["claude_agent_sdk"] = _create_sdk_mock()
    sys.modules["claude_agent_sdk.types"] = MagicMock()

# Pre-mock claude_code_sdk if not installed
if "claude_code_sdk" not in sys.modules:
    sys.modules["claude_code_sdk"] = _create_sdk_mock()
    sys.modules["claude_code_sdk.types"] = MagicMock()

# Add apps/backend directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "apps" / "backend"))

# Same for scripts/, so the lint ratchet is importable under test
# (tests/test_ratchet_test_bar.py). It is a script directory, not a package, so
# there is nothing to install - this is the sibling-import arrangement it
# already gets when CI runs it as `python scripts/ratchet_lint.py`.
#
# APPENDED, not inserted: a script directory has no business shadowing a real
# first-party module, and prepending it would put all eight of its top-level
# names ahead of apps/backend for every test in the suite.
sys.path.append(str(Path(__file__).parent.parent / "scripts"))

# And apps/web-server, so `server.jobstore` (the shared plan-session store)
# imports in every run. Without it the store's availability depended on test
# order: run alone, a test got "No module named 'server'" and silently ran
# per-process; in a full run an earlier test had put the web-server on the path
# (#779). Appended for the same reason as scripts/.
_WEB_SERVER = Path(__file__).parent.parent / "apps" / "web-server"
sys.path.append(str(_WEB_SERVER))


# =============================================================================
# MODULE MOCK CLEANUP - Prevents test isolation issues
# =============================================================================

# List of modules that might be mocked by test files
# These need to be cleaned up between test modules to prevent leakage
_POTENTIALLY_MOCKED_MODULES = [
    "claude_code_sdk",
    "claude_code_sdk.types",
    "claude_agent_sdk",
    "claude_agent_sdk.types",
    "ui",
    "progress",
    "task_logger",
    "linear_updater",
    "client",
    "init",
    "review",
    "validate_spec",
    "graphiti_providers",
]

# Store original module references at import time (before any mocking)
_original_module_state = {}
for _name in _POTENTIALLY_MOCKED_MODULES:
    if _name in sys.modules:
        _original_module_state[_name] = sys.modules[_name]


def _cleanup_mocked_modules():
    """Remove any MagicMock modules from sys.modules."""
    for name in _POTENTIALLY_MOCKED_MODULES:
        if name in sys.modules:
            module = sys.modules[name]
            # Check if it's a MagicMock (indicating it was mocked)
            if isinstance(module, MagicMock):
                if name in _original_module_state:
                    sys.modules[name] = _original_module_state[name]
                else:
                    del sys.modules[name]


def pytest_sessionstart(session):
    """Clean up any mocked modules before the test session starts."""
    _cleanup_mocked_modules()
    _migrate_session_store()


# =============================================================================
# SHARED PLAN-SESSION STORE (#779)
# =============================================================================
# With DATABASE_URL set, PlanService reads and writes the shared plan_sessions
# table, as production does. Two things make that mode real and repeatable:
# the schema exists before the first PlanService is built, and every test
# starts with an empty table. With DATABASE_URL unset none of this runs.


def _migrate_session_store() -> None:
    """Bring DATABASE_URL to the Alembic head before collection starts.

    A hook, not a session fixture: collection already builds SERVICE (e.g.
    plan.agent_api imports it at module level), and a store resolved before
    the table exists marks the URL unavailable, so the whole run would stay
    per-process. `upgrade head` is a no-op on a database already at head.
    """
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url or ":memory:" in url:
        return
    _refuse_unless_test_database(url)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=_WEB_SERVER,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _refuse_unless_test_database(url: str) -> None:
    """The suite migrates and empties plan_sessions: never on a real database."""
    from sqlalchemy.engine import make_url  # noqa: PLC0415

    name = make_url(url).database or ""
    if "test" not in name:
        raise RuntimeError(
            f"refusing to migrate or empty plan_sessions in database {name!r}: "
            "the test suite only touches a database whose name contains 'test' (#779)"
        )


@pytest.fixture(autouse=True)
def _git_baseline_dir(tmp_path_factory, monkeypatch):
    """Git metadata baselines (Factory#3737) never touch the real home."""
    monkeypatch.setenv("FACTORY_GIT_BASELINE_DIR", str(tmp_path_factory.mktemp("git-baselines")))


@pytest.fixture(autouse=True)
def _projects_data_dir_off_home(tmp_path_factory, monkeypatch):
    """No test reads or writes a real data directory, wherever it lives (#1208).

    Set on the settings object, so every module that resolves the registry
    (``get_projects_file`` imported by name included) lands in a temporary
    directory, also when ``APP_PROJECTS_DATA_DIR`` names a real one. A test that
    points ``PROJECTS_DATA_DIR`` elsewhere still wins.
    """
    try:
        from server.config import get_settings  # noqa: PLC0415 - optional in backend-only runs
    except ImportError:  # backend-only environment: no web-server settings
        return
    monkeypatch.setattr(
        get_settings(), "PROJECTS_DATA_DIR", str(tmp_path_factory.mktemp("pfactory"))
    )


@pytest.fixture(autouse=True)
def _empty_session_store():
    """Each test sees only the sessions it creates, as it does per-process."""
    if not os.environ.get("DATABASE_URL", "").strip():
        yield
        return
    from sqlalchemy import delete, update  # noqa: PLC0415

    from plan import service as plan_service  # noqa: PLC0415
    from server.jobstore.plan_session_models import (  # noqa: PLC0415
        PlanSessionCounter,
        PlanSessionRow,
    )

    # A mark left by a test that pointed DATABASE_URL elsewhere must not
    # switch the rest of the run to per-process.
    plan_service._SESSION_STORE_UNAVAILABLE.clear()
    store = plan_service._resolve_session_store()
    if store is not None:
        _refuse_unless_test_database(os.environ["DATABASE_URL"])

        async def _wipe() -> None:
            async with store._sessionmaker() as db, db.begin():
                await db.execute(delete(PlanSessionRow))
                await db.execute(update(PlanSessionCounter).values(value=0))

        store._run(_wipe())
    yield


def persist(svc, session) -> None:
    """Save a session a test changed by hand, through the service's own save.

    `get()` returns a copy when a store is set, so an edit to it is invisible
    until saved. This goes through the same compare-and-set as every
    production transition, against the version stored now: the test means
    its copy to win.
    """
    store = svc._session_store
    if store is not None:
        row = store.get(session.session_id)
        session._store_version = row[1] if row is not None else 0
    svc._save(session)


def pytest_runtest_setup(item):
    """Clean up mocked modules before each test to ensure isolation."""
    import importlib

    module_name = item.module.__name__

    # Map of which test modules mock which specific modules
    # Each test module should only preserve the mocks it installed
    module_mocks = {
        "test_qa_criteria": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_report": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_report_iteration": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_report_recurring": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_report_project_detection": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_report_manual_plan": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_report_config": {
            "claude_agent_sdk",
            "ui",
            "progress",
            "task_logger",
            "linear_updater",
            "client",
        },
        "test_qa_loop": {
            "claude_code_sdk",
            "claude_code_sdk.types",
            "claude_agent_sdk",
            "claude_agent_sdk.types",
        },
        "test_spec_pipeline": {
            "claude_code_sdk",
            "claude_code_sdk.types",
            "init",
            "client",
            "review",
            "task_logger",
            "ui",
            "validate_spec",
        },
        "test_spec_complexity": {
            "claude_code_sdk",
            "claude_code_sdk.types",
            "claude_agent_sdk",
            "claude_agent_sdk.types",
        },
        "test_spec_phases": {
            "claude_code_sdk",
            "claude_code_sdk.types",
            "claude_agent_sdk",
            "graphiti_providers",
            "validate_spec",
            "client",
        },
    }

    # Get the mocks that the current test module needs to preserve
    preserved_mocks = module_mocks.get(module_name, set())

    # Track if we cleaned up any mocks
    cleaned_up = False

    # Clean up all mocked modules EXCEPT those needed by the current test module
    for name in _POTENTIALLY_MOCKED_MODULES:
        if name in preserved_mocks:
            continue  # Don't clean up mocks this module needs
        if name in sys.modules:
            module = sys.modules[name]
            if isinstance(module, MagicMock):
                if name in _original_module_state:
                    sys.modules[name] = _original_module_state[name]
                else:
                    del sys.modules[name]
                cleaned_up = True

    # If we cleaned up mocks, we need to reload modules that might have cached
    # references to the mocked versions.
    #
    # test_qa_criteria also re-installs progress/task_logger/etc. mocks at
    # module-import time, but qa.criteria may have already been imported by
    # an earlier test against the REAL progress module — its module-level
    # bindings then point at the wrong object. Reload the qa chain so the
    # mocks take effect.
    if cleaned_up and module_name in ("test_qa_loop", "test_review", "test_qa_criteria"):
        # Reload progress first
        if "progress" in sys.modules:
            importlib.reload(sys.modules["progress"])
        # Reload the entire qa module chain which imports progress
        for qa_module in ["qa.criteria", "qa.report", "qa.loop", "qa"]:
            if qa_module in sys.modules:
                try:
                    importlib.reload(sys.modules[qa_module])
                except Exception:
                    pass  # Some modules may fail to reload due to circular imports
        # Reload review module chain
        for review_module in ["review.state", "review.formatters", "review"]:
            if review_module in sys.modules:
                try:
                    importlib.reload(sys.modules[review_module])
                except Exception:
                    pass


# =============================================================================
# A TEST'S FAKE CI SIGNAL MUST NEVER REACH THE REAL CI JOB
# =============================================================================
# `$GITHUB_STEP_SUMMARY` is set on every Actions runner and names a file the
# runner renders as the job's own summary. Anything a test appends to it is
# indistinguishable, to a human reading the run, from something the build
# actually reported.
#
# That is not hypothetical: `tests/test_schema_drift.py::test_soft_skip_is_loud`
# calls `_warn_skipped()` to check a skip is loud, and `_warn_skipped()`'s third
# signal is a file append that `capsys` does not intercept. Measured on this
# suite: 254 bytes and one "SCHEMA DRIFT CHECK SKIPPED — NOT VERIFIED" block
# written into the summary of a run whose drift gate ran and PASSED (issue
# #457). A false skip notice is worse than no notice — it is exactly the signal
# #440 added the warning to carry, so if it also appears when nothing was
# skipped it stops meaning anything.
#
# Unset for every test, not just that one: the property is "no test writes to
# the real job summary", which belongs to the suite rather than to whichever
# module happens to trip it today. A test that wants to ASSERT summary-writing
# points the variable at its own tmp_path — a `monkeypatch.setenv` in the test
# body runs after this fixture and wins.
@pytest.fixture(autouse=True)
def _no_real_step_summary(monkeypatch):
    """Detach $GITHUB_STEP_SUMMARY so no test can write to the real CI job."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


def _is_remote(arg: str) -> bool:
    if "://" not in arg:
        return re.match(r"[\w.-]+@[\w.-]+:", arg) is not None
    host = urlsplit(arg).hostname or "localhost"
    local = ("127.0.0.1", "localhost", "::1")
    return host not in local and not host.endswith((".invalid", ".example"))


@pytest.fixture(autouse=True)
def _no_real_recon_clone(monkeypatch):
    """No test clones from a remote host: such a clone fails offline (#1259)."""
    try:
        from plan import stage_machine
        from plan.recon import clone
    except ModuleNotFoundError:  # a slim CI job without the planner's libraries
        return

    real = clone._run_git

    def offline(args, **kwargs):
        if args[0] == "clone" and any(map(_is_remote, args)):
            raise subprocess.CalledProcessError(128, ["git", *args], stderr="offline test")
        return real(args, **kwargs)

    monkeypatch.setattr(clone, "_run_git", offline)
    monkeypatch.setattr(stage_machine, "_run_git", offline)


# =============================================================================
# DIRECTORY FIXTURES
# =============================================================================


@pytest.fixture
def temp_dir() -> Generator[Path, None, None]:
    """Create a temporary directory that's cleaned up after the test."""
    temp_path = Path(tempfile.mkdtemp())
    yield temp_path
    shutil.rmtree(temp_path, ignore_errors=True)


@pytest.fixture
def temp_git_repo(temp_dir: Path) -> Generator[Path, None, None]:
    """Create a temporary git repository with initial commit."""
    # Initialize git repo
    subprocess.run(["git", "init"], cwd=temp_dir, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=temp_dir, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=temp_dir, capture_output=True)

    # Create initial commit
    test_file = temp_dir / "README.md"
    test_file.write_text("# Test Project\n")
    subprocess.run(["git", "add", "."], cwd=temp_dir, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=temp_dir, capture_output=True)

    # Ensure branch is named 'main' (some git configs default to 'master')
    subprocess.run(["git", "branch", "-M", "main"], cwd=temp_dir, capture_output=True)

    yield temp_dir


@pytest.fixture
def spec_dir(temp_dir: Path) -> Path:
    """Create a spec directory inside temp_dir."""
    spec_path = temp_dir / "spec"
    spec_path.mkdir(parents=True)
    return spec_path


# =============================================================================
# REVIEW FIXTURES - Import from review_fixtures.py
# =============================================================================

# Import review system fixtures from dedicated module
from tests.review_fixtures import (  # noqa: E402, F401
    approved_state,
    complete_spec_dir,
    pending_state,
    review_spec_dir,
)

# =============================================================================
# PROJECT STRUCTURE FIXTURES
# =============================================================================


@pytest.fixture
def python_project(temp_git_repo: Path) -> Path:
    """Create a sample Python project structure."""
    # Create pyproject.toml
    pyproject = {
        "project": {
            "name": "test-project",
            "version": "0.1.0",
            "dependencies": [
                "flask>=2.0",
                "pytest>=7.0",
                "sqlalchemy>=2.0",
            ],
        },
        "tool": {
            "pytest": {"testpaths": ["tests"]},
            "ruff": {"line-length": 100},
        },
    }

    # Write as TOML (we'll write manually since tomllib is read-only)
    toml_content = """[project]
name = "test-project"
version = "0.1.0"
dependencies = [
    "flask>=2.0",
    "pytest>=7.0",
    "sqlalchemy>=2.0",
]

[tool.pytest]
testpaths = ["tests"]

[tool.ruff]
line-length = 100
"""
    (temp_git_repo / "pyproject.toml").write_text(toml_content)

    # Create Python files
    (temp_git_repo / "app").mkdir()
    (temp_git_repo / "app" / "__init__.py").write_text("# App module\n")
    (temp_git_repo / "app" / "main.py").write_text("def main():\n    pass\n")

    # Create .env file
    (temp_git_repo / ".env").write_text("DATABASE_URL=postgresql://localhost/test\n")

    # Commit changes
    subprocess.run(["git", "add", "."], cwd=temp_git_repo, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add Python project structure"],
        cwd=temp_git_repo,
        capture_output=True,
    )

    return temp_git_repo


@pytest.fixture
def node_project(temp_git_repo: Path) -> Path:
    """Create a sample Node.js project structure."""
    package_json = {
        "name": "test-project",
        "version": "1.0.0",
        "scripts": {
            "dev": "next dev",
            "build": "next build",
            "test": "jest",
            "lint": "eslint .",
        },
        "dependencies": {
            "next": "^14.0.0",
            "react": "^18.0.0",
            "prisma": "^5.0.0",
        },
        "devDependencies": {
            "jest": "^29.0.0",
            "eslint": "^8.0.0",
            "typescript": "^5.0.0",
        },
    }

    (temp_git_repo / "package.json").write_text(json.dumps(package_json, indent=2))
    (temp_git_repo / "tsconfig.json").write_text('{"compilerOptions": {}}')

    # Create source files
    (temp_git_repo / "src").mkdir()
    (temp_git_repo / "src" / "index.ts").write_text("export const main = () => {};\n")

    # Commit changes
    subprocess.run(["git", "add", "."], cwd=temp_git_repo, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add Node.js project structure"],
        cwd=temp_git_repo,
        capture_output=True,
    )

    return temp_git_repo


@pytest.fixture
def docker_project(temp_git_repo: Path) -> Path:
    """Create a project with Docker configuration."""
    # Dockerfile
    dockerfile = """FROM python:3.11-slim
WORKDIR /app
COPY . .
RUN pip install -r requirements.txt
CMD ["python", "main.py"]
"""
    (temp_git_repo / "Dockerfile").write_text(dockerfile)

    # docker-compose.yml
    compose = """services:
  app:
    build: .
    ports:
      - "3114:3114"
  postgres:
    image: postgres:15
    environment:
      POSTGRES_DB: test
  redis:
    image: redis:7
"""
    (temp_git_repo / "docker-compose.yml").write_text(compose)

    # requirements.txt
    (temp_git_repo / "requirements.txt").write_text("flask\nredis\npsycopg2-binary\n")

    # Commit changes
    subprocess.run(["git", "add", "."], cwd=temp_git_repo, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add Docker configuration"], cwd=temp_git_repo, capture_output=True
    )

    return temp_git_repo


# =============================================================================
# IMPLEMENTATION PLAN FIXTURES
# =============================================================================


@pytest.fixture
def sample_test_plan() -> dict:
    """Return a sample implementation plan structure."""
    return {
        "feature": "User Avatar Upload",
        "workflow_type": "feature",
        "services_involved": ["backend", "worker", "frontend"],
        "phases": [
            {
                "phase": 1,
                "name": "Backend Foundation",
                "type": "setup",
                "chunks": [
                    {
                        "id": "chunk-1-1",
                        "description": "Add avatar fields to User model",
                        "service": "backend",
                        "status": "completed",
                        "files_to_modify": ["app/models/user.py"],
                        "files_to_create": ["migrations/add_avatar.py"],
                    },
                    {
                        "id": "chunk-1-2",
                        "description": "POST /api/users/avatar endpoint",
                        "service": "backend",
                        "status": "pending",
                        "files_to_modify": ["app/routes/users.py"],
                    },
                ],
                "depends_on": [],
            },
            {
                "phase": 2,
                "name": "Worker Pipeline",
                "type": "implementation",
                "chunks": [
                    {
                        "id": "chunk-2-1",
                        "description": "Image processing task",
                        "service": "worker",
                        "status": "pending",
                        "files_to_create": ["app/tasks/images.py"],
                    },
                ],
                "depends_on": [1],
            },
            {
                "phase": 3,
                "name": "Frontend",
                "type": "implementation",
                "chunks": [
                    {
                        "id": "chunk-3-1",
                        "description": "AvatarUpload component",
                        "service": "frontend",
                        "status": "pending",
                        "files_to_create": ["src/components/AvatarUpload.tsx"],
                    },
                ],
                "depends_on": [1],
            },
        ],
        "final_acceptance": [
            "User can upload avatar from profile page",
            "Avatar is automatically resized",
        ],
    }


@pytest.fixture
def test_plan_file(spec_dir: Path, sample_test_plan: dict) -> Path:
    """Create an test_plan.json file in the spec directory."""
    plan_file = spec_dir / "test_plan.json"
    plan_file.write_text(json.dumps(sample_test_plan, indent=2))
    return plan_file


# =============================================================================
# SPEC FIXTURES
# =============================================================================


@pytest.fixture
def sample_spec() -> str:
    """Return a sample spec content."""
    return """# Avatar Upload Feature

## Overview
Allow users to upload and manage their profile avatars.

## Requirements
1. Users can upload PNG, JPG, or WebP images
2. Images are automatically resized to 200x200
3. Original images are stored for future cropping
4. Upload progress is shown in UI

## Acceptance Criteria
- [ ] POST /api/users/avatar endpoint accepts image uploads
- [ ] Images are processed asynchronously by worker
- [ ] Frontend shows upload progress
- [ ] Avatar displays correctly after upload
"""


@pytest.fixture
def spec_file(spec_dir: Path, sample_spec: str) -> Path:
    """Create a spec.md file in the spec directory."""
    spec_file = spec_dir / "spec.md"
    spec_file.write_text(sample_spec)
    return spec_file


# =============================================================================
# QA FIXTURES
# =============================================================================


@pytest.fixture
def qa_signoff_approved() -> dict:
    """Return an approved QA signoff structure."""
    return {
        "status": "approved",
        "qa_session": 1,
        "timestamp": "2024-01-01T12:00:00",
        "tests_passed": {
            "unit": True,
            "integration": True,
            "e2e": True,
        },
    }


@pytest.fixture
def qa_signoff_rejected() -> dict:
    """Return a rejected QA signoff structure."""
    return {
        "status": "rejected",
        "qa_session": 1,
        "timestamp": "2024-01-01T12:00:00",
        "issues_found": [
            {"title": "Test failure", "type": "unit_test"},
            {"title": "Missing validation", "type": "acceptance"},
        ],
    }


@pytest.fixture
def project_dir(temp_dir: Path) -> Path:
    """Create a project directory for testing."""
    project = temp_dir / "project"
    project.mkdir()
    return project


@pytest.fixture
def spec_with_plan(spec_dir: Path) -> Path:
    """Create a spec directory with implementation plan."""
    plan = {
        "spec_name": "test-spec",
        "qa_signoff": {
            "status": "pending",
            "qa_session": 0,
        },
    }
    plan_file = spec_dir / "test_plan.json"
    with open(plan_file, "w") as f:
        json.dump(plan, f)
    return spec_dir


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


@pytest.fixture
def make_commit(temp_git_repo: Path):
    """Factory fixture to create commits."""

    def _make_commit(filename: str, content: str, message: str) -> str:
        filepath = temp_git_repo / filename
        filepath.parent.mkdir(parents=True, exist_ok=True)
        filepath.write_text(content)
        subprocess.run(["git", "add", "."], cwd=temp_git_repo, capture_output=True)
        subprocess.run(["git", "commit", "-m", message], cwd=temp_git_repo, capture_output=True)
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=temp_git_repo, capture_output=True, text=True
        )
        return result.stdout.strip()

    return _make_commit


@pytest.fixture
def stage_files(temp_git_repo: Path):
    """Factory fixture to stage files without committing."""

    def _stage_files(files: dict[str, str]) -> None:
        for filename, content in files.items():
            filepath = temp_git_repo / filename
            filepath.parent.mkdir(parents=True, exist_ok=True)
            filepath.write_text(content)
        subprocess.run(["git", "add", "."], cwd=temp_git_repo, capture_output=True)

    return _stage_files


# =============================================================================
# PHASE TESTING FIXTURES - Mock functions for spec/phases.py testing
# =============================================================================


@pytest.fixture
def mock_run_agent_fn():
    """
    Mock agent function for testing PhaseExecutor.

    Returns a factory that creates mock agent functions with configurable responses.

    Usage:
        async def test_something(mock_run_agent_fn):
            agent_fn = mock_run_agent_fn(success=True, output="Done")
            result = await agent_fn("prompt.md")
            assert result == (True, "Done")
    """

    def _create_mock(
        success: bool = True,
        output: str = "Agent completed successfully",
        side_effect: list = None,
    ):
        """Create a mock agent function.

        Args:
            success: Whether the agent should succeed
            output: The output message to return
            side_effect: Optional list of (success, output) tuples for sequential calls
        """
        call_count = 0

        async def _mock_agent(
            prompt_file: str,
            additional_context: str = None,
            phase_name: str = None,
        ) -> tuple[bool, str]:
            nonlocal call_count
            if side_effect is not None:
                if call_count < len(side_effect):
                    result = side_effect[call_count]
                    call_count += 1
                    return result
                # Fallback to last result if more calls than expected
                return side_effect[-1]
            return (success, output)

        _mock_agent.call_count = 0
        return _mock_agent

    return _create_mock


@pytest.fixture
def mock_task_logger():
    """
    Mock TaskLogger for testing PhaseExecutor.

    Returns a mock object that tracks all log calls without side effects.

    Usage:
        def test_something(mock_task_logger):
            executor = PhaseExecutor(..., task_logger=mock_task_logger, ...)
            # After test
            assert mock_task_logger.log.call_count > 0
    """
    from unittest.mock import MagicMock

    logger = MagicMock()
    logger.log = MagicMock()
    logger.start_phase = MagicMock()
    logger.end_phase = MagicMock()
    logger.tool_start = MagicMock()
    logger.tool_end = MagicMock()
    logger.save = MagicMock()
    return logger


@pytest.fixture
def mock_ui_module():
    """
    Mock UI module for testing PhaseExecutor.

    Provides mock implementations of UI functions used by PhaseExecutor.

    Usage:
        def test_something(mock_ui_module):
            executor = PhaseExecutor(..., ui_module=mock_ui_module, ...)
            # UI calls are captured
            assert mock_ui_module.print_status.called
    """
    from unittest.mock import MagicMock

    ui = MagicMock()
    ui.print_status = MagicMock()
    ui.muted = MagicMock(return_value="")
    ui.bold = MagicMock(return_value="")
    ui.success = MagicMock(return_value="")
    ui.error = MagicMock(return_value="")
    ui.warning = MagicMock(return_value="")
    ui.info = MagicMock(return_value="")
    ui.highlight = MagicMock(return_value="")
    return ui


@pytest.fixture
def mock_spec_validator():
    """
    Mock spec validator for testing PhaseExecutor.

    Returns a mock validator with configurable validation results.

    Usage:
        def test_something(mock_spec_validator):
            validator = mock_spec_validator(spec_valid=True, plan_valid=True)
            result = validator.validate_spec_document()
            assert result.valid
    """
    from dataclasses import dataclass
    from unittest.mock import MagicMock

    @dataclass
    class MockValidationResult:
        valid: bool
        checkpoint: str = "test"
        errors: list = None
        fixes: list = None

        def __post_init__(self):
            if self.errors is None:
                self.errors = []
            if self.fixes is None:
                self.fixes = []

    def _create_mock(
        spec_valid: bool = True,
        plan_valid: bool = True,
        context_valid: bool = True,
        all_valid: bool = None,
    ):
        validator = MagicMock()

        # validate_spec_document
        spec_result = MockValidationResult(
            valid=spec_valid,
            checkpoint="spec_document",
            errors=[] if spec_valid else ["Spec validation failed"],
        )
        validator.validate_spec_document = MagicMock(return_value=spec_result)

        # validate_test_plan
        plan_result = MockValidationResult(
            valid=plan_valid,
            checkpoint="test_plan",
            errors=[] if plan_valid else ["Plan validation failed"],
        )
        validator.validate_test_plan = MagicMock(return_value=plan_result)

        # validate_context
        context_result = MockValidationResult(
            valid=context_valid,
            checkpoint="context",
            errors=[] if context_valid else ["Context validation failed"],
        )
        validator.validate_context = MagicMock(return_value=context_result)

        # validate_all returns list of all results
        if all_valid is None:
            all_valid = spec_valid and plan_valid and context_valid

        all_results = [spec_result, plan_result, context_result]
        if not all_valid:
            # Add at least one failing result
            if spec_valid and plan_valid and context_valid:
                all_results[0] = MockValidationResult(
                    valid=False,
                    checkpoint="spec_document",
                    errors=["Override: all_valid=False"],
                )
        validator.validate_all = MagicMock(return_value=all_results)

        return validator

    return _create_mock


# =============================================================================
# SAMPLE DATA FIXTURES - Sample JSON data for phase testing
# =============================================================================


@pytest.fixture
def sample_requirements_json() -> dict:
    """
    Sample requirements.json data for testing.

    Returns a dict that can be written to requirements.json in test specs.
    """
    return {
        "task_description": "Add user authentication using OAuth2 with Google provider",
        "workflow_type": "feature",
        "services_involved": ["backend", "frontend"],
        "user_requirements": [
            "Users should be able to sign in with Google",
            "Session should persist across page refreshes",
            "Logout should clear all session data",
        ],
        "acceptance_criteria": [
            "POST /api/auth/google endpoint accepts OAuth token",
            "Frontend shows Google sign-in button",
            "User profile displays after successful login",
        ],
        "constraints": [
            "Must use existing user table schema",
            "No third-party auth libraries except google-auth",
        ],
        "out_of_scope": [
            "Other OAuth providers",
            "Password-based authentication",
        ],
    }


@pytest.fixture
def sample_complexity_assessment() -> dict:
    """
    Sample complexity_assessment.json data for testing.

    Returns a dict representing an AI-assessed complexity for a standard task.
    """
    return {
        "complexity": "standard",
        "confidence": 0.85,
        "reasoning": "2 services involved, OAuth integration requires research",
        "signals": {
            "simple_keywords": 0,
            "complex_keywords": 2,
            "multi_service_keywords": 2,
            "external_integrations": 1,
            "infrastructure_changes": False,
            "estimated_files": 6,
            "estimated_services": 2,
            "explicit_services": 2,
        },
        "estimated_files": 6,
        "estimated_services": 2,
        "external_integrations": ["oauth", "google"],
        "infrastructure_changes": False,
        "phases_to_run": [
            "discovery",
            "historical_context",
            "requirements",
            "research",
            "context",
            "spec_writing",
            "planning",
            "validation",
        ],
        "needs_research": True,
        "needs_self_critique": False,
        "dev_mode": False,
        "created_at": "2024-01-15T10:30:00",
    }


@pytest.fixture
def sample_context_json() -> dict:
    """
    Sample context.json data for testing.

    Returns a dict representing discovered file context for a task.
    """
    return {
        "task_description": "Add user authentication using OAuth2",
        "services_involved": ["backend", "frontend"],
        "files_to_modify": [
            {
                "path": "backend/app/routes/auth.py",
                "reason": "Add OAuth endpoints",
                "service": "backend",
            },
            {
                "path": "frontend/src/components/Login.tsx",
                "reason": "Add Google sign-in button",
                "service": "frontend",
            },
        ],
        "files_to_create": [
            {
                "path": "backend/app/services/oauth.py",
                "reason": "OAuth service implementation",
                "service": "backend",
            },
        ],
        "files_to_reference": [
            {
                "path": "backend/app/models/user.py",
                "reason": "Existing user model schema",
                "service": "backend",
            },
            {
                "path": "backend/app/config.py",
                "reason": "Configuration patterns",
                "service": "backend",
            },
        ],
        "created_at": "2024-01-15T10:35:00",
    }


@pytest.fixture
def sample_project_index() -> dict:
    """
    Sample project_index.json data for testing.

    Returns a dict representing discovered project structure.
    """
    return {
        "project_type": "monorepo",
        "services": {
            "backend": {
                "path": "backend",
                "language": "python",
                "framework": "fastapi",
                "package_manager": "pip",
            },
            "frontend": {
                "path": "frontend",
                "language": "typescript",
                "framework": "next",
                "package_manager": "npm",
            },
        },
        "file_count": 150,
        "top_level_dirs": ["backend", "frontend", "docs", ".github"],
        "config_files": ["pyproject.toml", "package.json", "docker-compose.yml"],
        "has_tests": True,
        "has_ci": True,
        "created_at": "2024-01-15T10:25:00",
    }


@pytest.fixture
def sample_graph_hints() -> dict:
    """
    Sample graph_hints.json data for testing historical context phase.

    Returns a dict representing Graphiti knowledge graph hints.
    """
    return {
        "enabled": True,
        "query": "Add user authentication using OAuth2",
        "hints": [
            {
                "type": "session_insight",
                "content": "Previous OAuth implementation used refresh tokens stored in HTTP-only cookies",
                "relevance": 0.92,
            },
            {
                "type": "gotcha",
                "content": "Google OAuth requires verified domain for production",
                "relevance": 0.88,
            },
            {
                "type": "pattern",
                "content": "Auth routes follow /api/auth/{provider} convention",
                "relevance": 0.85,
            },
        ],
        "hint_count": 3,
        "created_at": "2024-01-15T10:28:00",
    }


@pytest.fixture
def sample_research_json() -> dict:
    """
    Sample research.json data for testing research phase.

    Returns a dict representing external research findings.
    """
    return {
        "integrations_researched": [
            {
                "name": "google-auth",
                "package": "google-auth>=2.0.0",
                "documentation_url": "https://google-auth.readthedocs.io/",
                "findings": [
                    "Use google.oauth2.id_token for token verification",
                    "Requires GOOGLE_CLIENT_ID environment variable",
                ],
                "gotchas": [
                    "Token verification requires network call to Google",
                ],
            },
        ],
        "api_patterns": {
            "oauth_flow": "Authorization code flow with PKCE recommended",
            "token_storage": "Store refresh token server-side, access token in memory",
        },
        "security_considerations": [
            "Validate token audience matches client ID",
            "Use state parameter to prevent CSRF",
        ],
        "created_at": "2024-01-15T10:40:00",
    }


@pytest.fixture
def populated_spec_dir(
    spec_dir: Path,
    sample_requirements_json: dict,
    sample_complexity_assessment: dict,
    sample_context_json: dict,
    sample_project_index: dict,
) -> Path:
    """
    Create a fully populated spec directory with all required files.

    Useful for testing phases that depend on earlier phase outputs.
    """
    # Write all JSON files
    (spec_dir / "requirements.json").write_text(json.dumps(sample_requirements_json, indent=2))
    (spec_dir / "complexity_assessment.json").write_text(
        json.dumps(sample_complexity_assessment, indent=2)
    )
    (spec_dir / "context.json").write_text(json.dumps(sample_context_json, indent=2))
    (spec_dir / "project_index.json").write_text(json.dumps(sample_project_index, indent=2))

    # Write sample spec.md
    spec_content = """# User Authentication with OAuth2

## Overview
Add Google OAuth2 authentication to the application.

## Requirements
1. Users can sign in with Google
2. Sessions persist across page refreshes
3. Logout clears all session data

## Implementation Notes
"""
    (spec_dir / "spec.md").write_text(spec_content)

    return spec_dir


# =============================================================================
# MERGE SYSTEM FIXTURES AND SAMPLE DATA
# =============================================================================

# Import merge module (path already added at top of conftest)
try:
    from merge import (
        AIResolver,
        AutoMerger,
        ConflictDetector,
        FileEvolutionTracker,
        SemanticAnalyzer,
    )
except ImportError:
    # Module will be available when tests run
    pass

# Sample data constants moved to test_fixtures.py
# Import from there if needed in test files


@pytest.fixture
def semantic_analyzer():
    """Create a SemanticAnalyzer instance."""
    from merge import SemanticAnalyzer

    return SemanticAnalyzer()


@pytest.fixture
def conflict_detector():
    """Create a ConflictDetector instance."""
    from merge import ConflictDetector

    return ConflictDetector()


@pytest.fixture
def auto_merger():
    """Create an AutoMerger instance."""
    from merge import AutoMerger

    return AutoMerger()


@pytest.fixture
def file_tracker(temp_git_repo: Path):
    """Create a FileEvolutionTracker instance."""
    from merge import FileEvolutionTracker

    return FileEvolutionTracker(temp_git_repo)


@pytest.fixture
def ai_resolver():
    """Create an AIResolver without AI function (for unit tests)."""
    from merge import AIResolver

    return AIResolver()


@pytest.fixture
def mock_ai_resolver():
    """Create an AIResolver with mocked AI function."""
    from merge import AIResolver

    def mock_ai_call(system: str, user: str) -> str:
        # Return TypeScript code with merged hooks
        code = "const merged = useAuth();\n"
        code += "const other = useOther();\n"
        code += "return <div>Merged</div>;"
        return code

    return AIResolver(ai_call_fn=mock_ai_call)


@pytest.fixture
def temp_project(temp_git_repo: Path):
    """
    Create a temporary project with mixed language files for testing file tracker.

    Creates:
    - src/App.tsx (React component)
    - src/utils.py (Python module)
    """
    from tests.test_fixtures import SAMPLE_PYTHON_MODULE, SAMPLE_REACT_COMPONENT

    # Create src directory
    src_dir = temp_git_repo / "src"
    src_dir.mkdir(parents=True, exist_ok=True)

    # Create App.tsx
    app_tsx = src_dir / "App.tsx"
    app_tsx.write_text(SAMPLE_REACT_COMPONENT)

    # Create utils.py
    utils_py = src_dir / "utils.py"
    utils_py.write_text(SAMPLE_PYTHON_MODULE)

    # Commit the files
    subprocess.run(["git", "add", "."], cwd=temp_git_repo, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add source files"], cwd=temp_git_repo, capture_output=True
    )

    return temp_git_repo


# =============================================================================
# ENDPOINT TESTING FIXTURES
# =============================================================================

# Import endpoint testing fixtures from endpoint_test_utils.py
# Guard against environments where FastAPI / web-server deps are not installed
# (e.g. pure backend CI runs).  Tests that require these fixtures will be
# collected but skipped automatically by pytest when the fixtures are missing.
try:
    from tests.endpoint_test_utils import (  # noqa: E402, F401
        assert_endpoint,
        authenticated_client,
        client,
        endpoint_integration_helper,
        mock_ai_service,
        mock_api_profiles,
        mock_background_task,
        mock_claude_profiles,
        mock_file_system,
        mock_gh_cli,
        mock_glab_cli,
        mock_ideation_json,
        mock_roadmap_json,
        mock_subprocess,
        test_app,
        test_data_factory,
    )
except ImportError:
    # FastAPI (or another web-server dependency) is not installed.
    # Stub out all endpoint fixtures as pytest.skip wrappers so that
    # backend-only test runs still collect and report cleanly.
    import pytest as _pytest

    def _make_skip_fixture(name: str):
        @_pytest.fixture(name=name)
        def _skipped():
            _pytest.skip(f"FastAPI not installed – endpoint fixture '{name}' unavailable")

        return _skipped

    for _name in (
        "test_app",
        "client",
        "authenticated_client",
        "mock_file_system",
        "mock_claude_profiles",
        "mock_api_profiles",
        "mock_roadmap_json",
        "mock_ideation_json",
        "mock_subprocess",
        "mock_glab_cli",
        "mock_gh_cli",
        "mock_ai_service",
        "mock_background_task",
        "test_data_factory",
        "assert_endpoint",
        "endpoint_integration_helper",
    ):
        globals()[_name] = _make_skip_fixture(_name)


# =============================================================================
# CRITICAL FAST LANE (#97)
# =============================================================================
# A curated set of fast, hermetic, high-signal test modules that form the
# required PR gate (`pytest -m critical`). The full suite still runs on
# merge-to-dev and nightly. Keep this list short and deterministic — no
# external services, no Docker, sub-second per module — so the gate stays a
# quick, reliable signal. Add a module here (not a `slow`/service-dependent
# one) when it guards a core invariant worth blocking a merge on.
CRITICAL_MODULES = frozenset(
    {
        "test_output_envelope",  # shared agent-output JSON envelope (#96)
        "test_stage_events",  # per-stage pipeline events (#95)
        "test_liveness",  # stall watchdog (#95)
        "test_liveness_sweep",  # stall watchdog driver (#95)
        "test_security",  # command allowlist / sandbox invariants
        "test_coverage_delta",  # Evaluator coverage signal
        "test_triage_dedup",  # Triager dedup + rank
        "test_triager_completion_webhook",  # #85 completion callback contract
        "test_resolve_test_target_credentials",  # test-target cred resolver (#107)
        "test_pfactory_yml_test_credentials",  # .pfactory.yml test_credentials schema (#107)
        "test_config_to_credential_specs",  # schema→resolver-spec glue (#107)
        "test_platform_templates",  # shipped platform/infra template library
        "test_provider_runtime",  # provider CLI version manager (#121)
        "test_kubernetes_runtime",  # kubectl port-forward dispatch (#108)
        "test_visual_baseline",  # visual-regression baseline store (#109)
        "test_auth_setup_render",  # Playwright storageState auth render (#107)
        "test_auth_tagging",  # Planner requires_auth tagging (#107 task 6)
        "test_pfactory_yml_cloud_target",  # CloudProviderTarget schema (#133/#134)
        "test_mermaid_diagram",  # cloud topology diagram generator (#133/#136)
        "test_cloud_discovery",  # cloud discovery primitive (#133/#135)
        "test_cloud_assessment",  # cloud OCSF→verdict mapping (#133/#138)
        "test_cloud_report",  # cloud assessment report + task-write (#133/#138)
        "test_cloud_runner",  # cloud assessment orchestrator / auto-run (#133/#138)
        "test_cloud_remediation",  # cloud remediation plan (#133/#150)
        "test_cloud_issues",  # findings → GitHub issues (#133/#152)
        "test_cloud_store",  # multi-assessment portal store + downloads (#133/#152)
        "test_speckit_render",  # RFC-0015 §3.3 spec/plan/tasks markdown emit (#215)
        "test_constitution",  # RFC-0015 §3.1 constitution parse/attach/inject (#213)
        "test_speckit_ingest",  # RFC-0015 §3.2 spec-kit workspace ingest (#214)
        "test_red_team_lens",  # RFC-0015 §4 D1 adversarial red-team review lens (#216)
    }
)


def pytest_collection_modifyitems(config, items):
    """Tag every test in a CRITICAL_MODULES file with the ``critical`` marker.

    Centralising the curated set here keeps it in one visible place and avoids
    sprinkling ``pytestmark`` across the modules (which would risk import-order
    lint churn). Dynamically-added markers are honoured by ``-m critical``.
    """
    for item in items:
        if item.path.stem in CRITICAL_MODULES:
            item.add_marker(pytest.mark.critical)


@pytest.fixture(autouse=True)
def _reset_memory_trust_window():
    """The untrusted-content window is process state; never leak it across tests."""
    try:
        from memory import trust
    except ImportError:
        yield
        return
    trust._state.clear()
    yield
    trust._state.clear()
