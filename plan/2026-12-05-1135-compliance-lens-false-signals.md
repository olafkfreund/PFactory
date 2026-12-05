---
status: approved
issue: 1135
spec: spec/2026-12-05-1135-compliance-lens-false-signals.md
coders:
  1: claude   # wave rule: Fable-only team, the implementer member takes every step
  2: claude   # wave rule: Fable-only team, the implementer member takes every step
  3: claude   # wave rule: Fable-only team, the implementer member takes every step
tiers:
  1: "standard — new regression tests for a review gate, about 90 lines in three test files"
  2: "standard — two regex edits in a compliance gate, 8 lines, guarded by the step 1 tests"
  3: "light — run the existing checks, no edits"
reviewers:
  - codex (plan)   # read-only review of this draft before approval
  - codex (diff)   # read-only review of the diff against this plan, other provider than the coder
files:
  - apps/backend/plan/review/lenses/compliance.py   # lines 69-76 only
  - tests/test_compliance_lens.py                   # new tests after line 175
  - tests/test_readiness_jurisdictions.py           # one new test after line 79
  - tests/test_compliance_contract.py               # one new test after line 89
  - plan/2026-12-05-1135-compliance-lens-false-signals.md   # Deviations, Evidence, Review triage
dependencies: []
---

# Plan: compliance lens must not read "error message" or "regex matching" as personal data

## Approved decisions (from the spec)

