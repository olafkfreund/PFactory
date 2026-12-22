---
status: approved
issue: 1196
spec: spec/2026-12-12-1196-local-refresh-refuses-sso-accounts.md
tiers:
  1: "heavy — auth: changes which refresh tokens mint access tokens"
reviewers:
  - claude (plan) # batch brief: the manager session reviews the plan; the step is heavy
  - claude (diff) # manager decision 2026-12-12: this session's Opus reviews the diff
files:
  - apps/web-server/server/routes/auth_routes.py
  - apps/web-server/tests/test_oidc_email_bind.py
  - CHANGELOG.md
  - plan/2026-12-12-1196-local-refresh-refuses-sso-accounts.md
dependencies: []
---

# Plan: the local refresh route does not serve SSO-linked accounts

PFactory, branch `fix/1196-local-refresh-sso-revocation` off `dev`. The PR says `Closes #1196`.

## Decisions carried from the spec

- Problem: `/api/auth/refresh` (`refresh()` in `apps/web-server/server/routes/auth_routes.py`) accepts, for a user with `oidc_sub` set, any refresh token that carries a `jti`, and never looks up `OidcRefreshSession`. A token whose SSO session was revoked still mints access tokens there. Only `/api/auth/oidc/refresh` checks the session.
- Fix: the local route refuses every account with `oidc_sub` set. No session lookup is added to it.
- The check at about lines 344-350 becomes two checks, in this order:
  1. `if user is None or not user.is_active:` raise the existing 401 (`detail="User not found or inactive"`, `headers={"WWW-Authenticate": "Bearer"}`), unchanged.
  2. `if user.oidc_sub:` first `logger.warning("local refresh refused for SSO-linked user id=%s (#1196)", user.id)` (the user id only, never the email), then raise `HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This account signs in with SSO; refresh through /api/auth/oidc/refresh", headers={"WWW-Authenticate": "Bearer"})`. `logger` already exists in the module (line 28).
