---
status: approved
issue: 1190
author: olafkfreund
---

# Intent: onboard a private GitHub repo without a stored credential

## Problem

`factory project add pfactory <private repo>` fails with `Clone failed: git clone failed (exit 128)` (Factory#3890). The project route (`apps/web-server/server/routes/projects.py`) clones with a credential only when the caller passes `gitCredentialId`, and the factory CLI cannot pass one. AIFactory onboards the same repo with the pod's GitHub token. This pod already receives `GITHUB_TOKEN` from `factory-secrets`, but the clone never uses it.

## Proposed outcome

- **O1.** Adding a project by `https://github.com/<owner>/<repo>` with no `gitCredentialId` clones with the pod's `GITHUB_TOKEN` (or `GH_TOKEN`) through the existing GIT_ASKPASS credential path.
- **O2.** The pod token is never sent to any other host, scheme or URL form, and an explicit `gitCredentialId` still wins.

## Affected users and systems

PFactory project registration (portal, CLI `factory project add`, MCP `project_create`).

## Constraints

- No new secret; the token stays out of argv, logs and `.git/config` (the existing `clone_or_update(credential=...)` path already guarantees that).
- Same trust model as AIFactory today (single installation / PAT, no per-org GitHub App map in production).

## Open questions

None.
