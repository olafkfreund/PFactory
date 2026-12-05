---
status: approved
issue: 1157
spec: spec/2026-12-05-1157-oidc-email-bind.md
coders:        # this wave is Fable-only: every step goes to the team's Claude implementer
  1: claude    # independent: new tests and two inert names, checked by its own red run
  2: claude    # heavy (security); Deps 1 done
  3: claude    # heavy (security); Deps 2 done
  4: claude    # heavy (security); Deps 3 done
tiers:
  1: "standard — a regression test file ported from TFactory plus two inert names, checked by a red run"
  2: "heavy — security: decides which account an SSO login lands in"
  3: "heavy — security: the refusal response must leak nothing and issue nothing"
  4: "heavy — security: the local password check and local refresh tokens"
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
`/mnt/code/Source-home/GitHub/TFactory`) to PFactory, plus a row lock, a login guard and a
refresh guard. Branch `fix/1157-oidc-email-bind`, PR target `dev`.

## Approved decisions (from the spec)

- **Bind rule.** When no user has the token's `sub` and a user has the token's email, link them
  only if `userinfo.get("email_verified") is True` (identity, so `"true"`, `1` and `None` refuse)
  and the account's `oidc_sub` is empty or equals `sub`.
- **Refusal.** Otherwise raise `OIDCBindRefused("email not verified")` or
  `OIDCBindRefused("account already linked")`, checked in that order.
- **On a bind** set `oidc_sub = sub` and `password_hash = ""`. The account is SSO-only afterwards.
- **Row lock.** The email lookup uses `.with_for_update()`, so on PostgreSQL two first logins with
  different subjects can't both link the same row. SQLite ignores it, so the race stays open on
  SQLite, which is the local-dev backend only (`database/engine.py:4-5`; deployments run
  PostgreSQL). No automated test covers the race (the hermetic tests run on SQLite); the diff
  review checks it.
- **Callback.** `OIDCBindRefused` becomes HTTP 403 with one fixed detail,
  `OIDC_BIND_REFUSED_DETAIL`, the same text as TFactory and the same for both reasons. Nothing
  from the token is in the response. No refresh session row, no `access_token` or `refresh_token`
  cookie and no userinfo cache entry is issued. The reason and the `sub` are logged at WARNING.
- **The token's `email` claim is not logged on a bind or a refusal.** The `sub` is, as it already
  is elsewhere in this module. The bind line drops the email, and the two
  org-membership lines that also run on a bind log `user.id` instead. The "JIT-provisioned new
  user" line is not on the bind path and keeps the email.
- **Local login.** `pwd_context.verify(x, "")` raises `passlib.exc.UnknownHashError`, which is a
  500 today (measured on `origin/dev` by calling `auth_routes.login` directly). The login route
  rejects an empty `password_hash` with the normal 401 before calling passlib.
- **Local refresh.** `/api/auth/refresh` refuses a refresh token without a `jti` when the account
  has an `oidc_sub`. Local refresh tokens never carry a `jti`; the OIDC callback's always do. So
  a refresh token from a password login made before the bind stops working at the bind. An access
  token issued before the bind still works until it expires (15 minutes by default).
- **Unchanged:** a match by `sub`; creating a brand-new user (no `email_verified` needed); role
  and org-membership handling; refresh for accounts that aren't linked; OIDC-issued refresh tokens
  on either refresh route.
- **Not in this change:** a migration, an `external_identities` table, the owner-role rule from
  TFactory#1702, the `"disabled"` hash of the seeded system user, access-token revocation,
  AIFactory#2261, a CHANGELOG entry (this repo writes the changelog at release).

## Steps

All commands run from the worktree root. `PY=apps/backend/.venv/bin` (in a worktree, symlink it:
`ln -sfn /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv apps/backend/.venv`).