- Replace the comment above the old check (`# A linked account refreshes only with a token its SSO login issued ...`) with one line on the new check: `# Only /api/auth/oidc/refresh checks the SSO session, so a revoked one must not refresh here (#1196).`
- Nothing else changes: token formats, `/api/auth/oidc/refresh`, login, bind (#1166), schema, settings.
- Why refuse instead of looking up the session here: a linked account's tokens belong on the OIDC route, which also does the IdP liveness check. A bind from #1166 on clears the password, so such an account only holds SSO-issued tokens; an older bind kept its password, and its tokens without a `jti` are already refused here since #1166. No client in this repository sends a linked account's token to the local route.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 For an account with oidc_sub set, /api/auth/refresh answers 401 for every refresh token, with or without a jti, with or without a live SSO session row | new test test_local_refresh_refuses_a_linked_account (three token cases, a logged warning without the email, and an inactive linked account keeping the old answer) and the updated test_local_refresh_token_stops_at_bind | pre-merge |
| O2 An account without oidc_sub refreshes on /api/auth/refresh as before, and /api/auth/oidc/refresh is unchanged | the first assertion of test_local_refresh_token_stops_at_bind (unlinked user refreshes) and tests/oidc green without edits | pre-merge |

## Steps

1. Red first, then the fix, then the changelog.
   - `apps/web-server/tests/test_oidc_email_bind.py`, after `test_local_refresh_token_stops_at_bind` (ends at line 229): add `test_local_refresh_refuses_a_linked_account(caplog: pytest.LogCaptureFixture) -> None`, with `caplog.set_level(logging.DEBUG, logger="server")` first, as the bind test at line 61 does. Inside `async with _session() as db:` seed a linked user with `await _seed_user(db, sub=SUB, password_hash="")` and load it with `db.get(User, ...)`. Build three tokens:
     - local: `auth_routes._create_refresh_token(user)` (no `jti`);
     - revoked SSO: `oidc_routes._create_refresh_token(user, jti="revoked")`, with no `OidcRefreshSession` row;
     - live SSO: `oidc_routes._create_refresh_token(user, jti="live")`, after adding and committing `OidcRefreshSession(user_id=user.id, jti="live", oidc_sub=SUB, expires_at=datetime.utcnow() + timedelta(hours=1))` (the model is already imported in this file; import `datetime` and `timedelta`, and add `# noqa: DTZ003` only if ruff asks, matching `oidc_routes.py`).
     For each token: `with pytest.raises(HTTPException) as excinfo: await auth_routes.refresh(auth_routes.RefreshRequest(refresh_token=token), db=db)`; assert `excinfo.value.status_code == 401` and `"/api/auth/oidc/refresh" in excinfo.value.detail`.
     Then the check order: set `user.is_active = False`, commit, and call `refresh` with the live SSO token; it raises 401 with `detail == "User not found or inactive"`.
     After `asyncio.run(run())`: some `caplog` record's message contains `"#1196"` and the user's id, exactly three such records exist (none for the inactive call), and no record's message contains `EMAIL`.
   - Run the new test before touching `auth_routes.py` and record the failure for the `- 1 red:` Evidence line (expected: `Failed: DID NOT RAISE <class 'fastapi.exceptions.HTTPException'>` on the revoked SSO token).
   - `apps/web-server/server/routes/auth_routes.py`, about lines 344-350: apply the two checks and the comment from the decisions above.
   - `apps/web-server/tests/test_oidc_email_bind.py`, `test_local_refresh_token_stops_at_bind` (lines 212-229): keep everything up to and including the 401 assertion for the local token after the bind. Replace the last block (comment `# A token the SSO login issued (it carries a jti) still refreshes here.` and the `assert (await auth_routes.refresh(sso, db=db)).access_token`) with: the SSO-issued token (`jti="any"`) is refused too, `pytest.raises(HTTPException)` with status 401.
   - `CHANGELOG.md`, under `## Unreleased` → `### Bug Fixes`, add one bullet: `- **auth (#1196):** the local `/api/auth/refresh` answers 401 for an SSO-linked account, so a refresh token whose SSO session was revoked no longer mints access tokens there; SSO sessions refresh on `/api/auth/oidc/refresh`.`
   → verify by (from the worktree root, `V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin`):
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider apps/web-server/tests/test_oidc_email_bind.py tests/oidc
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   $V/ruff format --check apps/web-server/server/routes/auth_routes.py apps/web-server/tests/test_oidc_email_bind.py
   ```
   Expected: all tests pass (baseline on `origin/dev`: 14 passed, 6 skipped; one more passes after this step), the ratchet prints PASSED, the format check is clean.
   Deps: none
   Traps:
   - The worktree has no venv; use the main checkout's `apps/backend/.venv` as above. Set `TMPDIR=/tmp/claude-1000/s/923992629301/scratchpad` if tmp space complains.
   - New test functions need `-> None` and typed arguments (mypy strict in the ratchet).
   - Keep the inactive check first: an inactive linked account must keep the "User not found or inactive" answer.
   - Log the user id only. `test_oidc_email_bind.py` asserts that emails never reach the log.
   - Do not touch `oidc_routes.py`, `provisioning.py` or the token helpers.
   - The local pre-commit hook cannot pass in this venv (stale `mcp`); commit with `--no-verify`, CI gates.
   - Stage only the files in `files:`; check `git status` before each commit.

## Post-merge

None. The change takes effect with the next PFactory image build and deploy, which is not part of this plan.

## Tests

The three commands under step 1: tests green, ratchet PASSED, format clean.

## Rollback

Revert the merge commit. No data or schema is touched.

## Deviations

- Step 1: the new test builds the session expiry with `datetime.now(UTC).replace(tzinfo=None)`, not `datetime.utcnow()`, so no `noqa` is needed; the value is the same naive UTC time.
- Step 1: the comment on the new check reads "Only /api/auth/oidc/refresh checks the SSO session: a revoked one must not pass here (#1196)." The planned wording was 105 characters and failed E501 in the ratchet.
- Step 1: the token loop tries the revoked SSO token first, so the red run fails on the hole itself.

## Evidence

- 1: `python -m pytest -q -p no:cacheprovider apps/web-server/tests/test_oidc_email_bind.py tests/oidc` → 15 passed, 6 skipped
- 1: `python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → ratchet PASSED: no changed file regressed (ruff + mypy); new violations: none
- 1: `ruff format --check apps/web-server/server/routes/auth_routes.py apps/web-server/tests/test_oidc_email_bind.py` → 2 files already formatted
- 1 red: `python -m pytest -q -p no:cacheprovider apps/web-server/tests/test_oidc_email_bind.py::test_local_refresh_refuses_a_linked_account` (before the change) → Failed: DID NOT RAISE <class 'fastapi.exceptions.HTTPException'>; 1 failed
- O1: `python -m pytest -q -p no:cacheprovider apps/web-server/tests/test_oidc_email_bind.py -k "refuses_a_linked_account or stops_at_bind"` → 2 passed
- O2: `python -m pytest -q -p no:cacheprovider apps/web-server/tests/test_oidc_email_bind.py tests/oidc` → 15 passed, 6 skipped (tests/oidc skip without an IdP, so the OIDC route is proven unchanged by `git diff origin/dev --stat -- apps/web-server/server/routes/oidc_routes.py` → empty)

## Review triage

- claude-plan r1: 4 findings
- claude-plan r1 F1 log the refusal with the user id only and assert it with caplog => fixed (plan)
- claude-plan r1 F2 add an inactive linked account case to prove the check order => fixed (plan)
- claude-plan r1 F3 "password is cleared at bind" holds only for binds from #1166 on => fixed (plan)
- claude-plan r1 F4 the diff reviewer is the implementer's provider => rejected: owner directed Opus subagents for reviews this session (2026-12-12)
- claude-diff r1: 2 findings
- claude-diff r1 F1 files: omits the intent and spec files that are in the diff => rejected: workflow artifacts, which the artifact gate counts outside files:
- claude-diff r1 F2 the CHANGELOG bullet sits at the same place as the sibling PR's, so the second to merge conflicts => rejected: trivial conflict, the manager resolves it at merge
