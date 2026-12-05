---
status: approved
issue: 1157
intent: intent/2026-12-05-1157-oidc-email-bind.md
---

# Spec: an SSO login binds to an existing account only on a verified email

A port of TFactory#1704 (TFactory commit `fb1438bd`), plus three small additions that the
"SSO-only account" outcome needs here: a row lock on the bind, a login guard, and a refresh
guard. The last two and the lock came out of the plan review (2026-12-05).

## Design

### 1. `apps/web-server/server/oidc/provisioning.py`

A new exception class, `OIDCBindRefused(Exception)`.

In `jit_provision_user`, the email fallback (lines 106-113 today) becomes:

```python
if user is None:
    # FOR UPDATE: two first logins with different subjects can't both link the row.
    result = await db.execute(select(User).where(User.email == email).with_for_update())
    existing = result.scalar_one_or_none()
    if existing is not None:
        if userinfo.get("email_verified") is not True:
            raise OIDCBindRefused("email not verified")
        if existing.oidc_sub and existing.oidc_sub != sub:
            raise OIDCBindRefused("account already linked")
        existing.oidc_sub = sub
        existing.password_hash = ""  # binding makes the account SSO-only
        user = existing
        logger.info("OIDC bound existing local user to sub=%s", sub)
```

- The check is `is True`, so a missing claim, `None`, `1`, or the string `"true"` refuses.
- The log line loses the email.
- `.with_for_update()` locks the matched row on PostgreSQL until the request's transaction
  commits, so a second login racing for the same account waits, then sees the stored `oidc_sub`
  and is refused. SQLite ignores the clause (measured: the query still runs), and SQLite has one
  writer anyway. TFactory's version doesn't have the lock.
- The two org-membership log lines further down the function (lines 145 and 150-155) run on a
  bind too and contain the email. They log `user.id` instead. The "JIT-provisioned new user" line
  is not on the bind path and stays as it is.
- The "create a new user" branch is reached only when no user has that email. New users don't
  need `email_verified`, as today: there is no account to take over.
- A match by `sub` never reaches this code, so returning SSO users are unaffected.
- The module docstring and the function docstring are updated to describe the rule.

### 2. `apps/web-server/server/routes/oidc_routes.py`, `oidc_callback`

A module constant:

```python
OIDC_BIND_REFUSED_DETAIL = (
    "This email belongs to an existing account that can't be linked to this sign-in. "
    "Sign in the way you did before, or ask an admin."
)
```

The `jit_provision_user` call (line 187) is wrapped: on `OIDCBindRefused` the route logs
`"OIDC bind refused: %s (sub=%s)"` at WARNING, with the reason and the `sub` but not the email,
and raises `HTTPException(403, OIDC_BIND_REFUSED_DETAIL)`. The text is the same as TFactory's and
the same for both reasons, so the response says nothing about which account state was hit.
Nothing is issued on a refusal: no refresh session row, no `access_token` or `refresh_token`
cookie, no userinfo cache entry. (In production the session middleware may still send its own
`Set-Cookie` to clear the OIDC state cookie; that is unchanged.)

### 3. `apps/web-server/server/routes/auth_routes.py`, `login` and `refresh`

**Login.**

Measured on `origin/dev` with the repo's venv: `pwd_context.verify("x", "")` raises
`passlib.exc.UnknownHashError` (a `ValueError`). No handler catches it, so a local login against
an account with `password_hash == ""` returns 500, not 401. This already happens for every
JIT-created user. After this change it would also happen to every bound account, so it is fixed
here.

The login check (line 276) gains a guard, so an account without a local password is rejected
before passlib is called:

```python
if (
    user is None
    or not user.password_hash  # SSO-only account: "" is not a bcrypt hash
    or not pwd_context.verify(body.password.get_secret_value(), user.password_hash)
):
```

The response is the existing 401 `"Invalid email or password"`, identical to a wrong password.

**Refresh.** A local refresh token never expires early and isn't rotated, and `refresh` checks
only that the user exists and is active. So someone who logged in with the password before the
bind could keep minting access tokens for up to 7 days after it. Local refresh tokens have no
`jti`; the ones the OIDC callback issues always do. The check at line 339 becomes:

```python
# A linked account refreshes only with a token its SSO login issued (those carry a jti).
if user is None or not user.is_active or (user.oidc_sub and not payload.get("jti")):
```

The response is the existing 401. An access token issued before the bind still works until it
expires (15 minutes by default); there is no revocation list for access tokens and this change
doesn't add one.

