"""
Git, Ollama, MCP, and utility routes.
"""

import asyncio
import logging
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from factory_common.logsafe import sanitize_log
from factory_common.url_safety import assert_safe_outbound_url, build_no_redirect_opener
from server.database.engine import get_db
from server.pty.access import project_id_for_path
from server.routes.project_authz import (
    PlanAccessChecker,
    guarded_by,
    is_deployment_admin,
    require_camel_project_access,
    require_deployment_admin,
    require_path_project_role,
    require_project_role,
)
from server.services.project_paths import load_projects

from ..services.git_utils import (  # #335
    confine_to_workspace,
    run_gh_command,
    run_git_command,
    safe_spec_component,
)

logger = logging.getLogger(__name__)

router = APIRouter()


# ============================================
# Git Routes
# ============================================


@router.get("/branches")
@guarded_by(require_path_project_role)
async def get_git_branches(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    path: str = Query(...),
):
    """Get all branches for a repository."""
    await require_path_project_role(getattr(request.state, "user", None), path, "viewer", db)
    result = run_git_command(["branch", "--format=%(refname:short)"], path)
    if result["success"]:
        branches = [b.strip() for b in result["output"].split("\n") if b.strip()]
        return {"success": True, "data": branches}
    return {"success": True, "data": []}


@router.get("/current-branch")
@guarded_by(require_path_project_role)
async def get_current_git_branch(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    path: str = Query(...),
):
    """Get current branch name."""
    await require_path_project_role(getattr(request.state, "user", None), path, "viewer", db)
    result = run_git_command(["branch", "--show-current"], path)
    if result["success"]:
        return {"success": True, "data": result["output"]}
    return {"success": True, "data": None}


@router.get("/main-branch")
@guarded_by(require_path_project_role)
async def detect_main_branch(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    path: str = Query(...),
):
    """Detect the main branch (main or master)."""
    await require_path_project_role(getattr(request.state, "user", None), path, "viewer", db)
    # Check for main first
    result = run_git_command(["rev-parse", "--verify", "main"], path)
    if result["success"]:
        return {"success": True, "data": "main"}

    # Check for master
    result = run_git_command(["rev-parse", "--verify", "master"], path)
    if result["success"]:
        return {"success": True, "data": "master"}

    return {"success": True, "data": None}


@router.get("/status")
@guarded_by(require_path_project_role)
async def check_git_status(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    path: str = Query(...),
):
    """Check git status for a repository."""
    await require_path_project_role(getattr(request.state, "user", None), path, "viewer", db)
    # #335: confine caller-supplied path before it touches the filesystem
    try:
        path = str(confine_to_workspace(path))
    except ValueError:
        return {"success": False, "error": "path outside the allowed workspace"}
    # Check if it's a git repo
    git_dir = Path(path) / ".git"
    if not git_dir.exists():
        return {
            "success": True,
            "data": {"isGitRepo": False, "hasCommits": False, "currentBranch": None},
        }

    # Get current branch
    branch_result = run_git_command(["branch", "--show-current"], path)
    current_branch = branch_result.get("output") if branch_result["success"] else None

    # Check for commits
    commit_result = run_git_command(["rev-parse", "HEAD"], path)
    has_commits = commit_result["success"]

    return {
        "success": True,
        "data": {"isGitRepo": True, "hasCommits": has_commits, "currentBranch": current_branch},
    }


class InitGitRequest(BaseModel):
    path: str


