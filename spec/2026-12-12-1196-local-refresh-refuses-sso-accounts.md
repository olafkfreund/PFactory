---
status: approved
issue: 1196
intent: intent/2026-12-12-1196-local-refresh-refuses-sso-accounts.md
---

# Spec: the local refresh route does not serve SSO-linked accounts

## Design

In `refresh()` (`apps/web-server/server/routes/auth_routes.py`, the check at about lines 344-350), drop the `jti` exception and refuse every linked account:

```python
if user is None or not user.is_active:
    raise HTTPException(401, "User not found or inactive", WWW-Authenticate: Bearer)  # as today
if user.oidc_sub:
    # Only /api/auth/oidc/refresh checks the SSO session, so a revoked one must not refresh here (#1196).
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="This account signs in with SSO; refresh through /api/auth/oidc/refresh",
        headers={"WWW-Authenticate": "Bearer"},
    )
```

The inactive check stays first, so an inactive linked account keeps today's answer. Nothing else in the route changes: signature, expiry and `type` checks run before the lookup as today.

Why refuse instead of checking the session here: a linked account's password is cleared at bind (#1166), so it can only hold SSO-issued tokens, and those belong on `/api/auth/oidc/refresh`, which already does the session lookup and the IdP liveness check. No client in this repository sends a linked account's token to the local route.

## Alternatives rejected

- Look up `OidcRefreshSession` by `jti` in the local route: it would copy half of `oidc_refresh` (the row lookup) without the other half (the IdP liveness check and cache), so the two routes would still disagree about a session the IdP has ended.
- Forward the request to `oidc_refresh` from the local route: more code, and it would hide from a client that it is calling the wrong route.
- Keep one shared 401 message ("User not found or inactive"): misleading for an active user, and the distinct message tells nothing new, because it is only reached with a validly signed refresh token for that same user.

## Risks

- An external client that sends an SSO user's refresh token to `/api/auth/refresh` starts getting 401 and must switch to `/api/auth/oidc/refresh`. None is known; the 401 text names the route.
- A deployment that disabled OIDC after users were linked: those users can no longer refresh locally (they also cannot log in locally, since #1166 cleared their password). Unchanged in practice.

## Verification

- O1: a test seeds a linked user (`oidc_sub` set) and calls `auth_routes.refresh` three times: with a local token (no `jti`), with an SSO token whose `OidcRefreshSession` row does not exist (revoked), and with an SSO token whose row exists. Each raises 401 with the SSO message. The second case fails before the change (`DID NOT RAISE`). `test_local_refresh_token_stops_at_bind` is updated: after the bind, the SSO-issued token is refused too.
- O2: the same file already shows an unlinked user refreshing (the first assertion of `test_local_refresh_token_stops_at_bind`); it stays. `tests/oidc` (which covers `/api/auth/oidc/refresh`) stays green without edits.
