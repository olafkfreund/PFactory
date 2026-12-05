---
status: approved
issue: 1157
author: olafkfreund
---

# Intent: an SSO login binds to an existing account only on a verified email

## Problem

When someone signs in through OIDC and no user has the token's `sub`, `jit_provision_user`
(`apps/web-server/server/oidc/provisioning.py`) links the login to any existing user with the
same email. It does this:

- without checking the token's `email_verified` claim;
- even when that account is already linked to a different `sub`, which it overwrites;
- while leaving the account's local password in place.

Local registration doesn't verify email addresses. So an attacker can register a password account
under a victim's email before the victim first uses SSO. The victim's first SSO login then lands
in the attacker's account, and the attacker's password still works on it. An IdP that lets a user
set an unverified email gives the reverse attack: the attacker's SSO login takes over the victim's
local account.

TFactory had the same weakness and fixed it in TFactory#1704 (PR #1705). AIFactory#2261 tracks it
for AIFactory, with a separate team.

## Proposed outcome

- An SSO login links to an existing account only when the ID token says `email_verified: true`
  (the boolean) and the account has no `oidc_sub`, or the same one.
- Linking clears the account's local password, so the account is SSO-only afterwards.
- Any other email match is refused with HTTP 403 and one fixed message. The message is the same
  for every reason and contains nothing from the token.
- A local password login against an SSO-only account gets the normal 401, not a server error.
- Logins that match by `sub`, and first logins of brand-new users, behave as they do today.

## Affected users and systems

- PFactory web-server: the OIDC callback and the local login route.
- Users who registered locally and later sign in through SSO for the first time.
- Operators whose IdP doesn't send `email_verified: true`: those users can no longer self-link a
  pre-registered local account, and get the 403 instead.

## Constraints

- Mirror TFactory#1704 so the two portals behave the same.
- No database migration and no new table.
- Don't log the email address on a bind or a refusal.
- Out of scope: the owner-role rule from TFactory#1702, the `external_identities` table mentioned
  in the issue (AIFactory only), and AIFactory#2261.
- Keep the diff small: other teams are changing nearby code in this wave.

## Open questions

None. The owner approved this wave's documents unseen (2026-12-05).
