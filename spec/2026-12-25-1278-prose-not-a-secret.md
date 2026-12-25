---
status: approved
issue: 1278
intent: intent/2026-12-25-1278-prose-not-a-secret.md
---

# Spec: ordinary wording is not a hardcoded secret (#1278)

Decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

New `apps/backend/plan/review/secret_scan.py` with `find_secret(text) -> str | None`.
It owns the five patterns. They match what they matched before, except that bold or
italic marks directly after the separator (`**Password:** ...`) are not read as the
value. Every match is checked (`finditer`), so a harmless first match cannot hide a
later secret. The lens and the `no-plaintext-secrets` rule both call it.

AWS secret key, private key block and `AKIA` matches are always reported. A
`password`/`passwd`/`pwd` or `api_key`/`secret`/`token` match is ignored only if
the value is one of:

1. a placeholder: `<` + letters, `_`, `-` + `>`, with at most one quote or backtick
   before it and only closing punctuation after it; or
2. a sentence starter, after `:` (never `=`), with more words on the same line:
   a an and any are at be been by can cannot each every expires for from
   generated hashed in is it its kept loaded maximum minimum must never no not of
   on only or passed read required rotated set should stored the their this to
   use used uses via when will with;

and, for both, nothing value-like follows up to the next blank line. Hard-wrapped
text puts a value on a later line, so the rest of the line is not enough. When the
match is on a list-item line, a later item at the same or a lower indent, or a
heading, also ends it. Wrapped lines and nested items are still read.

A token is value-like (outer `.,;:`, quotes and brackets stripped; `!` and `?`
kept) if it is 20 characters or longer, or 6 or longer and not a plain word. A
plain word is letters with at most one inner `-` or `'` (`case-sensitive`,
`user's`). So digits, `_`, two hyphens and symbols all count.

At most 2000 characters are read after a match. A longer paragraph is reported.
This keeps the scan linear: 700 KB of repeated matches takes under 4 s. Without
the limit an 88 KB line took 18 s.

The lens and the rule join title, description, raw text and each criterion with a
blank line, so a neighbouring criterion is not read as part of the sentence.

## Old and new result

Placeholders in capitals stand for fake values built in the test.

| Text | Old | New |
|---|---|---|
| `password: MIXED` (letters, digits, symbol) | report | report |
| `Password: WORD` (plain word) | report | report |
| `password: WORD for the admin user` | report | report |
| `password: correct WORD battery staple` | report | report |
| `pwd=WORD`, `password = at least this` | report | report |
| `api_key: HEX`, `token: ghp_HEX`, `secret: 'MIXED'` | report | report |
| value on the next line, `<MIXED>`, `<jwt>HEX` | report | report |
| `Password: is MIXED`, `password: set to MIXED on first boot` | report | report |
| the value wrapped to a later line of the paragraph | report | report |
| `password: <br> MIXED`, `password=<pw> MIXED` | report | report |
| `password: is abc123`, eight digits, `use Welcome!`, `use Tiger-Lily-Rose`, `set to blue_horse` | report | report |
| AWS key, private key block, `AKIA…` | report | report |
| a harmless sentence, then a real value | report | report |
| a list item's value on a wrapped line or a nested item | report | report |
| `- Password: at least 12 characters`, then `- POST /login ...` | report | ignore |
| `` token: `<jwt>` ``, `password="<your-password>"` | report | ignore |
| `password: required` (nothing follows) | report | report |
| `Password: at least 12 characters, rejected otherwise` | report | ignore |
| `{token: <jwt>} on successful login` | report | ignore |
| `client secret: read it from Vault, never from the repo` | report | ignore |
| `Password: must contain a digit` / `minimum 12 characters` | report | ignore |
| `Token: expires after 1 hour` | report | ignore |
| `Secret: stored in the secrets manager` | report | ignore |
| `Password: hashed with bcrypt before storage` | report | ignore |
| `PASSWORD=<your-password>` | report | ignore |
| `**Password:** at least 12 characters` | report | ignore |
| `must not contain the user's name, case-sensitive` | report | ignore |
| `API key: required for every request` (never matched) | ignore | ignore |

Still reported although harmless (in doubt): `Password: 12 characters or more`,
`Password: optional for SSO users`, `Password: **at least** 12`, and a requirement
sentence whose paragraph goes on to name a standard, path, date or setting
(`NIST SP800-63B`, `/api/v1/login`, `argon2id`). This includes a wrapped line or
nested item, and a list that follows a sentence outside a list with no blank line
between. A blank line after the sentence avoids it.

## Alternatives rejected

- A list of allowed phrases: grows for ever.
- "A plain word followed by a sentence with a grammar word": ignores
  `password: WORD for the admin user`.
- Requiring a digit, symbol or length in the value: ignores every word password.
- Dropping the check for `:`: loses YAML-style secrets.
- Importing `factory_common.secrets`: a different job, and it would change what
  counts as a secret far beyond this issue.

## Risks

New misses. All were reported before only because the word after `:` matched.
Each needs a placeholder, or a sentence after `:`, and then a secret that is:

- a plain word under 20 letters, also with one hyphen: `password: is WORD`,
  `set to WORD-WORD`, `password: <br> WORD`;
- under 6 characters, whatever it is made of;
- after a blank line: `password: set to`, blank line, value;
- in the next list item or under the next heading: `- password: set to`, then
  `- WORD` or any value;
- several plain words after a starter: `password: use WORD WORD WORD`;
- itself a starter word followed by more words, or letters only inside `<>`.

Findings can still copy up to 40 characters of a secret into the detail. That is
unchanged.

## Verification

- O1: the prose cases in `tests/test_secret_scan.py`.
- O2: the secret cases in the same file, and `test_hardcoded_secret_blocks`.
- O3: every case asserts both the lens and the rule.
- Long input: a paragraph over the limit is reported; timing measured by hand.
