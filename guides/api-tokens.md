# Personal API tokens (for MCP / programmatic access)

> Issue #93. Lets a logged-in (OIDC/SSO) user mint a GitHub-PAT-style token
> from **Settings → API Tokens** and use it as a `Bearer` token against the
> REST API, the MCP server, and the `/handover` skill — retiring the shared,
> deployment-level `APP_API_TOKEN` stopgap.

## Why

The deployed portal authenticates **users** via Keycloak/OIDC (no static
token). Programmatic clients — the MCP server and the `/handover` skill — need
a **Bearer token**. Before this, that meant the shared `APP_API_TOKEN` (a full-
API secret handed to every client) or a short-lived OIDC JWT. A **per-user
token** is attributable, individually revocable, and scope-limited.

## Mint a token

1. Open **Settings → API Tokens** in the portal.
2. Enter your **Organization ID** (UUID). A multi-org picker lands with Epic #35.
3. Click **Mint key**, give it a name (e.g. `laptop-ada`), pick **scopes**, and
   optionally an expiry (max 365 days).
4. **Copy the `acw_…` value immediately** — it is shown exactly once. The
   backend stores only a SHA-256 hash plus an 8-char preview; lose it and you
   must revoke + mint a new one.

### Scopes

| Scope          | Grants                                                            |
| -------------- | ---------------------------------------------------------------- |
| `api`          | **Full REST API** access — `GET/POST /api/*` (like a GitHub PAT) |
| `mcp:read`     | MCP read-only tools (list / status / logs)                       |
| `project:write`| Create new projects                                              |
| `task:write`   | Start / stop / recover / approve tasks                           |
| `task:merge`   | Create PRs + merge worktrees (high blast radius)                 |

A single token may carry several scopes. To use **one** token for both the REST
API *and* the MCP control plane, mint it with `api` **plus** the `mcp:*` scopes
you need.

> **Scope isolation:** the REST surface (`/api/*`) requires the `api` scope.
> A token minted only for MCP (e.g. `mcp:read`) will **not** unlock `/api/*` —
> that separation is deliberate. Grant `api` explicitly when you want REST
> access.

## Use the token

### REST API

```bash
curl -H "Authorization: Bearer acw_your_token" \
  https://your-deployment/api/projects        # → 200
```

The middleware resolves the token to its owner, so the request runs as **you**
(your user id, role, and org), and the token's `last_used_at` is updated.

### MCP server / `.mcp.json`

Point the MCP client's token file at your minted token instead of the shared
admin token:

- Set `$PFACTORY_MCP_KEY`, **or** drop the raw `acw_…` value in
  `~/.pfactory/.mcp-key`.
- The stdio MCP proxy and `/handover` skill pick it up automatically.

Mint that key with the scopes the handover needs — typically `api` (so the
skill can drive `/api/*`) plus `task:write` / `task:merge` for the MCP control
plane. Such a key is **not** a deployment administrator, even when its owner is.
Automation that needs the routes under [Deployment
administrators](#deployment-administrators) needs a new key with the `admin`
scope.

## Revoke

**Settings → API Tokens → trash icon.** Any laptop or shell using that key
loses access immediately (revocation deletes the row).

## Deployment administrators

These need a deployment administrator. Everyone else is refused:

- deployment settings and stored secrets;
- installs, logins and pulls on the host, and the host's GitHub account (user,
  organisations, repositories, device login);
- terminals, "open in IDE or terminal", and typing in the live agent console;
- registering or repointing a project to a **local path** (a `gitUrl` that is a
  path or `file://` counts as one). A remote git URL stays open to members;
- scanning, discovering or `git init` in a host folder outside every project;
- looking for tools and accounts on the host (local model, CLI, MCP and IDE
  detection, CLI account status, auth status);
- completion events (`/api/contract-events`), server logs, cross-project search.

| Caller | Administrator when |
|---|---|
| Shared `APP_API_TOKEN` | `LEGACY_SHARED_TOKEN_FULL_ACCESS` is on (the default) |
| Local user | the user's `role` is `admin` |
| OIDC user | admin or owner of the OIDC default organization |
| `acw_` key of such a user | the key itself has the `admin` scope (`task:merge` does not count) |
| Auth switched off | always |

For SSO, map a group to `admin` before you upgrade, for example
`APP_OIDC_GROUP_TO_ROLE='{"pfactory-admin": "admin"}'` (chart value
`oidc.groupToRole`). The role is read from the default organization
(`APP_OIDC_DEFAULT_ORG_SLUG`) and refreshed at each login.

Registration (`POST /api/auth/register`) needs the shared token:

```bash
curl -X POST http://localhost:3114/api/auth/register \
  -H "Authorization: Bearer $APP_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"email": "a@example.com", "name": "A", "password": "<password>"}'
```

