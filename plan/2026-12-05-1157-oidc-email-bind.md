---
status: draft
issue: 1157
spec: spec/2026-12-05-1157-oidc-email-bind.md
coders:        # this wave is Fable-only: every step goes to the team's Claude implementer
  1: claude    # independent: a new test file, checked by its own red run
  2: claude    # heavy (security); Deps 1 done
  3: claude    # heavy (security); Deps 2 done
  4: claude    # heavy (security); Deps 1 done
tiers:
  1: "standard — a new regression test file ported from TFactory, checked by a red run"
  2: "heavy — security: decides which account an SSO login lands in"
  3: "heavy — security: the refusal response must leak nothing and write nothing"
  4: "heavy — security: the local password check"
reviewers:
  - codex (plan)   # independent check of the plan against the code before approval
  - codex (diff)   # a provider other than the implementer reviews the diff
files:
  - apps/web-server/server/oidc/provisioning.py
  - apps/web-server/server/routes/oidc_routes.py
  - apps/web-server/server/routes/auth_routes.py
  - apps/web-server/tests/test_oidc_email_bind.py
  - plan/2026-12-05-1157-oidc-email-bind.md
dependencies: []
---

# Plan: an SSO login binds to an existing account only on a verified email

Port of TFactory#1704 (TFactory commit `fb1438bd`, readable at
`/mnt/code/Source-home/GitHub/TFactory`) to PFactory, plus a login guard. Branch
`fix/1157-oidc-email-bind`, PR target `dev`.

## Approved decisions (from the spec)

- **Bind rule.** When no user has the token's `sub` and a user has the token's email, link them
  only if `userinfo.get("email_verified") is True` (identity, so `"true"`, `1` and `None` refuse)
  and the account's `oidc_sub` is empty or equals `sub`.
- **Refusal.** Otherwise raise `OIDCBindRefused("email not verified")` or
  `OIDCBindRefused("account already linked")`, checked in that order.
- **On a bind** set `oidc_sub = sub` and `password_hash = ""`. The account is SSO-only afterwards.
- **Callback.** `OIDCBindRefused` becomes HTTP 403 with one fixed detail,
  `OIDC_BIND_REFUSED_DETAIL`, the same text as TFactory and the same for both reasons. Nothing
  from the token is in the response. The reason and the `sub` are logged at WARNING. The email is
  never logged, on a bind or on a refusal.
- **Local login.** `pwd_context.verify(x, "")` raises `passlib.exc.UnknownHashError`, which is a
  500 today (measured on `origin/dev`). The login route rejects an empty `password_hash` with the
  normal 401 before calling passlib.
- **Unchanged:** a match by `sub`; creating a brand-new user (no `email_verified` needed); role
  and org-membership handling.
- **Not in this change:** a migration, an `external_identities` table, the owner-role rule from
  TFactory#1702, the `"disabled"` hash of the seeded system user, AIFactory#2261, a CHANGELOG
  entry (this repo writes the changelog at release).

## Steps

All commands run from the worktree root. `PY=apps/backend/.venv/bin` (in a worktree, symlink it:
`ln -sfn /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv apps/backend/.venv`).