@router.post("/init")
@guarded_by(require_project_role, PlanAccessChecker)
async def initialize_git(
    request: InitGitRequest,
    http_request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Initialize a new git repository with an initial commit (if needed)."""
    principal = getattr(http_request.state, "user", None)
    # #335: confine caller-supplied path before any filesystem/git access
    try:
        path = str(confine_to_workspace(request.path))
    except ValueError:
        return {"success": False, "error": "path outside the allowed workspace"}
    project_id = project_id_for_path(path)
    if project_id is not None:
        await require_project_role(principal, project_id, "member", db=db)
    else:
        await PlanAccessChecker("member").check(principal, None, db)
        if any(
            Path(data["path"]).resolve().is_relative_to(Path(path))  # noqa: ASYNC240
            for data in load_projects().values()
            if data.get("path")
        ):
            raise HTTPException(status_code=404, detail="Project not found")
        # a host folder outside every project; 404 as for any hidden path
        if not await is_deployment_admin(principal, db):
            raise HTTPException(status_code=404, detail="Project not found")
    git_dir = Path(path) / ".git"

    # Check if already a git repo
    is_git_repo = git_dir.exists()

    # Check if repo already has commits
    has_commits = False
    if is_git_repo:
        commit_check = await asyncio.to_thread(run_git_command, ["rev-parse", "HEAD"], path)
        has_commits = commit_check["success"]

    # If already has commits, nothing to do
    if has_commits:
        return {"success": True}

    # Initialize git repo if not already
    if not is_git_repo:
        result = await asyncio.to_thread(run_git_command, ["init"], path)
        if not result["success"]:
            logger.warning(
                "git init failed for %s: %s", sanitize_log(path), sanitize_log(result.get("error"))
            )
            return {"success": False, "error": "Failed to initialize git repository"}

    # Create .gitignore if it doesn't exist
    gitignore_path = Path(path) / ".gitignore"
    if not gitignore_path.exists():
        try:
            gitignore_path.write_text(
                "# Auto-generated gitignore\n"
                "node_modules/\n"
                ".env\n"
                ".env.local\n"
                "__pycache__/\n"
                "*.pyc\n"
                ".venv/\n"
                "venv/\n"
                ".pfactory/\n"
                "dist/\n"
                "build/\n"
            )
        except Exception:
            pass  # Not critical if this fails

    # Stage all files and create initial commit (only if no commits yet)
    await asyncio.to_thread(run_git_command, ["add", "-A"], path)
    await asyncio.to_thread(
        run_git_command, ["commit", "-m", "Initial commit", "--allow-empty"], path
    )

    return {"success": True}


# ============================================
# Ollama Routes
# ============================================

ollama_router = APIRouter()


def check_ollama_running(base_url: str | None = None) -> bool:
    """Check if Ollama server is running.

    ``base_url`` arrives from a query parameter, so it is guarded: a self-hosted
    Ollama is the point (``allow_private=True``), but ``file://`` and the cloud
    metadata address are not Ollama and are refused (CodeQL py/partial-ssrf).
    """
    try:
        probe_url = assert_safe_outbound_url(
            f"{base_url or 'http://localhost:11434'}/api/tags", allow_private=True
        )
    except ValueError as exc:
        # The caller's URL is deliberately NOT echoed: it would put attacker
        # text straight into the log (py/log-injection). The guard's own
        # message names the reason, which is what an operator needs.
        logger.warning("refusing to probe Ollama, unsafe base URL: %s", sanitize_log(exc))
        return False
    try:
        build_no_redirect_opener().open(probe_url, timeout=5)
        return True
    except Exception:
        return False


@ollama_router.get("/status", dependencies=[Depends(require_deployment_admin)])
async def check_ollama_status(baseUrl: str | None = Query(None)):
    """Check Ollama server status."""
    running = check_ollama_running(baseUrl)
    return {
        "success": True,
        "data": {"running": running, "baseUrl": baseUrl or "http://localhost:11434"},
    }


@ollama_router.get("/installed")
async def check_ollama_installed():
    """Check if Ollama is installed."""
    ollama_path = shutil.which("ollama")
    return {"success": True, "data": {"installed": ollama_path is not None}}


@ollama_router.post("/install", dependencies=[Depends(require_deployment_admin)])
async def install_ollama():
    """Provide instructions to install Ollama."""
    return {"success": True, "data": {"message": "Install Ollama from https://ollama.ai"}}


@ollama_router.get("/models", dependencies=[Depends(require_deployment_admin)])
async def list_ollama_models(baseUrl: str | None = Query(None)):
    """List available Ollama models."""
    from ..services.ollama_utils import fetch_ollama_models

    try:
        models = [m["name"] for m in await fetch_ollama_models(baseUrl)]
        return {"success": True, "data": models}
    except Exception:
        return {"success": True, "data": []}


@ollama_router.get("/embedding-models", dependencies=[Depends(require_deployment_admin)])
async def list_ollama_embedding_models(baseUrl: str | None = Query(None)):
    """List Ollama embedding models with installation status."""
    from ..services.ollama_utils import (
        OLLAMA_EMBEDDING_KEYWORDS,
        fetch_ollama_models,
        is_embedding_model,
    )

    # Get installed models from Ollama
    installed_models = set()
    try:
        for m in await fetch_ollama_models(baseUrl):
            name = m.get("name", "")
            installed_models.add(name)
            # Also add without :latest suffix
            if name.endswith(":latest"):
                installed_models.add(name.replace(":latest", ""))
    except Exception:
        pass

    # Filter to embedding-capable models (Ollama's base set plus "nomic")
    keywords = OLLAMA_EMBEDDING_KEYWORDS | {"nomic"}
    embedding_models = [
        {"name": name, "installed": True}
        for name in installed_models
        if is_embedding_model(name, keywords)
    ]

    return {"success": True, "data": {"embedding_models": embedding_models}}


class PullModelRequest(BaseModel):
    modelName: str
    baseUrl: str | None = None


@ollama_router.post("/pull", dependencies=[Depends(require_deployment_admin)])
async def pull_ollama_model(request: PullModelRequest):
    """Pull an Ollama model."""
    import json
    import urllib.request

    url = request.baseUrl or "http://localhost:11434"
    model_name = request.modelName

    try:
        # `url` comes from the request body: guard it before it becomes an
        # outbound request (CodeQL py/partial-ssrf). Permissive posture — a
        # self-hosted Ollama on a private address is the normal case.
        pull_url = assert_safe_outbound_url(f"{url}/api/pull", allow_private=True)
    except ValueError as exc:
        # Same reason as check_ollama_running: the URL is not echoed.
        logger.warning("refusing to pull from Ollama, unsafe base URL: %s", sanitize_log(exc))
        return {"success": False, "error": "Refusing to contact that Ollama URL"}

    try:
        # Use Ollama's pull API
        req_data = json.dumps({"name": model_name, "stream": False}).encode()
        req = urllib.request.Request(
            pull_url,
            data=req_data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # This is a blocking call - for large models consider background task
        response = build_no_redirect_opener().open(req, timeout=600)  # 10 min timeout
        result = json.loads(response.read().decode())

        # Check if pull was successful
        status = result.get("status", "")
        if "success" in status.lower() or status == "":
            return {"success": True, "data": {"status": "completed", "model": model_name}}
        else:
            return {"success": False, "error": f"Pull failed: {status}"}

    except urllib.error.URLError as e:
        logger.warning("failed to connect to Ollama at %s: %s", sanitize_log(url), sanitize_log(e))
        return {"success": False, "error": "Failed to connect to Ollama"}
    except Exception:
        logger.exception("failed to pull Ollama model %s", sanitize_log(model_name))
        return {"success": False, "error": "Failed to pull model"}


# ============================================
# Claude Code CLI Routes
# ============================================

claude_code_router = APIRouter()


@claude_code_router.get("/version")
async def check_claude_code_version():
    """Check Claude Code CLI version.

    Returns data directly (not wrapped in {success, data}) because
    the frontend api-client.ts adds that wrapper automatically.

    Uses shutil.which for fast PATH lookup, falling back to login shell
    only when the binary isn't on the non-login PATH.
    """
    claude_path = shutil.which("claude")

    # Fallback: try login shell in case PATH is set in .bashrc/.profile
    if not claude_path:
        try:
            result = subprocess.run(
                ["bash", "-l", "-c", "which claude"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                claude_path = result.stdout.strip()
        except Exception:
            pass

    if claude_path:
        try:
            result = subprocess.run(
                [claude_path, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return {
                    "installed": result.stdout.strip(),
                    "latest": "unknown",
                    "isOutdated": False,
                    "path": claude_path,
                }
        except Exception:
            pass

    # Claude not found — check if Node.js is available (needed for install)
    node_available = shutil.which("node") is not None

    return {
        "installed": None,
        "latest": "unknown",
        "isOutdated": False,
        "path": None,
        "nodeAvailable": node_available,
    }


@claude_code_router.post("/install", dependencies=[Depends(require_deployment_admin)])
async def install_claude_code():
    """Install Claude Code CLI, including Node.js via fnm if needed.

    Installation steps:
    1. Check if claude is already installed (via login shell)
    2. Check if node/npm is available (via login shell)
    3. If no Node.js → install fnm (Fast Node Manager) + Node.js LTS
       - fnm installs to ~/.local/share/fnm/ and adds PATH to ~/.bashrc
       - No sudo needed — fully userspace
    4. Install Claude Code CLI via npm
    5. Verify installation

    All commands use `bash -l -c` so login profile PATH changes are visible.
    """
    import logging

    log = logging.getLogger(__name__)

    steps_completed: list[str] = []

    def _run(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
        """Run a command inside a login shell.

        Takes an argument list (not a raw string) to prevent shell injection.
        Arguments are joined with shlex.quote() for safe shell execution.
        """
        safe_cmd = " ".join(shlex.quote(a) for a in args)
        return subprocess.run(
            ["bash", "-l", "-c", safe_cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    # Step 1: Check if claude is already installed
    try:
        result = _run(["claude", "--version"], timeout=10)
        if result.returncode == 0:
            return {
                "success": True,
                "data": {
                    "message": "Claude Code CLI is already installed",
                    "version": result.stdout.strip(),
                    "steps_completed": ["already-installed"],
                },
            }
    except Exception:
        pass

    # Step 2: Check if Node.js is available
    node_available = False
    try:
        result = _run(["node", "--version"], timeout=10)
        node_available = result.returncode == 0
        if node_available:
            steps_completed.append("node-present")
            log.info("Node.js already available: %s", sanitize_log(result.stdout.strip()))
    except Exception:
        pass

    # Step 3: Install fnm + Node.js LTS if not available
    if not node_available:
        log.info("Node.js not found — installing fnm + Node.js LTS")

        # 3a: Install fnm
        try:
            # Shell pipeline — cannot be split into an arg list.
            # Hardcoded URL, no user input, safe to pass as raw shell command.
            result = subprocess.run(
                ["bash", "-l", "-c", "curl -fsSL https://fnm.vercel.app/install | bash"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode != 0:
                return {
                    "success": False,
                    "error": f"Failed at step 'Install fnm': {result.stderr.strip()}",
                }
            steps_completed.append("fnm")
            log.info("fnm installed successfully")
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "fnm installation timed out (60s)"}
        except Exception:
            log.exception("failed to install fnm")
            return {"success": False, "error": "Failed at step 'Install fnm'"}

        # 3b: Install Node.js LTS via fnm
        try:
            result = _run(["fnm", "install", "--lts"], timeout=120)
            if result.returncode != 0:
                return {
                    "success": False,
                    "error": f"Failed at step 'Install Node.js': {result.stderr.strip()}",
                }
            steps_completed.append("node")
            log.info("Node.js LTS installed via fnm")
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Node.js installation timed out (120s)"}
        except Exception:
            log.exception("failed to install Node.js via fnm")
            return {"success": False, "error": "Failed at step 'Install Node.js'"}

        # 3c: Set fnm default so login shells pick it up
        try:
            _run(["fnm", "default", "lts-latest"], timeout=10)
        except Exception:
            pass  # Non-critical

        # Verify node is now available
        try:
            result = _run(["node", "--version"], timeout=10)
            if result.returncode != 0:
                return {
                    "success": False,
                    "error": "Node.js installed but not found in PATH after fnm setup",
                }
            log.info("Node.js verified: %s", sanitize_log(result.stdout.strip()))
        except Exception:
            log.exception("Node.js verification failed after install")
            return {
                "success": False,
                "error": "Node.js installed but verification failed",
            }

    # Step 4: Install Claude Code CLI
    try:
        log.info("Installing Claude Code CLI via npm...")
        result = _run(
            ["npm", "install", "-g", "@anthropic-ai/claude-code"],
            timeout=180,
        )
        if result.returncode != 0:
            return {
                "success": False,
                "error": f"Failed at step 'Install Claude Code': {result.stderr.strip()}",
            }
        steps_completed.append("claude-code")
        log.info("Claude Code CLI installed")
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "npm install timed out (180s)"}
    except Exception:
        log.exception("failed to install Claude Code CLI via npm")
        return {"success": False, "error": "Failed at step 'Install Claude Code'"}

    # Step 5: Verify installation
    version_str = "unknown"
    try:
        result = _run(["claude", "--version"], timeout=10)
        if result.returncode == 0:
            version_str = result.stdout.strip()
        else:
            return {
                "success": False,
                "error": f"Installation completed but verification failed: {result.stderr.strip()}",
            }
    except Exception:
        log.exception("Claude Code CLI verification failed after install")
        return {
            "success": False,
            "error": "Installation completed but verification failed",
        }

    return {
        "success": True,
        "data": {
            "message": "Claude Code CLI installed successfully",
            "version": version_str,
            "steps_completed": steps_completed,
        },
    }


# ============================================
# MCP Routes
# ============================================

mcp_router = APIRouter()

# Catalog of well-known MCP servers and the system binary they require.
# "requires_binary": None means only npx is needed.
_MCP_CATALOG = [
    {
        "id": "mcp-postgres",
        "name": "PostgreSQL",
        "description": "Query and explore PostgreSQL databases",
        "category": "database",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-postgres"],
        "requires_binary": "psql",
        "package": "@modelcontextprotocol/server-postgres",
    },
    {
        "id": "mcp-sqlite",
        "name": "SQLite",
        "description": "Query and explore SQLite databases",
        "category": "database",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sqlite"],
        "requires_binary": "sqlite3",
        "package": "@modelcontextprotocol/server-sqlite",
    },
    {
        "id": "mcp-mysql",
        "name": "MySQL",
        "description": "Query and explore MySQL/MariaDB databases",
        "category": "database",
        "type": "command",
        "command": "npx",
        "args": ["-y", "mcp-mysql-server"],
        "requires_binary": "mysql",
        "package": "mcp-mysql-server",
    },
    {
        "id": "mcp-puppeteer",
        "name": "Puppeteer (legacy)",
        "description": "Browser automation via Puppeteer (use Playwright instead)",
        "category": "browser",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-puppeteer"],
        "requires_binary": None,
        "package": "@modelcontextprotocol/server-puppeteer",
    },
    {
        "id": "mcp-playwright",
        "name": "Playwright",
        "description": "Cross-browser automation via Playwright",
        "category": "browser",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@playwright/mcp"],
        "requires_binary": None,
        "detect_binary": "playwright",
        "package": "@playwright/mcp",
    },
    {
        "id": "mcp-brave-search",
        "name": "Brave Search",
        "description": "Web and local search via Brave Search API",
        "category": "search",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-brave-search"],
        "requires_binary": None,
        "package": "@modelcontextprotocol/server-brave-search",
    },
    {
        "id": "mcp-docker",
        "name": "Docker",
        "description": "Manage Docker containers, images, and volumes",
        "category": "devops",
        "type": "command",
        "command": "docker",
        "args": ["mcp"],
        "requires_binary": "docker",
        "package": None,
    },
    {
        "id": "mcp-kubernetes",
        "name": "Kubernetes",
        "description": "Manage Kubernetes clusters and workloads",
        "category": "devops",
        "type": "command",
        "command": "npx",
        "args": ["-y", "mcp-server-kubernetes"],
        "requires_binary": "kubectl",
        "package": "mcp-server-kubernetes",
    },
    {
        "id": "mcp-aws",
        "name": "AWS",
        "description": "Interact with AWS services via CLI",
        "category": "devops",
        "type": "command",
        "command": "npx",
        "args": ["-y", "mcp-server-aws"],
        "requires_binary": "aws",
        "package": "mcp-server-aws",
    },
    {
        "id": "mcp-slack",
        "name": "Slack",
        "description": "Read and post Slack messages",
        "category": "communication",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-slack"],
        "requires_binary": None,
        "package": "@modelcontextprotocol/server-slack",
    },
    {
        "id": "mcp-redis",
        "name": "Redis",
        "description": "Interact with Redis key-value store",
        "category": "database",
        "type": "command",
        "command": "npx",
        "args": ["-y", "mcp-server-redis"],
        "requires_binary": "redis-cli",
        "package": "mcp-server-redis",
    },
    {
        "id": "mcp-google-maps",
        "name": "Google Maps",
        "description": "Geocoding, directions, and place search",
        "category": "search",
        "type": "command",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-google-maps"],
        "requires_binary": None,
        "package": "@modelcontextprotocol/server-google-maps",
    },
]


# Templates that overlap with built-in app features (skip in detect results)
_HIDDEN_TEMPLATE_IDS = {"mcp-puppeteer", "mcp-playwright"}


def _check_binary(binary: str) -> bool:
    """Check if a binary is available on PATH."""
    import shutil

    return shutil.which(binary) is not None


def _check_npm_package_installed(package: str) -> bool:
    """Check if an npm package is installed globally."""
    import shutil
    import subprocess

    if not shutil.which("npm"):
        return False
    try:
        result = subprocess.run(
            ["npm", "list", "-g", "--depth=0", package],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return result.returncode == 0 and package in result.stdout
    except Exception:
        return False


class McpServerConfig(BaseModel):
    id: str
    name: str
    type: str  # 'command' or 'http'
    command: str | None = None
    args: list[str] | None = None
    url: str | None = None
    headers: dict | None = None


class UnsafeProbeURLError(ValueError):
    """Raised when a health-probe URL points somewhere we refuse to fetch."""


def assert_safe_probe_url(url: str) -> str:
    """Return ``url`` if probing it cannot be turned into an SSRF tool.

    Thin adapter over the shared guard so the MCP health probe and every LLM
    provider probe enforce one rule. It keeps this name and
    ``UnsafeProbeURLError`` because ``check_mcp_health`` distinguishes "refused"
    from "unreachable" in its response, and callers/tests already import both.

    Permissive posture: MCP servers in this fleet normally run in-cluster or on
    the operator's own machine, so blocking RFC-1918 would break the feature's
    main use. What the shared guard adds over the copy this replaced is the
    IPv6 metadata address ``fd00:ec2::254``, which is neither link-local nor
    reserved and so used to be allowed through.
    """
    try:
        return assert_safe_outbound_url(url, allow_private=True)
    except ValueError as exc:
        raise UnsafeProbeURLError(str(exc)) from exc


@mcp_router.post("/health", dependencies=[Depends(require_deployment_admin)])
async def check_mcp_health(server: McpServerConfig):
    """Check health of an MCP server."""
    if server.type == "http" and server.url:
        import urllib.request

        try:
            probe_url = assert_safe_probe_url(server.url)
        except UnsafeProbeURLError as exc:
            # The specific reason goes to the log, not the response: it is a
            # curated message today, but a health probe is exactly the kind of
            # endpoint an attacker uses to map what the server can reach.
            logger.warning("refusing to probe %r: %s", sanitize_log(server.url), sanitize_log(exc))
            return {
                "success": True,
                "data": {
                    "serverId": server.id,
                    "status": "unknown",
                    "message": (
                        "Refusing to probe this URL: it must be http/https and "
                        "must not point at a link-local or reserved address."
                    ),
                },
            }
        try:
            req = urllib.request.Request(probe_url, method="HEAD")
            if server.headers:
                for key, value in server.headers.items():
                    req.add_header(key, value)
            urllib.request.urlopen(req, timeout=5)
            return {
                "success": True,
                "data": {"serverId": server.id, "status": "healthy", "message": "Server responded"},
            }
        except Exception:
            logger.warning(
                "MCP health probe failed for %r", sanitize_log(server.url), exc_info=True
            )
            return {
                "success": True,
                "data": {
                    "serverId": server.id,
                    "status": "unhealthy",
                    "message": "Health check failed",
                },
            }

    return {
        "success": True,
        "data": {
            "serverId": server.id,
            "status": "unknown",
            "message": "Cannot check command-based servers",
        },
    }


@mcp_router.post("/test-connection", dependencies=[Depends(require_deployment_admin)])
async def test_mcp_connection(server: McpServerConfig):
    """Test full MCP connection."""
    # TODO: Actually test MCP protocol
    return {
        "success": True,
        "data": {
            "serverId": server.id,
            "success": False,
            "message": "MCP testing not implemented",
            "tools": [],
        },
    }


@mcp_router.get("/detect", dependencies=[Depends(require_deployment_admin)])
async def detect_mcp_services():
    """Detect pre-installed services and CLIs that can be used as MCP servers."""
    import shutil

    has_npx = shutil.which("npx") is not None
    results = []

    for entry in _MCP_CATALOG:
        if entry["id"] in _HIDDEN_TEMPLATE_IDS:
            continue

        req = entry.get("requires_binary")
        detect_bin = entry.get("detect_binary")

        # Determine availability
        if req is not None:
            available = _check_binary(req)
            reason = f"{req} detected" if available else f"{req} not found"
        else:
            available = has_npx
            reason = "npx available" if has_npx else "npx not found"

        # Optionally check if there's a hint binary (not required, just nice to have)
        hint_installed = False
        if detect_bin:
            hint_installed = _check_binary(detect_bin)

        # Check if the npm package is already installed globally (only if npx-based)
        pkg = entry.get("package")
        npm_installed = False
        if pkg and available:
            npm_installed = _check_npm_package_installed(pkg)

        results.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "description": entry["description"],
                "category": entry["category"],
                "type": entry["type"],
                "command": entry["command"],
                "args": entry["args"],
                "available": available,
                "installed": npm_installed or hint_installed,
                "reason": reason,
            }
        )

    return {"success": True, "data": results}


# ============================================
# Updates Routes
# ============================================

updates_router = APIRouter()


@updates_router.get("/source/check")
async def check_source_update():
    """Check for PFactory source updates."""
    return {
        "success": True,
        "data": {"updateAvailable": False, "currentVersion": "1.0.0", "latestVersion": "1.0.0"},
    }


@updates_router.post("/source/download", dependencies=[Depends(require_deployment_admin)])
async def download_source_update():
    """
    Download PFactory source update via git pull.

    This endpoint updates the PFactory application source code by performing
    a git pull from the configured remote repository.

    Returns:
        dict: Response with success status and update details

    Raises:
        Returns error response if:
        - Not a git repository
        - Has uncommitted changes (warns user)
        - Git operations fail
        - No remote configured
    """
    try:
        # Get PFactory source directory (project root)
        # From git.py: __file__.parent = routes/, .parent.parent = server/,
        # .parent.parent.parent = web-server/, .parent.parent.parent.parent = apps/,
        # .parent.parent.parent.parent.parent = PFactory/ (project root)
        source_dir = Path(__file__).parent.parent.parent.parent.parent
        source_path = str(source_dir.resolve())

        # Check if it's a git repository
        git_dir = source_dir / ".git"
        if not git_dir.exists():
            return {"success": False, "error": "PFactory source directory is not a git repository"}

        # Check for uncommitted changes
        status_result = run_git_command(["status", "--porcelain"], source_path)
        if not status_result["success"]:
            logger.warning(
                "git status failed for %s: %s",
                sanitize_log(source_path),
                sanitize_log(status_result.get("error")),
            )
            return {"success": False, "error": "Failed to check git status"}

        has_changes = bool(status_result.get("output", "").strip())

        # Check current branch
        branch_result = run_git_command(["branch", "--show-current"], source_path)
        if not branch_result["success"]:
            logger.warning(
                "git branch --show-current failed for %s: %s",
                sanitize_log(source_path),
                sanitize_log(branch_result.get("error")),
            )
            return {"success": False, "error": "Failed to get current branch"}

        current_branch = branch_result.get("output", "unknown").strip()

        # Check if remote exists
        remote_result = run_git_command(["remote", "-v"], source_path)
        if not remote_result["success"] or not remote_result.get("output", "").strip():
            return {"success": False, "error": "No git remote configured. Cannot update source."}

        # Fetch updates from remote
        fetch_result = run_git_command(["fetch", "origin"], source_path)
        if not fetch_result["success"]:
            logger.warning(
                "git fetch origin failed for %s: %s",
                sanitize_log(source_path),
                sanitize_log(fetch_result.get("error")),
            )
            return {"success": False, "error": "Failed to fetch updates"}

        # Check if updates are available
        # Compare local HEAD with remote branch
        ahead_behind_result = run_git_command(
            ["rev-list", "--left-right", "--count", f"HEAD...origin/{current_branch}"], source_path
        )

        updates_available = False
        commits_behind = 0

        if ahead_behind_result["success"]:
            output = ahead_behind_result.get("output", "").strip()
            if output:
                parts = output.split()
                if len(parts) >= 2:
                    commits_behind = int(parts[1])
                    updates_available = commits_behind > 0

        # If no updates available, return early
        if not updates_available:
            return {
                "success": True,
                "message": "PFactory is already up to date",
                "data": {
                    "updated": False,
                    "currentBranch": current_branch,
                    "hasUncommittedChanges": has_changes,
                    "commitsBehind": 0,
                },
            }

        # Warn if there are uncommitted changes
        if has_changes:
            return {
                "success": False,
                "error": "Cannot update: You have uncommitted changes. Please commit or stash them first.",
                "data": {
                    "hasUncommittedChanges": True,
                    "currentBranch": current_branch,
                    "commitsBehind": commits_behind,
                },
            }

        # Perform git pull
        pull_result = run_git_command(["pull", "origin", current_branch], source_path)
        if not pull_result["success"]:
            logger.warning(
                "git pull origin %s failed for %s: %s",
                sanitize_log(current_branch),
                sanitize_log(source_path),
                sanitize_log(pull_result.get("error")),
            )
            return {"success": False, "error": "Failed to pull updates"}

        # Get updated commit info
        commit_result = run_git_command(["rev-parse", "--short", "HEAD"], source_path)
        new_commit = (
            commit_result.get("output", "unknown").strip()
            if commit_result["success"]
            else "unknown"
        )

        return {
            "success": True,
            "message": f"PFactory updated successfully to commit {new_commit}",
            "data": {
                "updated": True,
                "currentBranch": current_branch,
                "newCommit": new_commit,
                "commitsPulled": commits_behind,
                "pullOutput": pull_result.get("output", ""),
            },
        }

    except Exception:
        logger.exception("failed to update PFactory source")
        return {"success": False, "error": "Failed to update PFactory source"}


@updates_router.get("/source/version")
async def get_source_version():
    """Get current PFactory source version."""
    return {"success": True, "data": {"version": "1.0.0"}}


# ============================================
# Release Routes
# Project-specific at /api/projects/{projectId}/releases
# ============================================

releases_router = APIRouter()


@releases_router.get(
    "/versions",
    dependencies=[Depends(require_camel_project_access("viewer"))],
)
async def get_releaseable_versions(projectId: str):
    """Get versions that can be released."""
    return {"success": True, "data": []}


# ============================================
# Project-specific Git Operations
# ============================================

project_router = APIRouter()


class SquashCommitsRequest(BaseModel):
    """Request model for squashing commits."""

    count: int = Field(..., ge=2, description="Number of commits to squash (minimum 2)")
    message: str | None = Field(None, description="Custom commit message for the squashed commit")


@project_router.post(
    "/{projectId}/git/squash",
    dependencies=[Depends(require_camel_project_access("member"))],
)
async def squash_commits(projectId: str, request: SquashCommitsRequest):
    """Squash multiple commits into a single commit.

    This endpoint uses git reset --soft to safely squash commits without
    requiring interactive rebase. This approach:
    - Resets the branch pointer back N commits
    - Keeps all changes staged
    - Creates a new commit with all the squashed changes

    Args:
        projectId: Project ID
        request: Squash request with commit count and optional message

    Returns:
        Success response with confirmation message

    Raises:
        HTTPException: If project not found or git operations fail
    """
    # Load projects to get project path
    try:
        project = load_projects().get(projectId)
        if not project:
            raise HTTPException(status_code=404, detail=f"Project {projectId} not found")

        project_path = project.get("path")
        if not project_path:
            raise HTTPException(status_code=404, detail=f"Project path not found for {projectId}")

    except HTTPException:
        raise
    except Exception:
        logger.exception("failed to load project %s for commit squash", sanitize_log(projectId))
        return {"success": False, "error": "Failed to load project"}

    # Validate commit count
    count = request.count
    if count < 2:
        return {"success": False, "error": "Must squash at least 2 commits"}

    # Check if repository has enough commits
    commit_count_result = run_git_command(["rev-list", "--count", "HEAD"], project_path)

    if not commit_count_result["success"]:
        return {"success": False, "error": "Failed to count commits"}

    try:
        total_commits = int(commit_count_result["output"])
        if total_commits < count:
            return {
                "success": False,
                "error": f"Repository only has {total_commits} commit(s), cannot squash {count}",
            }
    except ValueError:
        return {"success": False, "error": "Invalid commit count"}

    # Get the current branch name
    branch_result = run_git_command(["branch", "--show-current"], project_path)
    if not branch_result["success"]:
        return {"success": False, "error": "Failed to get current branch"}

    current_branch = branch_result["output"]

    # Check for uncommitted changes
    status_result = run_git_command(["status", "--porcelain"], project_path)
    if status_result["success"] and status_result["output"].strip():
        return {
            "success": False,
            "error": "Cannot squash with uncommitted changes. Please commit or stash your changes first.",
        }

    # Get the commit message of the oldest commit to be squashed (for default message)
    oldest_commit_msg_result = run_git_command(
        ["log", f"HEAD~{count - 1}", "-1", "--format=%s"], project_path
    )

    # Get the commit message of the newest commit
    newest_commit_msg_result = run_git_command(["log", "HEAD", "-1", "--format=%s"], project_path)

    # Determine the commit message
    if request.message:
        commit_message = request.message.strip()
    else:
        # Default message: combine first and last commit messages
        oldest_msg = (
            oldest_commit_msg_result.get("output", "").strip()
            if oldest_commit_msg_result["success"]
            else ""
        )
        newest_msg = (
            newest_commit_msg_result.get("output", "").strip()
            if newest_commit_msg_result["success"]
            else ""
        )

        if oldest_msg and newest_msg and oldest_msg != newest_msg:
            commit_message = f"{oldest_msg} ... {newest_msg}"
        elif newest_msg:
            commit_message = newest_msg
        elif oldest_msg:
            commit_message = oldest_msg
        else:
            commit_message = f"Squashed {count} commits"

    # Step 1: Reset soft to HEAD~<count> (keeps changes staged)
    reset_result = run_git_command(["reset", "--soft", f"HEAD~{count}"], project_path)

    if not reset_result["success"]:
        logger.warning(
            "git reset --soft failed for %s: %s",
            sanitize_log(project_path),
            sanitize_log(reset_result.get("error")),
        )
        return {"success": False, "error": "Failed to reset commits"}

    # Step 2: Create new commit with all the squashed changes
    commit_result = run_git_command(["commit", "-m", commit_message], project_path)

    if not commit_result["success"]:
        # Try to recover by resetting back
        run_git_command(["reset", "ORIG_HEAD"], project_path)
        logger.warning(
            "git commit failed during squash for %s: %s",
            sanitize_log(project_path),
            sanitize_log(commit_result.get("error")),
        )
        return {"success": False, "error": "Failed to create squashed commit"}

    return {
        "success": True,
        "message": f"Successfully squashed {count} commits on branch '{current_branch}'",
        "commitMessage": commit_message,
    }


class CreateWorktreeRequest(BaseModel):
    """Request model for creating a git worktree."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Worktree name (used for directory and branch)",
    )
    baseBranch: str | None = Field(
        None, description="Base branch to create worktree from (defaults to current branch)"
    )
    createBranch: bool = Field(True, description="Whether to create a new branch for the worktree")