A personal `acw_` key works only in the organization it was made for. To change
members, roles or organizations, revoke a key, erase a user or read the audit
log, the key also needs the `admin` scope. Routes that name no organization
(create an organization, revoke a key, erase a user) need a key made for the
default organization. Browser sessions are not affected.

During a request the server does not follow a symbolic link out of a project,
its task folder or its clone, for reading or writing. Subprocesses (git, agent
runs) and background work started outside a request are not covered.

A registered user is not an administrator. An OIDC user is judged by the default
organization even when OIDC is later switched off. Nobody can create or rename an
organization to the default organization's slug.

Repositories are cloned with `core.symlinks=false`: a symbolic link in a
repository becomes a small text file, so it cannot point at a file on the host.
Links already present in clones made before the upgrade stay until removed.

**Not covered:**

- A project member who may start agent runs can still have code run as the
  server user, and that code can read every secret. Closing this needs a
  separate sandbox.
- A member's git URL project is cloned with the host's git credential and SSH
  keys, so it can reach any repository those can see.
- An `acw_` key of any scope can still list and change its owner's stored git and
  target credentials, LLM endpoints, docs targets and mail accounts.

Give accounts only to people you trust with the host.

AIFactory and TFactory post completion events with the shared token. An `acw_`
key used for that needs an administrator owner and the `admin` scope.

### Before upgrading

Check automation first. An `acw_` key without an owner no longer counts. A key of
a non-administrator, or without the `admin` scope, is refused. Keys that only
have `task:merge` must be replaced with a new key.

### After upgrading from a release without this check

Anyone could register and read the stored secrets. Do this in order:

1. First, at one time: set a new shared token (`APP_API_TOKEN`) **and** a new
   JWT secret (`APP_JWT_SECRET`), restart **once**, and revoke every `acw_` key
   created before the upgrade (a new token and secret do not end them). This
   ends stolen shared tokens, keys, sessions, refresh tokens and open terminals.
2. Deactivate accounts you do not know. Check known ones too: an account
   registered in advance under an administrator's email address is taken over by
   that person at their first SSO login, API keys included. Check who owns and
   administers the default organization.
3. Look through projects, settings, profiles, base URLs, env files, terminal
   sessions and the host account for changes, and undo them. Look for symbolic
   links in old clones and task folders, and in **every project registered from
   a local path**: `find <workspace root> <~/.pfactory/workspaces> <each local
   project path> -type l`.
4. Change the KMS root key, if you want to, **before** you enter other secrets
   again. From `apps/web-server`, with the server's environment (`DATABASE_URL`
   must be set):

   ```bash
   KMS_FERNET_KEY_NEW=<new key> \
     python -m server.crypto rotate-root --new-kms-key-id <label>
   ```

   Then set `KMS_FERNET_KEY` to the new key, retire the old one and restart.
   Cloud backends use `AWS_KMS_KEY_ID_NEW`, `VAULT_TRANSIT_KEY_NEW`,
   `AZURE_KEYVAULT_KEY_NEW` or `GCP_KMS_KEY_NAME_NEW`.

   This command only re-wraps the `kms_data_keys` table. Stored git and target
   credentials, mail accounts, LLM endpoint keys, docs target tokens and the
   secrets in `claude-profiles.json`, `api-profiles.json` and `settings.json` are
   sealed directly
   under the root key and are **not** re-wrapped: under a new key the secrets
   in those files read as empty and those database rows fail to load. Delete them
   before you switch the key, and enter them again after.
5. Only then replace the other secrets the settings and environment hold:
   - model provider API keys, API profile tokens and LLM endpoint keys;
   - Claude, Codex and Gemini logins and OAuth tokens;
   - the GitHub token, stored git credentials and SSH keys;
   - mail client secrets (Microsoft and Google);
   - the OIDC client secret;
   - `CFACTORY_READ_KEY`, `PFACTORY_MCP_SECRET` and any other service token,
     and any other credential in the server's env files.

## Retiring `APP_API_TOKEN`

Once clients authenticate with per-user `acw_` tokens, the shared
deployment-level `APP_API_TOKEN` can be removed from the environment. It remains
supported as a legacy fallback for backward compatibility, but it is no longer
required for MCP / handover access.

Before you remove it, make sure someone else is a deployment administrator (see
above), or nobody can change settings. Removing it (or switching
`LEGACY_SHARED_TOKEN_FULL_ACCESS` off) also closes local registration, for
administrators too; SSO still creates accounts.

## Implementation notes

- Mint / list / revoke: `apps/web-server/server/routes/api_keys.py`
  (`POST/GET/DELETE /api/keys`).
- REST acceptance: `TokenAuthMiddleware` in `apps/web-server/server/auth.py`
  (`_try_authenticate_personal_key`, gated on the `api` scope; hashes match the
  mint route; expired or revoked keys are rejected).
- UI: `apps/frontend-web/src/components/settings/sections/McpApiKeysSettings.tsx`.
