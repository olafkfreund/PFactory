---
status: draft
issue: 1190
spec: spec/2026-12-12-1190-private-repo-clone-token.md
coders:
  1: agy # owner rule (2026-12-10): Codex and agy implement, Claude manages
tiers:
  1: "heavy — routes a secret (the pod GitHub token) to git"
reviewers:
  - codex (plan) # agent-team: default plan reviewer; the step is heavy
  - codex (diff) # a provider other than the implementer (agy)
files:
  - apps/web-server/server/routes/projects.py
  - tests/test_project_clone_pod_token.py
  - plan/2026-12-12-1190-private-repo-clone-token.md
dependencies: []
---

# Plan: onboard a private GitHub repo without a stored credential

PFactory, branch `fix/1190-private-repo-clone-token` off `dev`. The PR says `Closes #1190` and `Refs olafkfreund/Factory#3890`.

## Decisions carried from the spec

- `apps/web-server/server/routes/projects.py`, clone mode (about line 668, `credential: tuple[str, str] | None = None` / `if project.gitCredentialId:`): add `else: credential = _pod_github_credential(project.gitUrl)`.
- New module-level `_pod_github_credential(git_url: str) -> tuple[str, str] | None`: `parts = urllib.parse.urlsplit(git_url)`; return `None` unless `parts.scheme == "https"`, `(parts.hostname or "").lower() == "github.com"`, `parts.port is None`, `parts.username is None and parts.password is None` (catch `ValueError` from `.port` and return `None`). Then `token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")`; return `("x-access-token", token) if token else None`. One-line docstring naming Factory#3890.
- Nothing else changes: `clone_or_update` already keeps the token out of argv, env and `.git/config`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A github.com HTTPS clone with no credential id uses the pod token | test_create_project_uses_pod_token (GITHUB_TOKEN and GH_TOKEN cases) | pre-merge |
| O2 The token goes nowhere else and a stored credential still wins | test_pod_credential_refuses_other_urls (table) and test_stored_credential_wins | pre-merge |

## Steps

1. Apply the decisions in `apps/web-server/server/routes/projects.py`. New `tests/test_project_clone_pod_token.py`, modelled on `test_add_project_persists_cloned_from` in `tests/test_auto_fix_pull_on_poll.py` (monkeypatch `server.routes.projects.load_projects`, `save_projects` and `clone_or_update` with a fake that records its kwargs and returns a `tmp_path` dir; call `create_project(ProjectCreate(gitUrl=...))` — check the real call signature of `create_project` in this repo and pass whatever request/db arguments that test passes). Use `monkeypatch.setenv`/`delenv` for `GITHUB_TOKEN` and `GH_TOKEN`.
   - `test_create_project_uses_pod_token`: parametrised over the two env names; the fake receives `credential == ("x-access-token", "tok")`.
   - `test_pod_credential_refuses_other_urls`: `_pod_github_credential` returns `None` for `http://github.com/o/r.git`, `https://gitlab.com/o/r.git`, `https://github.com.evil.test/o/r.git`, `https://github.com:8443/o/r.git`, `https://u@github.com/o/r.git`, `git@github.com:o/r.git`, and when neither env var is set; `https://GitHub.com/o/r` returns the tuple.
   - `test_stored_credential_wins`: monkeypatch `_resolve_git_credential` to return `("user", "stored")`, pass `gitCredentialId`, env token set; the fake receives `("user", "stored")`.
   → verify by:
   ```bash
   cd apps/web-server && /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/pytest ../../tests/test_project_clone_pod_token.py ../../tests/test_auto_fix_pull_on_poll.py ../../tests/test_git_credentials.py -q
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff check apps/web-server/server/routes/projects.py tests/test_project_clone_pod_token.py
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff format --check apps/web-server/server/routes/projects.py tests/test_project_clone_pod_token.py
   ```
   (If the tests run from the repo root in this repo's CI, use that instead; check `pytest.ini`/`pyproject.toml` and the CI workflow for the working directory and `PYTHONPATH`.)
   Red run: `test_create_project_uses_pod_token` fails before the change (credential is `None`).
   Deps: none
   Traps:
   - Run from the worktree; it has no venv, use the main checkout's venv.
   - Never print or log the token; tests use the dummy value `tok`.
   - The local pre-commit hook may fail on a stale mcp in the venv; the manager commits with `--no-verify` and CI gates.
   - Never stage, commit or push; the manager does.

## Post-merge

1. After the next PFactory deploy: `factory project add pfactory <a private olafkfreund repo>` clones (owner check, Factory#3890).

## Tests

The commands under step 1, all green.

## Rollback

Revert the merge commit.

## Deviations

None yet.

## Evidence

## Review triage