1. `apps/web-server/tests/test_oidc_email_bind.py` (new): port TFactory's file, then add the
   login test.

   - Start from `git -C /mnt/code/Source-home/GitHub/TFactory show
     fb1438bd:apps/web-server/tests/test_oidc_email_bind.py`. Its imports all exist here
     (`server.database` exports `Base` and `User`; `server.database.engine.get_db`;
     `server.database.models.OidcRefreshSession`; `oidc_routes` has module-level
     `is_oidc_enabled`, `get_oauth_client`, `authorize_access_token` and `cache_put`).
   - Keep every case: verified bind clears the password; refusal for `email_verified` missing,
     `False`, `None`, `"true"`, `"True"`, `1`; refusal for a different existing `oidc_sub` with the
     row unchanged; a `sub` match ignoring the email claim; a new user without `email_verified`;
     the callback test (403, fixed detail, byte-identical bodies for both reasons, no `set-cookie`,
     no `OidcRefreshSession` row, `cache_put` not called, a WARNING from `oidc_routes` containing
     the reason and the `sub`, and no log record containing the email).
   - Add `test_local_login_against_bound_account_is_401`: seed a user, bind it with
     `jit_provision_user(db, {"sub": SUB, "email": EMAIL, "email_verified": True})`, then call
     `await auth_routes.login(auth_routes.LoginRequest(email=EMAIL, password="anything"), db=db)`
     inside `pytest.raises(HTTPException)` and assert `status_code == 401` and
     `detail == "Invalid email or password"`.

   → verify (red): `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q` fails at
   collection with `ImportError: cannot import name 'OIDCBindRefused'`. Record that output as the
   red evidence for steps 2 to 4. Don't commit yet.

   Deps: none
   Traps:
   - **Change `EMAIL` to `"local@example.com"`.** `LoginRequest.email` is an `EmailStr`, and
     email-validator rejects the reserved `.test` domain TFactory's file uses (measured: a
     `ValidationError`, not a 401).
   - Async tests use `asyncio.run(run())` inside a sync test, as TFactory's file and
     `test_oidc_silent.py` do. Don't add pytest-asyncio markers.
   - Don't add a `sys.path` insert; `apps/web-server/tests/conftest.py` does it.
   - The test engine is in-memory `sqlite+aiosqlite://`; no Keycloak, no network.
   - The file must be collected by CI: `apps/web-server/tests/` is in the `Pytest (skip slow)`
     invocation of `.github/workflows/ci.yml`, so no allowlist entry is needed. Don't mark the
     tests `slow`.

