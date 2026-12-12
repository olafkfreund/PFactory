---
status: approved
issue: 1196
author: olafkfreund
---

# Intent: the local refresh route does not serve SSO-linked accounts

## Problem

PFactory has two refresh routes. `/api/auth/oidc/refresh` (`apps/web-server/server/routes/oidc_routes.py`) looks up the `OidcRefreshSession` row for the token's `jti` and answers 401 when the session was revoked (logout, or the IdP rejected it). The local `/api/auth/refresh` (`apps/web-server/server/routes/auth_routes.py`) never looks at that table: for an account linked to OIDC (`oidc_sub` set) it accepts any refresh token that carries a `jti`.

So a refresh token whose SSO session was revoked still gets new access tokens from the local route until the token itself expires. #1166 narrowed the gap (tokens without a `jti` are refused for linked accounts) and its test `test_local_refresh_token_stops_at_bind` pins the remaining behaviour. Found in the bug hunt of 2026-12-12; reproduced against `origin/dev`.

## Proposed outcome

- **O1.** For an account with `oidc_sub` set, `/api/auth/refresh` answers 401 for every refresh token, whether or not it carries a `jti` and whether or not its SSO session row still exists.
- **O2.** An account without `oidc_sub` refreshes on `/api/auth/refresh` as before, and `/api/auth/oidc/refresh` is unchanged.

## Affected users and systems

PFactory web-server: `/api/auth/refresh`. SSO users are affected only if a client sends their refresh token to the local route; no client in this repository does (the frontend calls neither refresh route, and the OIDC tests use `/api/auth/oidc/refresh`).

## Constraints

- No change to token formats, to `/api/auth/oidc/refresh`, or to login and bind (#1166).
- The 401 must not reveal more than the caller already proved: it is reached only with a validly signed refresh token for that user.
- No schema change and no new setting.

## Open questions

None.