@project_router.post(
    "/{projectId}/git/worktree",
    dependencies=[Depends(require_camel_project_access("member"))],
)
async def create_worktree(projectId: str, request: CreateWorktreeRequest):
    """Create a git worktree for parallel task work.

    Git worktrees allow you to check out multiple branches simultaneously in different
    directories. This is useful for working on multiple features/tasks in parallel without
    switching branches in your main repository.

    The worktree will be created in:
    - Path: .pfactory/worktrees/tasks/{name}
    - Branch: pfactory/tasks/{name} (if createBranch is true)

    Args:
        projectId: Project ID
        request: Worktree creation request with name and options

    Returns:
        Success response with worktree path and branch information

    Raises:
        HTTPException: If project not found or git operations fail
    """
    import re

    # Load projects to get project path
    try:
        project = load_projects().get(projectId)
        if not project:
            raise HTTPException(status_code=404, detail=f"Project {projectId} not found")

        project_path = project.get("path")
        if not project_path:
            raise HTTPException(status_code=404, detail=f"Project path not found for {projectId}")

    except HTTPException:
        raise
    except Exception:
        logger.exception("failed to load project %s for worktree creation", sanitize_log(projectId))
        return {"success": False, "error": "Failed to load project"}

    # Validate worktree name (alphanumeric, dashes, underscores only)
    name = request.name.strip()
    if not name:
        return {"success": False, "error": "Worktree name cannot be empty"}

    if not re.match(r"^[a-zA-Z0-9_-]+$", name):
        return {
            "success": False,
            "error": "Worktree name must contain only letters, numbers, dashes, and underscores",
        }

    # #335: barrier the worktree name before it is joined into a filesystem path
    # (dominates worktree_path / worktree_branch below). The regex above already
    # guarantees a safe single component, so a legitimate name passes unchanged.
    try:
        name = safe_spec_component(name, field="worktree_name")
    except ValueError:
        return {"success": False, "error": "Invalid worktree name"}

    # Determine base branch
    if request.baseBranch:
        base_branch = request.baseBranch.strip()
        # Verify base branch exists
        branch_check = run_git_command(["rev-parse", "--verify", base_branch], project_path)
        if not branch_check["success"]:
            return {"success": False, "error": f"Base branch '{base_branch}' does not exist"}
    else:
        # Use current branch as base
        current_branch_result = run_git_command(["branch", "--show-current"], project_path)
        if not current_branch_result["success"]:
            return {"success": False, "error": "Failed to get current branch"}
        base_branch = current_branch_result["output"]

    # Create worktree path: .pfactory/worktrees/tasks/{name}
    worktrees_base = Path(project_path) / ".pfactory" / "worktrees" / "tasks"
    worktree_path = worktrees_base / name

    # Check if worktree path already exists
    if worktree_path.exists():
        return {"success": False, "error": f"Worktree path already exists: {worktree_path}"}

    # Create parent directories
    try:
        worktrees_base.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.exception("failed to create worktree directory %s", sanitize_log(worktrees_base))
        return {"success": False, "error": "Failed to create worktree directory"}

    # Build git worktree add command
    worktree_branch = f"pfactory/tasks/{name}" if request.createBranch else None

    if request.createBranch:
        # Check if branch already exists
        branch_exists_check = run_git_command(
            ["rev-parse", "--verify", worktree_branch], project_path
        )
        if branch_exists_check["success"]:
            return {
                "success": False,
                "error": f"Branch '{worktree_branch}' already exists. Use a different worktree name or set createBranch to false.",
            }

        # Create worktree with new branch
        # git worktree add <path> -b <new-branch> <base-branch>
        worktree_result = run_git_command(
            ["worktree", "add", str(worktree_path), "-b", worktree_branch, base_branch],
            project_path,
        )
    else:
        # Create worktree without new branch (checkout existing base branch)
        # git worktree add <path> <base-branch>
        worktree_result = run_git_command(
            ["worktree", "add", str(worktree_path), base_branch], project_path
        )

    if not worktree_result["success"]:
        # Clean up directory if it was created
        try:
            if worktree_path.exists():
                import shutil

                shutil.rmtree(worktree_path)
        except Exception:
            pass

        logger.warning(
            "git worktree add failed for %s: %s",
            sanitize_log(project_path),
            sanitize_log(worktree_result.get("error")),
        )
        return {"success": False, "error": "Failed to create worktree"}

    return {
        "success": True,
        "message": f"Worktree '{name}' created successfully",
        "worktreePath": str(worktree_path),
        "branch": worktree_branch if request.createBranch else base_branch,
        "baseBranch": base_branch,
    }