1. Tests and two inert names, so the red run reaches the assertions.

   **Names (no behaviour yet):**
   - `apps/web-server/server/oidc/provisioning.py`, after `logger = ...` (line 31):

     ```python
     class OIDCBindRefused(Exception):  # noqa: N818
         """An existing account cannot be linked to this OIDC sign-in."""
     ```

   - `apps/web-server/server/routes/oidc_routes.py`, after `router = APIRouter(...)` (line 46):

     ```python
     OIDC_BIND_REFUSED_DETAIL = (
         "This email belongs to an existing account that can't be linked to this sign-in. "
         "Sign in the way you did before, or ask an admin."
     )
     ```

   **Tests:** `apps/web-server/tests/test_oidc_email_bind.py` (new).
   - Start from `git -C /mnt/code/Source-home/GitHub/TFactory show
     fb1438bd:apps/web-server/tests/test_oidc_email_bind.py`. Its imports all exist here
     (`server.database` exports `Base` and `User`; `server.database.engine.get_db`;
     `server.database.models.OidcRefreshSession`; `oidc_routes` has module-level
     `is_oidc_enabled`, `get_oauth_client`, `authorize_access_token` and `cache_put`).
   - Keep every case: verified bind clears the password; refusal for `email_verified` missing,
     `False`, `None`, `"true"`, `"True"`, `1`; refusal for a different existing `oidc_sub` with the
     row unchanged; a `sub` match ignoring the email claim; a new user without `email_verified`;
     the callback test (403, fixed detail, byte-identical bodies for both reasons, no `set-cookie`
     header, no `OidcRefreshSession` row, `cache_put` not called, a WARNING from `oidc_routes`
     containing the reason and the `sub`, and no log record containing the email).
   - In the verified-bind test, add `caplog` at DEBUG for the `server` logger and assert that no
     record contains `EMAIL`. The database is fresh, so this bind also creates the default org
     and the membership row, which exercises the membership log line.
   - Add `test_local_login_against_bound_account_is_401`: seed a user whose `password_hash` is a
     real hash, `auth_routes.pwd_context.hash("pw")` (the file's `LOCAL_HASH` placeholder is not a
     bcrypt hash and would raise `UnknownHashError` by itself). First assert that
     `await auth_routes.login(auth_routes.LoginRequest(email=EMAIL, password="pw"), db=db)`
     returns an `access_token`. Then bind with
     `jit_provision_user(db, {"sub": SUB, "email": EMAIL, "email_verified": True})` and make the
     same call inside `pytest.raises(HTTPException)`; assert `status_code == 401` and
     `detail == "Invalid email or password"`.
   - Add `test_local_refresh_token_stops_at_bind`: seed a user; `tok =
     auth_routes._create_refresh_token(user)`; assert `await
     auth_routes.refresh(auth_routes.RefreshRequest(refresh_token=tok), db=db)` returns an
     `access_token` (not linked yet); bind as above; the same call now raises `HTTPException`
     with `status_code == 401`. Last, assert that an SSO-issued token still works on this
     route for the linked account: `oidc_routes._create_refresh_token(user, jti="any")` passed to
     `auth_routes.refresh` returns an `access_token`.

   → verify (red): `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q` collects and
   fails on assertions: the refusal tests with `DID NOT RAISE`, the bind test on the password and
   the email in the log, the callback test on the status code, the login test because the
   password still works after the bind (`DID NOT RAISE`; once step 2 is in, it fails with
   `UnknownHashError` until step 4), the refresh test with `DID NOT RAISE`. The `sub`-match and new-user tests
   pass. Record the failing test names as the red evidence for steps 2, 3 and 4. Don't commit yet.

   Deps: none
   Traps:
   - **Change `EMAIL` to `"local@example.com"`.** `LoginRequest.email` is an `EmailStr`, and
     email-validator rejects the reserved `.test` domain TFactory's file uses (measured: a
     `ValidationError`, not a 401).
   - `_seed_user` returns the id in TFactory's file; the refresh test needs the `User` object
     (or build the token from a `select`). `_create_refresh_token` reads only `user.id`.
   - Async tests use `asyncio.run(run())` inside a sync test, as TFactory's file and
     `test_oidc_silent.py` do. Don't add pytest-asyncio markers.
   - Don't add a `sys.path` insert; `apps/web-server/tests/conftest.py` does it.
   - The test engine is in-memory `sqlite+aiosqlite://`; no Keycloak, no network. `get_settings()`
     works without extra env there (measured: local refresh round-trips).
   - The callback test mounts only the router, with no session middleware; that is why it can
     assert that there is no `set-cookie` header at all.
   - Keep the `# noqa: N818` only if `$PY/ruff check` flags the class name without it. An unused
     `noqa` can itself be flagged (RUF100).
   - CI collects the file: `apps/web-server/tests/` is in the `Pytest (skip slow)` invocation of
     `.github/workflows/ci.yml`. No allowlist entry; don't mark the tests `slow`.

