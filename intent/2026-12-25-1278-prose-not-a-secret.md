---
status: approved
issue: 1278
author: olafkfreund
---

# Intent: ordinary wording is not a hardcoded secret (#1278)

## Problem

A plan that says "Password: at least 12 characters", "{token: <jwt>}" or "client
secret: read it from Vault" is reported as holding a credential. The security lens
scores 0.00, two critical blocking findings are raised, approval and emission are
refused, and a waiver does not help. The only way out is to reword the plan.

Still true on `dev`: `plan/review/lenses/security.py:20-26` and
`plan/review/rules/engine.py:27-33` hold two copies of the same patterns, and the
value part is any run of non-space characters.

## Proposed outcome

- **O1.** Requirement sentences and `<placeholder>` values after `password:`,
  `token:`, `secret:` or `api_key:` raise no secret finding.
- **O2.** A real-looking secret is still reported and still blocks, also when a
  harmless sentence comes before it.
- **O3.** The lens and the policy rule give the same answer from one detector.

## Affected users and systems

Anyone whose plan talks about login, tokens or secrets. PFactory backend only.
The patterns are PFactory's own: the hub has no copy of them.

## Constraints

This is a security check. When in doubt it reports. Test secrets are fake and
built at run time. No new dependency or setting.

## Open questions

None. Settled: decided by the manager on the owner's pre-approval of 2026-12-23.

- Tell a value from a sentence by the first word, the separator and the character
  mix, not by a list of allowed phrases.
- The misses listed in the spec under Risks are accepted.