class PreflightRequest(BaseModel):
    version: str


@releases_router.post(
    "/preflight",
    dependencies=[Depends(require_camel_project_access("viewer"))],
)
async def run_release_preflight(projectId: str, request: PreflightRequest):
    """Run preflight checks for a release."""
    return {"success": True, "data": {"passed": True, "checks": []}}


class CreateReleaseRequest(BaseModel):
    projectId: str
    version: str
    releaseNotes: str
    platform: str = "github"


@releases_router.post(
    "",
    dependencies=[Depends(require_camel_project_access("member"))],
)
async def create_release(projectId: str, request: CreateReleaseRequest):
    """Create a release using GitHub (gh) CLI.

    This endpoint creates a release on GitHub by:
    1. Validating the project exists
    2. Getting the project path
    3. Validating the version and release notes
    4. Executing the gh CLI command
    5. Creating the release with the specified version and notes

    Args:
        projectId: Project ID
        request: Release request with version, notes, and platform

    Returns:
        Success response with confirmation message and release details

    Raises:
        HTTPException: If project not found or CLI command fails
    """
    # Validate platform
    platform = request.platform.lower()
    if platform != "github":
        return {
            "success": False,
            "error": f"Invalid platform '{request.platform}'. Must be 'github'",
        }

    # Validate version
    version = request.version.strip() if request.version else ""
    if not version:
        return {"success": False, "error": "Version cannot be empty"}

    # Validate release notes
    release_notes = request.releaseNotes.strip() if request.releaseNotes else ""
    if not release_notes:
        return {"success": False, "error": "Release notes cannot be empty"}

    # Load projects to get project path
    try:
        project = load_projects().get(projectId)
        if not project:
            raise HTTPException(status_code=404, detail=f"Project {projectId} not found")

        project_path = project.get("path")
        if not project_path:
            raise HTTPException(status_code=404, detail=f"Project path not found for {projectId}")

    except HTTPException:
        raise
    except Exception:
        logger.exception("failed to load project %s for release creation", sanitize_log(projectId))
        return {"success": False, "error": "Failed to load project"}

    # Ensure version starts with 'v' if not already present (conventional)
    if not version.startswith("v"):
        version_tag = f"v{version}"
    else:
        version_tag = version

    # Create release
    try:
        # GitHub: gh release create <tag> --notes <notes>
        result = run_gh_command(
            ["release", "create", version_tag, "--notes", release_notes], project_path
        )

        if not result["success"]:
            logger.warning(
                "gh release create failed for %s: %s",
                sanitize_log(project_path),
                sanitize_log(result.get("error")),
            )
            return {"success": False, "error": "Failed to create GitHub release"}

        return {
            "success": True,
            "message": f"Successfully created GitHub release {version_tag}",
            "version": version_tag,
            "platform": "github",
            "output": result.get("output", ""),
        }

    except Exception:
        logger.exception(
            "failed to create GitHub release %s for %s",
            sanitize_log(version_tag),
            sanitize_log(project_path),
        )
        return {"success": False, "error": "Failed to create GitHub release"}