2. `apps/web-server/server/oidc/provisioning.py`, `jit_provision_user`:

   - Replace the email fallback (lines 106-113 on `origin/dev`) with:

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

   - The two membership log calls (lines 145 and 150-155 on `origin/dev`): pass `user.id` where
     they pass `email`. Nothing else in them changes.
   - Module docstring, lines 5-6: replace "falling back to email only when sub is unavailable from
     the IdP" with "A verified email can bind an existing account when no user matches the
     subject."
   - Function docstring, lines 88-91: item 2 becomes "Existing email match: bind only with a
     verified email and no conflicting subject; otherwise raise ``OIDCBindRefused``." Item 3
     becomes "Create a new User when the email has no match."

   → verify: `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q -k "not callback and
   not login and not refresh"` passes.

   Deps: 1
   Traps:
   - Leave the "Genuine new user" branch (lines 115-133), including its log line, alone.
   - Don't commit inside the bind branch. The bind is flushed by the next query and committed by
     the first commit that follows: the org or membership commit in this function, or the
     callback's own commit after the refresh-session insert. That commit also releases the row
     lock. A refusal raises before any write, and the session's rollback releases the lock.
   - `.with_for_update()` is a no-op on SQLite (measured: the query runs) and compiles to
     `FOR UPDATE` on PostgreSQL. Don't add `nowait` or `skip_locked`: the second login must wait
     and then be refused.
   - Don't port TFactory's owner-role lines from the same function (TFactory#1702).

3. `apps/web-server/server/routes/oidc_routes.py`, `oidc_callback`:

   - Line 40: `from ..oidc.provisioning import OIDCBindRefused, jit_provision_user`.
   - The call `user = await jit_provision_user(db, userinfo)` (line 187 on `origin/dev`) becomes:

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
   - Other teams edit this file in this wave. Touch only these places.

4. `apps/web-server/server/routes/auth_routes.py`:

   - `login`, line 276: the condition becomes

     ```python
     if (
         user is None
         or not user.password_hash  # SSO-only account: "" is not a bcrypt hash
         or not pwd_context.verify(body.password.get_secret_value(), user.password_hash)
     ):
     ```

   - `refresh`, line 339: the condition becomes

     ```python
     # A linked account refreshes only with a token its SSO login issued (those carry a jti).
     if user is None or not user.is_active or (user.oidc_sub and not payload.get("jti")):
     ```

   Both `raise HTTPException(401, ...)` bodies are unchanged.

   → verify: `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py -q` passes in full.

   Deps: 1, 2, 3 (the login and refresh tests bind through step 2's code, and the full-file run
   includes step 3's callback test)
   Traps:
   - Don't wrap `pwd_context.verify` in `try/except`, and don't touch `register` or the
     `"disabled"` system user (`database/engine.py:252`).
   - Don't refuse OIDC-issued refresh tokens (with a `jti`) on this route; that is a separate
     question and clients may rely on it.
   - Other teams edit this file in this wave. Touch only these two conditions.

After step 4, run the whole of `## Tests`, then commit the four files and this plan (with
`## Evidence` filled, and any deviation under `## Deviations`) as one commit:
`fix(oidc): bind SSO to an existing account only on a verified email (#1157)`. Never skip hooks.

## Post-merge

1. Release note for the next PFactory release (the changelog is written at release): "An SSO
   login now links to an existing local account only when the IdP sends `email_verified: true`.
   Linking removes the local password and ends the account's password-login sessions. Other email
   matches get a 403. If your IdP doesn't send the claim, link such accounts by hand."
2. No deploy step is specific to this change; it ships with the normal release. No migration.
3. Tell the TFactory owner that TFactory#1704 has neither the row lock nor the refresh guard.

## Tests

- `$PY/pytest apps/web-server/tests/test_oidc_email_bind.py
  apps/web-server/tests/test_oidc_id_token_hardening.py apps/web-server/tests/test_oidc_silent.py
  -q` → all pass (the two existing files give 15 passed on `origin/dev`).
- `$PY/pytest apps/web-server/tests/ -m "not slow" -q` → no failures that `origin/dev` doesn't
  have.
- `PATH="$PWD/apps/backend/.venv/bin:$PATH" $PY/python scripts/ratchet_lint.py --base origin/dev
  --package apps/backend --package apps/web-server --package scripts` → no regression.
- `$PY/ruff format --check apps/web-server/tests/test_oidc_email_bind.py` passes.
- `tests/oidc/test_p3_oidc.py` needs a live Keycloak and runs only in CI (`-m oidc`). It doesn't
  depend on an email bind: its user is JIT-created and later logins match by `sub`, and the
  realm fixture (`tests/oidc/fixtures/keycloak-realm.json`) has `emailVerified: true` for both
  users. Check that CI job on the PR.
- Not covered by a test: the PostgreSQL row lock (see the decisions).

## Rollback

Revert the PR on `dev`. No data migration either way. Accounts linked while the fix was live keep
`password_hash == ""`; after a revert a local login against them is a 500 again (as it is today
for every JIT-created user), and those users keep signing in through SSO.

## Draft review

Codex plan review, round 1 (2026-12-05, `codex exec --sandbox read-only`): **NOT READY**, five
findings. Codex's own labels are kept; the outcome is this plan's.

| # | Codex | Finding | Outcome |
|---|---|---|---|
| 1 | High, CONFIRMED | Two concurrent first logins with different subjects can both pass the in-memory `oidc_sub` check and the second overwrites the first. | Fixed: `.with_for_update()` on the email lookup (spec revised and re-approved). Codex also asked for a regression test; not added, because the hermetic tests run on SQLite, which ignores the lock. Recorded as untested. |
| 2 | High, CONFIRMED | A local refresh token issued before the bind keeps minting access tokens for up to 7 days. | Fixed: step 4's refresh guard and a test (spec revised and re-approved). Access tokens already issued live out their 15 minutes. |
| 3 | Medium, CONFIRMED | The membership log lines still log the email on a successful bind. | Fixed: they log `user.id`; the bind test asserts no record has the email. |
| 4 | Medium, REFUTED (Codex's label) | "No `Set-Cookie`" doesn't hold in production, where the session middleware clears the OIDC state cookie. | Wording fixed: the claim is no `access_token` or `refresh_token` cookie; the test's bare router is why it can assert no header at all. |
| 5 | Medium, REFUTED (Codex's label) | A collection error isn't a red run of the behaviour; step 4's full-file check also needs step 3. | Fixed: step 1 adds the two names so the tests fail on assertions; step 4 `Deps: 1, 2, 3`. |

Codex confirmed three of the plan's claims: the 15 passing baseline tests, `UnknownHashError` on
an empty hash, and `EmailStr` rejecting `.test`. It marked the HTTP 500 itself unverified (it
probed passlib only); calling `auth_routes.login` directly on `origin/dev` raises
`UnknownHashError` with no handler in between.

Round 2, final (2026-12-05): **NOT READY**, four findings, all labelled CONFIRMED by Codex. The
round limit is two, so the plan is approved with these outcomes and no third review:

| # | Codex | Finding | Outcome |
|---|---|---|---|
| 1 | High | The row lock does nothing on SQLite, so the bind race remains there; use an atomic conditional `UPDATE` and test it. | Rejected for this change: SQLite is the local-dev backend (`database/engine.py:4-5`) and deployments run PostgreSQL, where the lock holds. The race also needs two IdP subjects with the same verified email in the same instant. The limit is written into the decisions. An atomic `UPDATE` stays a valid follow-up if SQLite deployments matter. |
| 2 | Medium | If an IdP uses the email as `sub`, logging `sub` logs the email. | Rejected: `sub` is the identifier this module already stores and logs (new-user line, refresh sessions). The decision now says exactly that the `email` claim is not logged. |
| 3 | Medium | The login test's placeholder hash raises `UnknownHashError` by itself, so its red run could fail for the wrong reason. | Fixed: the test seeds a real bcrypt hash and first proves the password works before the bind. |
| 4 | Medium | No positive check that an SSO-issued refresh token still works on `/api/auth/refresh` for a linked account. | Fixed: one more assertion in the refresh test. |

## Deviations

- Step 1, login test: `auth_routes.pwd_context.hash("pw")` can't run. The venv has bcrypt 5.0.0
  with passlib 1.7.4, and passlib's bcrypt backend then raises `ValueError: password cannot be
  longer than 72 bytes` on both `hash` and `verify` (`apps/web-server/requirements.txt` doesn't
  pin bcrypt, so CI resolves the same). The test replaces `auth_routes.pwd_context` with
  `CryptContext(schemes=["sha256_crypt"])` through `monkeypatch`; the guard under test runs
  before passlib and doesn't depend on the scheme. Password login for a real bcrypt hash is
  broken in such an environment whatever this change does; that is a separate bug, not fixed here.
- Step 1: the seeded user has `name="Local"`, because `login` builds a `UserResponse`, whose
  `name` is a required string.
- Step 1: `LoginRequest(..., password="pw")` carries `# noqa: S106`, and the imports are sorted
  the way the root `ruff.toml` wants (third-party before `server`), for the ratchet.
- Step 3: `OIDCBindRefused` is imported with `from server.oidc.provisioning import
  OIDCBindRefused`, next to the file's existing absolute `server.oidc` import, and the relative
  `jit_provision_user` import line is unchanged. Adding the name to the relative import is a new
  TID252 finding and fails the ratchet (base 10 -> head 11).
- Step 4: the pre-commit hook's ruff autofix also rewrote `timezone.utc` to `UTC` in
  `auth_routes.py` (the import and five call sites; one of them reflowed onto one line). Same
  object, no behaviour change; hooks are never skipped, so it stays in the diff.
- Step 2 (after codex-diff r1): the trap "committed by the first commit that follows: the org or
  membership commit in this function" is withdrawn. Those three commits in `provisioning.py`
  (default-org create, membership add, role sync) are now flushes, so a bind commits only with
  the callback's refresh-session commit, and a failed callback rolls it back with the local
  password intact. `oidc_callback` is the only caller and always commits next. The new-user
  commit is unchanged. The row lock is now held until the callback's commit.

## Evidence

- 1: red run, 11 failed and 2 passed (`test_subject_match_ignores_email_claim_changes`,
  `test_new_account_does_not_require_verified_email`), all on assertions, no collection error.
- 2: `pytest test_oidc_email_bind.py -q -k "not callback and not login and not refresh"` →
  10 passed, 3 deselected.
- 2 red: `test_verified_email_binds_local_account_and_clears_password`, the six
  `test_unverified_email_refuses_bind[*]` cases and
  `test_verified_email_cannot_rebind_existing_subject` failed before step 2 (`DID NOT RAISE`; the
  bind test on the password hash).
- 3: `pytest test_oidc_email_bind.py -q -k callback` → 1 passed, 12 deselected.
- 3 red: `test_callback_refusals_return_identical_responses` failed with step 2 in
  (`OIDCBindRefused: email not verified` unhandled).
- 4: `pytest test_oidc_email_bind.py -q` → 13 passed. With the two existing OIDC files: 28 passed.
- 4 red: with steps 2 and 3 in, `test_local_login_against_bound_account_is_401` failed with
  `passlib.exc.UnknownHashError` and `test_local_refresh_token_stops_at_bind` with `DID NOT RAISE`.
- Whole suite: `pytest apps/web-server/tests/ -m "not slow" -q` → 441 passed, 3 failed
  (`test_repo_only_path_655.py::test_terminal_buffer_falls_back_to_home_not_cwd` and two in
  `test_workspace_slug_traversal.py`). The same three fail on an export of `origin/dev`
  (`6fdf1d6d`).
- `ratchet_lint.py --staged` (ruff) → passed; `ruff format --check` on the test file → passed.
- After the commit: `ratchet_lint.py --base origin/dev` (ruff + mypy) → passed, no new violations.
- codex-diff r1 fix: `test_bind_is_not_committed_before_the_callback_commits` red without the
  provisioning change (row read `incoming-subject`, `""` after rollback); with it, the three OIDC
  test files → 29 passed.

## Review triage

- codex-plan r1: 5 findings
- codex-plan r1 F1 [blocker] concurrent binds can overwrite the first subject => fixed (plan step 2, row lock)
- codex-plan r1 F2 [blocker] local refresh tokens survive the bind => fixed (plan step 4, refresh guard)
- codex-plan r1 F3 membership log lines contain the email on a bind => fixed (plan step 2)
- codex-plan r1 F4 "no Set-Cookie" wording => fixed (decisions and step 1 trap)
- codex-plan r1 F5 red run was a collection error; step 4 deps => fixed (plan steps 1 and 4)
- codex-plan r2: 4 findings
- codex-plan r2 F1 [blocker] the row lock does nothing on SQLite => rejected: SQLite is the local-dev backend only; PostgreSQL deployments are covered; limit recorded in the decisions
- codex-plan r2 F2 sub equal to the email would log the email => rejected: sub is already stored and logged; the rule is about the email claim
- codex-plan r2 F3 login test placeholder hash => fixed (plan step 1)
- codex-plan r2 F4 no positive refresh check for a linked account => fixed (plan step 1)
- codex-diff r1: 1 finding, NOT READY
- codex-diff r1 F1 [high] provisioning commits the bind before the refresh-session insert, so a failed callback still clears the password => fixed (flush instead of commit; see Deviations)
- codex-diff r2: 0 findings, READY (r1 F1 confirmed fixed at 5fbf4717)