### 4. Tests

A new `apps/web-server/tests/test_oidc_email_bind.py`, ported from TFactory's file of the same
name (in-memory `sqlite+aiosqlite` session, `asyncio.run`, no Keycloak):

| Case | Expected |
|---|---|
| verified email, account with no `oidc_sub` | binds; `password_hash` is `""` |
| `email_verified` missing, `False`, `None`, `"true"`, `"True"`, `1` | refused, `"email not verified"`; row unchanged |
| verified email, account linked to another `sub` | refused, `"account already linked"`; `oidc_sub` and password unchanged |
| the same `sub`, even with a changed, unverified email | matches by `sub`; row unchanged |
| no existing user, no `email_verified` | a new user is created |
| callback, both refusal reasons | 403, the fixed detail, byte-identical bodies, no `Set-Cookie` (the test app has no session middleware), no `OidcRefreshSession` row, no cache write, a WARNING with the reason, and no log record containing the email |
| a successful bind that also adds the org membership | no log record contains the email |
| local login against a bound account (`password_hash == ""`) | 401 `"Invalid email or password"` |
| local refresh token issued before the bind, used after it | 401 |
| local refresh token of an account that isn't linked | a new access token, as today |

## Alternatives rejected

- **Create a second user on a refused bind.** `User.email` is unique, so this raises
  IntegrityError, and it would split one person into two accounts.
- **Keep the local password after a bind.** That leaves a planted password working.
- **Trust the userinfo endpoint instead of the ID token.** The callback already uses the verified
  ID token's claims (`authorize_access_token`); its `email_verified` is the one to trust.
- **Catch `UnknownHashError` around `pwd_context.verify` instead of the empty-hash guard.** It
  would also cover the `"disabled"` hash of the seeded system user (`database/engine.py:252`), but
  that is a separate, older defect and catching exceptions in the password check is a wider
  change. The guard covers exactly the state this change creates.
- **An atomic `UPDATE ... WHERE oidc_sub IS NULL` instead of the row lock.** It works, but it
  replaces the ORM assignment with a second statement and a rowcount check. The lock is one call
  on the query that is already there.
- **Refuse every local refresh for a linked account**, with or without `jti`. `/api/auth/refresh`
  also accepts OIDC-issued refresh tokens today, and clients may use it; closing that is a
  separate change.
- **Revoke access tokens on a bind.** Needs a revocation list or a per-user token version, which
  is a schema change. The window is the access-token lifetime.
- **An `external_identities` table** (mentioned in the issue). That is AIFactory's schema; PFactory
  has one `oidc_sub` column and one IdP, so no migration is needed.
- **The owner-role rule from TFactory#1702.** A different issue; not ported here.

## Risks

- **An IdP that doesn't send `email_verified: true`.** Users with a pre-registered local account
  can't link it on first SSO login; they get the 403 and an admin has to act (set `oidc_sub`, or
  remove the local account). The Keycloak test realm sets `emailVerified: true` for both fixture
  users. This needs a release note.
- **A linked user loses password login.** Intended.
- **Timing.** A local login against an SSO-only account now returns without running bcrypt, as a
  login for an unknown email already does. No new class of signal.
- **The row lock has no automated test.** The hermetic tests run on SQLite, which ignores
  `FOR UPDATE`. The race needs two IdP subjects with the same verified email signing in for the
  first time within the same instant, so it is checked by review, not by a test.
- **The victim still lands in an account someone else created.** A verified bind into a
  pre-registered account keeps that account's existing data. This is TFactory's accepted design;
  the password and the old refresh tokens stop working, which is what removes the attacker's
  access.
- **Nearby edits by other teams** in `oidc_routes.py` or `auth_routes.py` may conflict; the diff
  touches one call site in each.

## Verification

- `apps/backend/.venv/bin/pytest apps/web-server/tests/test_oidc_email_bind.py
  apps/web-server/tests/test_oidc_id_token_hardening.py apps/web-server/tests/test_oidc_silent.py
  -q` passes (the two existing files: 15 passed on `origin/dev`).
- Before the fix, with only the new names in place, the new tests fail on their assertions: the
  refusal tests don't raise, the callback returns a redirect, the login test raises
  `UnknownHashError`, and the stale refresh token is accepted.
- `scripts/ratchet_lint.py` reports no regression on the touched files.
- `tests/oidc/test_p3_oidc.py` needs a live Keycloak and runs in CI only. It doesn't rely on an
  email bind (its users are created by JIT), and the realm's users are `emailVerified: true`.
