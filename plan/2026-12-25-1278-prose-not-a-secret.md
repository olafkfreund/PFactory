---
status: approved
issue: 1278
spec: spec/2026-12-25-1278-prose-not-a-secret.md
tiers:
  1: "heavy — a security check for leaked secrets is made less strict"
  2: "light — one guide paragraph and one changelog line"
reviewers:
  - agy (plan)  # look for a real secret the new rule lets through
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-25-1278-prose-not-a-secret.md
  - spec/2026-12-25-1278-prose-not-a-secret.md
  - plan/2026-12-25-1278-prose-not-a-secret.md
  - apps/backend/plan/review/secret_scan.py
  - apps/backend/plan/review/lenses/security.py
  - apps/backend/plan/review/rules/engine.py
  - tests/test_secret_scan.py
  - docs/planning-and-trust.md
  - CHANGELOG.md
dependencies: []
---

# Plan: ordinary wording is not a hardcoded secret (#1278)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

"Password: at least 12 characters" is reported as a secret and blocks approval.
Both `lenses/security.py` and `rules/engine.py` hold the same patterns, whose
value is `\S+`. They move to one detector that ignores only a placeholder or a
clear sentence. Import parsers (#1279) are not part of this.

The detector, `find_secret(text) -> str | None`: the same five patterns, every
match checked with `finditer`. After the separator, attached `*` or `_` marks are
skipped. A password or api_key/secret/token match is ignored only if:

1. the value is `<letters, _ or ->` with at most one leading quote or backtick
   and closing punctuation after, or it
   follows `:`, is one of: a an and any are at be been by can cannot each every
   expires for from generated hashed in is it its kept loaded maximum minimum
   must never no not of on only or passed read required rotated set should stored
   the their this to use used uses via when will with, and more words follow on
   the line; and
2. up to the next blank line (from a list-item line also up to the next item at
   the same or a lower indent, or a heading), reading at most 2000 characters
   (longer is reported), no token (outer `.,;:`, quotes and brackets stripped) is 20
   characters or longer, or 6 or longer and not a plain word
   (`[A-Za-z]+(?:['-][A-Za-z]+)?`).

Everything else is reported. `_scan_text` and `_plan_text` join their parts with a
blank line. Accepted misses are listed in the spec under Risks.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 sentences and placeholders raise no finding | prose cases in `tests/test_secret_scan.py` | pre-merge |
| O2 real-looking secrets still block | secret cases there, and `tests/test_review_gates.py` | pre-merge |
| O3 lens and rule agree | every case asserts both | pre-merge |

## Steps

1. Write `tests/test_secret_scan.py` (fake values built at run time; secret and
   prose cases, each run through `SecurityLens` and `run_rules`). Add
   `apps/backend/plan/review/secret_scan.py`. In `lenses/security.py` and
   `rules/engine.py` delete `_SECRET_PATTERNS`, call `find_secret` and join the
   scanned parts with a blank line; titles,
   severity and the 40-character detail stay → verify by the Tests below; the
   prose cases fail before the change.
   Deps: none
   Traps: no literal secret-shaped values in the repo; do not touch `tests/docker`.
   Skills: none
2. `docs/planning-and-trust.md`: after the `no-blocking-findings` bullet, say
   what the secret check skips. `CHANGELOG.md`: one line under Unreleased, Bug
   Fixes → verify by `git diff`.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

It ships with the next release. A plan already blocked stays blocked until it is
re-processed.

## Tests

`pytest tests/test_secret_scan.py tests/test_review_gates.py
tests/test_lens_gating.py tests/test_readiness_checks.py
tests/test_auth_lens_participles.py tests/test_content_trust_routing.py
tests/test_deployment_aware_planning.py -q` → all pass.
`ruff check` and `ruff format --check` on the new files → clean.

## Rollback

Revert the commit. No data or schema changes. Stored reviews change on the next
re-process.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_secret_scan.py` on dev, without the one test that needs the new module → 19 failed, 41 passed
- 1: `pytest tests/test_secret_scan.py` → 62 passed
- 1: `pytest` on every root test that names secrets, reviews, lenses, rules or gates → 3906 passed, 69 skipped, 34 failed; all 34 are in tests/test_pfactory_mcp_tools.py, which fails in the same large run on dev (35 failed) and passes alone on both
- 1: `ratchet_lint.py --base origin/dev` → no changed file regressed
- 1: `pytest` on the eight files named under Tests → 226 passed
- 1: `ruff format --check` on the new and edited files → 4 files already formatted
- 2: docs/planning-and-trust.md
- O1: `pytest tests/test_secret_scan.py` → 62 passed
- O2: `pytest tests/test_secret_scan.py tests/test_review_gates.py` → 71 passed
- O3: `pytest tests/test_secret_scan.py` → 62 passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 a six-character secret with punctuation at its edge falls under the length limit; the placeholder rule is worded two ways => rejected: within the accepted miss of values under six characters; the pattern in the spec is the rule
- agy-plan r1 F2 a test must name the real secret, not the sentence before it; lint covers the edited files too => fixed (tests/test_secret_scan.py)
- agy-plan r1 F3 keep the scan linear and closed on a missing value => fixed (apps/backend/plan/review/secret_scan.py)
- agy-diff r1: 2 findings
- agy-diff r1 F1 the API key case never matched, so api_key has no prose case => fixed (tests/test_secret_scan.py)
- agy-diff r1 F2 the planned test and lint runs are not in the evidence => fixed (plan/2026-12-25-1278-prose-not-a-secret.md)