- **Problem.** In `apps/backend/plan/review/lenses/compliance.py`, `_CONTACT_RE` matches any
  "message/messages/messaging" and `_PROFILING_RE` matches any "match/matching/matches/matched".
  A word-frequency CLI plan saying "prints an error message" or "regex matching" is therefore
  treated as processing personal data and gets blocking age and jurisdiction findings
  (PFactory#1135, found by Factory#3882 session 288).
- **Fix.** Change only the two patterns at lines 69-76. Remove the bare `messag(?:es?|ing)` and
  the bare `match(?:ing|es|ed)?` alternatives and replace them with forms that name users or an
  algorithm. Keep every other alternative.
- **One edit fixes every symptom.** The two constants are used only in this file: rules at lines
  277 and 291, `detect_data_classes` at 349-350, `processes_personal_data` at 365, `is_social`
  at 500. Outside callers go through functions:
  `apps/backend/plan/review/readiness/checks.py:971-974` (`jurisdictions-declared` calls
  `processes_personal_data`) and `apps/backend/plan/emit/compliance_block.py:77`
  (`detect_data_classes`). Do not edit either file.
- **Do not touch** `_PERSONAL_RE`, `_LOCATION_RE`, `_STORE_RE`, any `*_OK_RE` escape pattern, or
  the clause-classifier table (around lines 423-439).
- **Known limits, accepted.** "pattern matching algorithm" and "patterns and their matches"
  still trip profiling. A plan whose only signal is "users can send messages" no longer trips
  contact. `accounts?`, `profiles?`, `geo\w*`, `chat`, `connect with` stay broad. None is fixed
  here.
- **Known limit, accepted: matches across fields.** `scan_text` joins title, description and
  criteria with newlines and `\s+` matches a newline, so a field ending in "message" followed by
  a field starting with "Friends" still reads as "message friends". The patterns behaved this
  way before this change, and replacing `\s+` would stop matching phrases wrapped across lines
  in real prose. Not fixed here.
- **Existing tests stay unchanged and green**, including `SOCIAL_SPEC`
  (`tests/test_compliance_lens.py` lines 31-37) and `test_social_spec_raises_every_expected_finding`.

## Steps

1. `tests/test_compliance_lens.py`: add the tests below after
   `test_processes_personal_data_detection` (ends at line 175), before the
   `test_declared_jurisdictions_...` test at line 178. No import change is needed:
   `compliance_module`, `processes_personal_data`, `_plan`, `_run`, `_titles` and `pytest` are
   already in the file.

   ```python
   # ── technical "message"/"match" wording is not a personal-data signal (#1135) ──

   _WORDFREQ_PHRASES = [
       "prints an error message",
       "the output matches the spec",
       "regex matching",
       "pattern matching",
   ]


   @pytest.mark.parametrize("phrase", _WORDFREQ_PHRASES)
   def test_technical_message_and_match_wording_is_not_personal_data(phrase: str) -> None:
       plan = _plan(title="wordfreq CLI", description=f"The tool {phrase}.", criteria=[])
       assert not processes_personal_data(plan)
       assert compliance_module.detect_data_classes(compliance_module.scan_text(plan)) == []


   def test_word_frequency_cli_plan_gets_no_compliance_finding() -> None:
       """The Factory#3882 session-288 plan: a stdlib CLI with no personal data."""
       plan = _plan(
           title="wordfreq: deterministic word-frequency CLI",
           description=(
               "A stdlib-only CLI that reads a text file and prints the top N words by "
               "frequency. Tokenisation uses regex matching; pattern matching is "
               "case-insensitive."
           ),
           criteria=[
               "The output matches the spec for the sample fixture",
               "A missing file prints an error message and exits 2",
           ],
       )
       score = _run(plan)
       assert score.findings == []
       assert score.score == 1.0
       assert not score.blocking


   @pytest.mark.parametrize(
       ("phrase", "data_class"),
       [
           ("direct messages", "user-contact"),
           ("in-app messaging", "user-contact"),
           ("private messages", "user-contact"),
           ("messages between users", "user-contact"),
           ("users can message each other", "user-contact"),
           ("matching algorithm", "profiling"),
           ("matched with other people", "profiling"),
           ("matchmaking", "profiling"),
       ],
   )
   def test_user_qualified_message_and_match_wording_still_signals(
       phrase: str, data_class: str
   ) -> None:
       plan = _plan(title="x", description=f"The app has {phrase}.", criteria=[])
       assert processes_personal_data(plan)
       assert data_class in compliance_module.detect_data_classes(compliance_module.scan_text(plan))
   ```

   `tests/test_readiness_jurisdictions.py`: add after `test_not_applicable_without_personal_data`
   (lines 71-79; its last line is `assert r.status == "not_applicable"` at line 79). Insert the
   new test after that assertion, before `test_hard_failure_blocks_and_a_waiver_clears_it`, so
   the existing test keeps its assertion. It proves the readiness hard failure from the issue is
   gone:

   ```python
   def test_not_applicable_for_technical_message_and_match_wording() -> None:
       """A CLI's "error message" and "regex matching" are not personal data (#1135)."""
       r = _result(
           _plan(
               "A stdlib-only CLI that prints the top N words. Tokenisation uses regex "
               "matching; pattern matching is case-insensitive.",
               title="wordfreq: deterministic word-frequency CLI",
               criterion="A missing file prints an error message and the output matches the spec",
           )
       )
       assert r.status == "not_applicable"
   ```

   `tests/test_compliance_contract.py`: add after
   `test_never_ran_is_distinguishable_from_found_nothing` (ends at line 89). It proves the
   emitted contract carries no data class for the same plan:

   ```python
   def test_technical_message_and_match_wording_emits_no_data_class() -> None:
       """A CLI's "error message" and "regex matching" are not personal data (#1135)."""
       plan = _plan(
           "A stdlib-only CLI that prints the top N words. Tokenisation uses regex "
           "matching; pattern matching is case-insensitive.",
           title="wordfreq: deterministic word-frequency CLI",
           criteria=("A missing file prints an error message", "The output matches the spec"),
       )
       block = build_compliance_block(plan, run_gates(plan, _epic()))
       assert block["available"] is True
       assert block["obligations"] == []
       assert block["data_classes"] == []
   ```

   → verify by
   `apps/backend/.venv/bin/python -m pytest tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_jurisdictions.py -q`:
   before step 2 exactly 8 tests fail and every existing test passes. The 8 are: the 4
   parametrized technical phrases, the word-frequency lens test, the readiness test, the contract
   test, and the positive case `matchmaking`. `matchmaking` is red on purpose: the current
   pattern misses it (the closing `\b` stops `match` inside the longer word) and step 2 adds it
   as a new signal. The other 7 positive cases pass before and after. Record the failing output
   as the red evidence.
   Deps: none
   Traps: run pytest from the worktree root (`tests/conftest.py` sets the backend import path). The
   worktree has no `apps/backend/.venv`: symlink it with
   `ln -sfn /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv apps/backend/.venv` and do
   not `git add` the link. Keep the `_plan` title free of signal words: the default title is
   "MyFriends mobile app", which is harmless, but the default description is `SOCIAL_SPEC`, so
   always pass `description=`. Do not commit this step alone: the pre-commit hook runs the whole
   test suite with `-x` and would stop on the red tests; commit steps 1 and 2 together.

2. `apps/backend/plan/review/lenses/compliance.py:69-76`: replace the two patterns with exactly:

   ```python
   _PROFILING_RE = re.compile(
       r"(?i)\b(matchmaking|matching\s+algorithms?|"
       r"match(?:ing|es|ed)?\s+(?:with\s+)?(?:other\s+)?(?:users|people|friends|members)|"
       r"(?:their|your)\s+matches|recommend\w*|suggest(?:ed|ions?)?\s+"
       r"(?:people|friends|users)|personali[sz]\w+|ranking\s+algorithm)\b"
   )
   _CONTACT_RE = re.compile(
       r"(?i)\b(chat|direct\s+messages?|dms?|(?:in[\s-]app|private)\s+messag(?:es?|ing)|"
       r"messag(?:es?|ing)\s+(?:to\s+)?(?:each\s+other|other\s+users|friends)|"
       r"messages\s+between\s+(?:users|people|friends|members)|messaging\s+(?:apps?|features?)|"
       r"user[\s-]to[\s-]user|connect\s+with|friend\s+requests?|contact\s+(?:other\s+)?users)\b"
   )
   ```

   → verify by
   `apps/backend/.venv/bin/python -m pytest tests/test_compliance_lens.py tests/test_compliance_contract.py -q`:
   all pass (83 existing plus 14 new = 97).
   Deps: 1
   Traps: both patterns are wrapped in `\b(...)\b`, so an alternative ending in a word stem
   cannot match its inflected form (the #800 note at lines 82-91); keep `algorithms?`, `apps?`,
   `features?` as written. Lines are limited to 100 characters by ruff. Touch nothing below line
   76: after the edit, `git diff -- apps/backend/plan/review/lenses/compliance.py` (working tree
   against the branch head) must show one hunk covering lines 69-76 only. Never revert anything
   that is already committed on the branch or on `origin/dev`.

3. No file: run the full checks → verify by
   `apps/backend/.venv/bin/python -m pytest tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_*.py -q`
   (172 passed: 157 on `origin/dev` plus the 15 new, counted with the parametrized cases; if the
   number differs because `origin/dev` moved, the rule is zero failures). Then
   `apps/backend/.venv/bin/ruff format --check` on the four changed files must report all four
   already formatted, and `apps/backend/.venv/bin/ruff check` on the same four files must report
   no violation other than the one that exists today: `I001` (unsorted imports) at
   `tests/test_compliance_lens.py:14`. Leave that one alone; it is outside this issue and the
   repo's lint ratchet only forbids new violations. Then commit steps 1 and 2 in one commit
   `fix(review): require user context for message and match compliance signals (#1135)` and let
   the pre-commit hook run in full.
   Deps: 1, 2
   Traps: never skip hooks (`--no-verify` is forbidden). The hook finds the main checkout's venv
   by itself through `scripts/resolve_backend_venv.sh`. Never use `git stash` or
   `git worktree prune`; never edit the main clone at `/mnt/code/Source-home/GitHub/PFactory`.
   Commit trailers must be the two lines given for this wave (`Co-Authored-By: Claude Fable 5.2`
   and `Claude-Session:`). Do not merge the PR.

## Post-merge

1. None for the owner. The fix reaches the cluster with the next PFactory release; re-running
   Factory#3882 session 288 after that release should show no compliance finding.

## Tests

- `apps/backend/.venv/bin/python -m pytest tests/test_compliance_lens.py tests/test_compliance_contract.py -q`
  → 97 passed (83 before the change).
- `apps/backend/.venv/bin/python -m pytest tests/test_readiness_jurisdictions.py -q` → all pass,
  including the new not-applicable case.
- The pre-commit hook's full suite (`-m "not slow and not integration"`) → passes.

## Rollback

Revert the single fix commit. No data, schema, contract or deployment change is involved.

## Draft review

Codex plan review, `codex exec --sandbox read-only`, 2026-12-05, two rounds (the limit). Review
output is advice only; it approved nothing.

Round 1: NOT READY, 4 findings and 1 refuted claim, all confirmed against the code and fixed in
this plan:

- Red count was wrong (5 stated, 6 real): `matchmaking` is a new signal and fails before step 2.
  Fixed: step 1 now states 8 red tests and names them.
- The test snippet failed `ruff format --check`, and `ruff check` reports an existing `I001`.
  Fixed: the assertion is on one line; step 3 names the existing `I001` and leaves it alone.
- The word-frequency test did not assert the readiness result or the emitted `data_classes`.
  Fixed: one test added in each of `tests/test_readiness_jurisdictions.py` and
  `tests/test_compliance_contract.py`.
- "Revert anything outside lines 69-76 in `git diff origin/dev`" could undo other work. Fixed:
  the check is now the working-tree diff of the one file.
- Refuted claim: `tests/pytest.ini` does not set the import path; `tests/conftest.py` does. Fixed.

Round 2: NOT READY, 2 findings; the five round-1 items were confirmed fixed.

- Confirmed, fixed: the readiness insertion point "after line 78" would have split the existing
  test from its assertion at line 79. Step 1 now says after line 79 and names the assertion.
- Confirmed, accepted as a limit: a phrase can match across two plan fields because `scan_text`
  joins them with newlines ("Print an error message" + "Friends is the sample file"). This
  behaviour predates the change; it is recorded under the approved decisions as a known limit.

Not verified by Codex: the full test suite and the commit hook (its sandbox is read-only). The
planner ran the plan's snippets in a scratch copy of the tree: 8 red before step 2, then 97
passed in the two compliance files and 172 with `tests/test_readiness_*.py`; `ruff format
--check` clean on the four files; `ruff check` reports only the existing `I001`.

## Deviations

- Step 1 trap said to symlink `apps/backend/.venv` from the main clone. The first commit attempt
  failed in the pre-commit hook on an unrelated test:
  `tests/test_mcp_remote_session_key.py::test_post_from_another_key_is_refused`,
  `TypeError: Server.__init__() got an unexpected keyword argument 'on_list_tools'`. Cause: the
  main clone's venv has `mcp 1.27.2`, while `apps/web-server/requirements.txt` on `dev` needs
  `mcp>=2.0` (#946). The shared venv was left alone because other teams use it. Instead the
  worktree got its own gitignored venv, built with the CI steps (`uv venv`, the three
  requirements files, the pinned ruff and mypy, the type stubs). No code or test differs from
  the plan.

- Review follow-up on steps 1 and 2. `A direct messaging service` still returns `False` from
  `processes_personal_data` and `[]` from `detect_data_classes`. Step 2 prescribes the exact
  regex, so extending it and adding a positive case to step 1 need the owner's approval.
  Red baseline: `PYTHONPATH=apps/backend apps/backend/.venv/bin/python -` with a neutral
  `NormalizedPlan` containing that description and no criteria. One assertion expecting
  `(True, ['user-contact'])` failed with `(False, [])` (exit 1).
- Review follow-up on session 288. Re-gate retains stored lens findings and keeps the prior hard
  jurisdiction failure. Clarifying that the owner must rerun the full compliance review requires
  updating `## Post-merge`. `PYTHONPATH=apps/backend apps/backend/.venv/bin/python -` with a
  synthetic CLI plan containing `error message` and a stored review generated under the old
  contact signal reproduced both readiness statuses. A fresh review gave `not_applicable` and
  `pass`. Refreshing the stored review gave `fail` and `fail` (one assertion passed, exit 0).
- Step 3 follow-up checks. `apps/backend/.venv/bin/python -m pytest tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_*.py -q`
  → 172 passed (exit 0). `apps/backend/.venv/bin/ruff check apps/backend/plan/review/lenses/compliance.py tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_jurisdictions.py`
  → one existing `I001` at `tests/test_compliance_lens.py:14` (exit 1).

## Evidence

Implementer run, 2026-12-05, in the team worktree on `fix/1135-compliance-lens-false-signals`:

- Step 1 (red, before step 2):
  `pytest tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_jurisdictions.py -q`
  → 8 failed, 96 passed (exit 1). The 8 are the ones the step names: 4 technical phrases, the
  word-frequency lens test, the readiness test, the contract test and `matchmaking`.
- Step 2: `pytest tests/test_compliance_lens.py tests/test_compliance_contract.py -q` → 97 passed
  (exit 0). `git diff -- apps/backend/plan/review/lenses/compliance.py` shows one hunk, lines
  69-80 of the new file (the two patterns only).
- Step 3:
  `pytest tests/test_compliance_lens.py tests/test_compliance_contract.py tests/test_readiness_*.py -q`
  → 172 passed (exit 0). `ruff format --check` on the four files → 4 files already formatted
  (exit 0). `ruff check` on the four files → only the existing `I001` at
  `tests/test_compliance_lens.py:14` (exit 1, as the plan expects).

## Review triage

None yet.
