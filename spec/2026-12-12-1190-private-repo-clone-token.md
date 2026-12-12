---
status: approved
issue: 1190
intent: intent/2026-12-12-1190-private-repo-clone-token.md
---

# Spec: onboard a private GitHub repo without a stored credential

## Design

In `apps/web-server/server/routes/projects.py`, where clone mode resolves `credential` (about line 668): keep `gitCredentialId` first; otherwise call a new module-level helper `_pod_github_credential(git_url) -> tuple[str, str] | None`:

- `urllib.parse.urlsplit(git_url)`; return `None` unless `scheme == "https"`, `hostname` (lower-cased) is exactly `github.com`, there is no port and no userinfo (`username is None and password is None`).
- `token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")`; return `("x-access-token", token)` if set, else `None`.

The tuple goes to the existing `clone_or_update(credential=...)`, which injects only the username into the URL, feeds the token through GIT_ASKPASS from a 0600 file and strips the username from `origin` afterwards. This is the pattern TFactory's spec-ingest clone already uses (`routes/specs.py`, `x-access-token` with `GITHUB_TOKEN`/`GH_TOKEN`), here narrowed to github.com.

## Alternatives rejected

- Porting AIFactory's GitHub App org-token service: production runs without the per-org installation map, so it would mint nothing more than the PAT; revisit when a second org needs isolation.
- `--git-credential-id` on the CLI only: needs a stored PAT per portal and does not fix the portal or MCP path.

## Risks

- Any signed-in user who can register a project can clone a private repo the pod token can read, as in AIFactory today. Registration already requires the project-create permission and the repo-claim checks.
- An unset token keeps today's behaviour (public repos clone, private ones fail with the same error).

## Verification

- O1: route test with `gitUrl="https://github.com/o/r.git"`, no credential id and `GITHUB_TOKEN` set: the fake `clone_or_update` receives `("x-access-token", token)`; the same with only `GH_TOKEN`.
- O2: helper table test: `http://github.com/...`, `https://gitlab.com/...`, `https://github.com.evil.test/...`, `https://github.com:8443/...`, `https://u@github.com/...`, `git@github.com:o/r.git` give `None`; an explicit `gitCredentialId` still passes the stored credential; no token set gives `None`.
