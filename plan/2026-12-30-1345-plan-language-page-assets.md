---
status: approved
issue: 1345
tiers:
  1: "standard - one new rule in the language detection, with regression tests"
reviewers:
  - codex (diff)   # the implementer's blind spots
files:
  - plan/2026-12-30-1345-plan-language-page-assets.md
  - apps/backend/plan/recon/language_reconcile.py
  - tests/test_recon_change_mode.py
  - CHANGELOG.md
dependencies: []
---

# Plan: the scripts of a web page do not decide the language of a plan

## Why

A brief for a Python service with a page in "plain HTML, CSS and JavaScript" is read
as a JavaScript plan. The first language of a fixed list wins, and JavaScript comes
before Python. The testing task then names `.test.js` files, and the coder gets them.

## Proposed outcome

- **O1.** A plan that names another language or framework, and names JavaScript or
  TypeScript only in a list with both HTML and CSS, gets that other language.
- **O2.** A plan that names nothing else keeps JavaScript or TypeScript.

## Design

`detect_spec_language_signal` first reads the text without lists such as "HTML, CSS and
JavaScript". When that names no language, the script language of the list is the answer.
The list must name both HTML and CSS, so "JavaScript, and HTML is not supported" is not one.
A tool that several languages share still gives no answer, as today.

Rejected: a new order of the list (it only moves the problem to other pairs); counting
mentions (a page can be described at length).

The length of a word after a weak language name is bounded, so a very long word cannot
make the detection slow.

Risk: a page described with only HTML and JavaScript still counts as JavaScript, as
today. A plan that names a JavaScript backend only inside such a list, beside another
language, now gets the other language. An author can say "Node.js".

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the other language wins | tests/test_recon_change_mode.py | pre-merge |
| O2 a page alone keeps its language | tests/test_recon_change_mode.py | pre-merge |

## Steps

1. `apps/backend/plan/recon/language_reconcile.py` `detect_spec_language_signal`: the rule above, with tests and a changelog line → verify by `pytest tests/test_recon_change_mode.py tests/test_tfactory_block.py`
   Deps: none
   Traps: the text is not lowercased; the returned token is
   Skills: none

## Tests

The two files above, and every test that uses the detection.

## Rollback

Revert the commit.

## Deviations

None yet.

## Evidence

- 1: `pytest` on every test file that uses the detection → 346 passed
- 1 red: `pytest tests/test_recon_change_mode.py` with the new cases and the old code → 5 failed, 113 passed
- 1 red: the same file with the review's cases and the reviewed code → 4 failed, 119 passed
- O1: tests/test_recon_change_mode.py
- O2: tests/test_recon_change_mode.py

## Review triage

- codex r1: 5 findings
- codex r1 F1 "JavaScript, and HTML is not supported" is read as a page list => fixed (tests/test_recon_change_mode.py)
- codex r1 F2 names in backticks are not read as a page list => fixed (tests/test_recon_change_mode.py)
- codex r1 F3 a second script in the list still decides the language => fixed (tests/test_recon_change_mode.py)
- codex r1 F4 removing the list can join the words around it => fixed (tests/test_recon_change_mode.py)
- codex r1 F5 a very long word makes the weak rule slow, also before this change => fixed (tests/test_recon_change_mode.py)