2. `apps/web-server/server/oidc/provisioning.py`:

   - After `logger = ...` (line 31) add:

     ```python
     class OIDCBindRefused(Exception):  # noqa: N818
         """An existing account cannot be linked to this OIDC sign-in."""
     ```

   - Replace lines 106-113 (the email fallback) with:

     ```python
     if user is None:
         result = await db.execute(select(User).where(User.email == email))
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

   - Module docstring, lines 5-6: replace "falling back to email only when sub is unavailable from
     the IdP" with "A verified email can bind an existing account when no user matches the
     subject."
   - Function docstring, lines 88-91: item 2 becomes "Existing email match: bind only with a
     verified email and no conflicting subject; otherwise raise ``OIDCBindRefused``." Item 3
     becomes "Create a new User when the email has no match."

   → verify: `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q -k "not callback and
   not login"` passes.

   Deps: 1
   Traps:
   - Leave the "Genuine new user" branch (lines 115-133) and the org-membership code alone. Its
     existing log lines contain the email; they are not part of this change.
   - Keep the `# noqa: N818` only if `$PY/ruff check` flags the class name without it. An unused
     `noqa` can itself be flagged (RUF100).
   - No commit happens inside the bind branch. The existing membership code commits afterwards on
     the same session, which persists the bind; the test asserts the stored row.
   - Don't port TFactory's owner-role lines from the same function (TFactory#1702).

3. `apps/web-server/server/routes/oidc_routes.py`:

   - Line 40: `from ..oidc.provisioning import OIDCBindRefused, jit_provision_user`.
   - After `router = APIRouter(...)` (line 46) add:

     ```python
     OIDC_BIND_REFUSED_DETAIL = (
         "This email belongs to an existing account that can't be linked to this sign-in. "
         "Sign in the way you did before, or ask an admin."
     )
     ```

   - Line 187, `user = await jit_provision_user(db, userinfo)`, becomes:

     ```python
     try:
         user = await jit_provision_user(db, userinfo)
     except OIDCBindRefused as exc:
         # One fixed response for every reason; never log the email.
         logger.warning("OIDC bind refused: %s (sub=%s)", exc, sub)
         raise HTTPException(
             status_code=status.HTTP_403_FORBIDDEN,
             detail=OIDC_BIND_REFUSED_DETAIL,
         ) from None
     ```

   → verify: `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q -k callback` passes.

   Deps: 2
   Traps:
   - `jit_provision_user` has exactly one caller (this line); no other call site to change.
   - Keep the relative import style of the neighbouring lines. Don't reorder or "fix" other
     imports: the file has 40-odd legacy ruff findings and the ratchet only blocks new ones.
   - The refusal must come before the `OidcRefreshSession` insert and `cache_put` (they follow the
     call today; keep it that way).
   - `exc` holds only the two fixed reason strings, so it is safe to log. Don't add `email` or
     `userinfo` to the log call.
   - Other teams edit this file in this wave. Touch only these three places.

4. `apps/web-server/server/routes/auth_routes.py`, `login`, line 276: the condition becomes

   ```python
   if (
       user is None
       or not user.password_hash  # SSO-only account: "" is not a bcrypt hash
       or not pwd_context.verify(body.password.get_secret_value(), user.password_hash)
   ):
   ```

   The `raise HTTPException(401, "Invalid email or password", ...)` body is unchanged.

   → verify: `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q` passes in full. Before
   this edit, the login test alone fails with `passlib.exc.UnknownHashError: hash could not be
   identified`; record that as this step's red evidence.

   Deps: 1 (the login test binds through step 2's code, so run it after step 2)
   Traps:
   - Don't wrap `pwd_context.verify` in `try/except`, and don't touch `register`, `refresh` or the
     `"disabled"` system user (`database/engine.py:252`).
   - Other teams edit this file in this wave. Touch only this condition.

After step 4, run the whole of `## Tests`, then commit the four files and this plan (with
`## Evidence` filled, and any deviation under `## Deviations`) as one commit:
`fix(oidc): bind SSO to an existing account only on a verified email (#1157)`. Never skip hooks.

## Post-merge

1. Release note for the next PFactory release (the changelog is written at release): "An SSO
   login now links to an existing local account only when the IdP sends `email_verified: true`,
   and linking removes the local password. Other email matches get a 403. If your IdP doesn't
   send the claim, link such accounts by hand."
2. No deploy step is specific to this change; it ships with the normal release. No migration.

## Tests

- `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py
  apps/web-server/tests/test_oidc_id_token_hardening.py apps/web-server/tests/test_oidc_silent.py
  -q` → all pass (the two existing files give 15 passed on `origin/dev`).
- `$PY/pytest apps/web-server/tests/ -m "not slow" -q` → no failures that `origin/dev` doesn't
  have.
- `PATH="$PWD/apps/backend/.venv/bin:$PATH" $PY/python scripts/ratchet_lint.py --base origin/dev
  --package apps/backend --package apps/web-server --package scripts` → no regression.
- `$PY/ruff format --check` on the new test file passes.
- `tests/oidc/test_p3_oidc.py` needs a live Keycloak and runs only in CI (`-m oidc`). It doesn't
  depend on an email bind: its user is JIT-created and later logins match by `sub`, and the
  realm fixture (`tests/oidc/fixtures/keycloak-realm.json`) has `emailVerified: true` for both
  users. Check that CI job on the PR.

## Rollback

Revert the PR on `dev`. No data migration either way. Accounts linked while the fix was live keep
`password_hash == ""`; after a revert a local login against them is a 500 again (as it is today
for every JIT-created user), and those users keep signing in through SSO.

## Deviations

None yet.

## Evidence

- 1: (fill in)
- 2: (fill in)
- 2 red: (fill in)
- 3: (fill in)
- 3 red: (fill in)
- 4: (fill in)
- 4 red: (fill in)

## Review triage

- codex-plan r1: (see Draft review)
- codex-diff r1: (fill in)
