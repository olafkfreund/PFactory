---
status: approved
issue: 1316
spec: spec/2026-12-28-1316-process-expected-version.md
tiers:
  1: "heavy — concurrency: the check must hold against approve, emit and another replica"
  2: "light — API text and changelog"
reviewers:
  - codex (plan)   # look for a status writer the check does not cover
  - codex (diff)   # a provider other than the implementer
files:
  - intent/2026-12-28-1316-process-expected-version.md
  - spec/2026-12-28-1316-process-expected-version.md
  - plan/2026-12-28-1316-process-expected-version.md
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_plan_process_expected_version.py
  - openapi.yaml
  - CHANGELOG.md
dependencies: []
---

# Plan: re-process a plan with new text only in the version the caller read (#1316)

`POST /api/plan/sessions/{id}/process` gains `text` and `expected_version`, and session
answers gain `plan_version`. Without the new fields nothing changes. CFactory#723 uses this
and is deployed after it. The manager does both steps. PR to `dev`.

- `plan_version` is a SHA-256 over the status, the canonical content, `raw_text` and the
  stored review with its approval.
- The version is checked and the text replaced inside the admitted run, under its grant, so
  no other write fits between the check, the edit and the run.
- `text` is parsed like an intake and replaces description, criteria and `raw_text`
  together. The title, channel, trust mark and repository stay.
- 422 unless `text` and `expected_version` come together and without the older fields.
- 409 on another version: `{code: "plan_mismatch", message, status, plan_version}`. The
  other 409s keep a string `detail`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a caller can read an id of the plan's content | the version tests of step 1 | pre-merge |
| O2 new text replaces description, criteria and original text | the parser-output test of step 1 | pre-merge |
| O3 a plan approved, emitted or edited after the read is left as it is, 409 | the race tests of step 1 | pre-merge |
| O4 nothing changes without the new fields | the existing files in the Tests command, unchanged | pre-merge |

## Steps

1. Test first, then code.
   - New `tests/test_plan_process_expected_version.py`. Import `svc`, `shared`, `store`,
     `url`, `_processed`, `_approve` from `tests/test_plan_row_writes_during_run.py`, as
     `tests/test_plan_discard_expected_status.py` does. Cases:
     - a match plans the new text: status `processed`, a new version, no approval; the
       saved description, ordered criteria and `raw_text` equal the parser's output; title,
       `source_channel`, `content_trust` and `repo` stay;
     - the version is equal after a reload and on a second replica, and differs after a
       Gherkin comment only in `raw_text`, an edit, an approval, a waiver and a new review;
     - approved, emitted, discarded or edited after the read: 409 `plan_mismatch`, the
       session unchanged, the job row back at the session's status;
     - A is paused before admission while B revises and approves: A gets 409 and B's
       approval stays;
     - approve and emit start right after A's check, in memory and on a shared store: they
       are refused, and A's text is what gets reviewed;
     - a run holds the row: 409 (string), text unchanged;
     - blank text and text the parser refuses: 400, unchanged. The 422 rules through the
       HTTP test client of `tests/test_plan_process_updates_route.py` (line 151).
     Run it on the unchanged code and record the failure.
   - `apps/backend/plan/service.py`: add `PlanMismatchError(PlanServiceError)` next to
     `StatusMismatchError` (line 537), with `status` and `plan_version`, and to `__all__`;
     add `plan_version(session)`.
   - `process_async` (line 2433), `_durable_admit` (line 2502) and `process` (line 2215):
     pass an optional `(text, expected_version)` through. Parse the text in `process_async`
     before admission; blank text or a parser `ValueError` is a `PlanInputError`.
   - `process`: with a revision, before the `_FINAL_STATUSES` check, call a new
     `_apply_revision` under `_emit_lock` and `@_one_action_at_a_time`. It reads the session
     again, raises `PlanMismatchError` on another version after `_mirror(session)`, else
     sets the three fields, clears `review` and sets `processing`.
   - `plan_pipeline.py`: `_session_dict` (line 192) adds `plan_version`; `PlanUpdateBody`
     (line 617) gets the fields and a validator; `process` (line 657) passes them and
     answers `PlanMismatchError` before `PlanServiceError`.
   → verify by the Tests command
   Deps: none
   Traps: `process_async` calls `_refuse_final` before admission: with a revision an emitted
   or discarded session must answer `plan_mismatch` there too. `_durable_admit` marks a row
   failed when `process` raises: a mismatch must not. Do not reformat `service.py`. No new
   ruff or mypy findings. Run tests with a temporary HOME.
   Skills: none
2. `openapi.yaml` (`/process`, line 132, and the session answer) and one line under
   Unreleased in `CHANGELOG.md`.
   → verify by loading the YAML
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

1. Release and deploy PFactory before CFactory#723, with the owner's OK.

## Tests

`pytest tests/test_plan_process_expected_version.py tests/test_plan_process_updates_route.py tests/test_plan_row_writes_during_run.py tests/test_plan_stale_write.py tests/test_plan_final_sessions.py tests/test_plan_service_durable_state.py tests/test_plan_actions_off_loop.py tests/test_plan_discard_expected_status.py`
passes with a temporary `HOME`.

## Rollback

Revert the PR. No data or schema change. CFactory then answers `pfactory_too_old`.

## Deviations

- Step 1: the version also has the criteria as a list, because `canonical_content` joins them in
  lines and two different sets could look the same.
- Step 1: a revision also replaces `source_format`, so it stays true for the new text.
- Step 1: `apps/web-server/tests/test_project_authz_routes.py` is not in `files:`. Two of its tests
  use fake sessions without a plan, so they now also fake `plan_version`.

## Evidence

- 1 red: `pytest tests/test_plan_process_expected_version.py` → 50 failed, 12 passed, on the unchanged code
- 1: `pytest tests/test_plan_process_expected_version.py` → 62 passed
- 1: `pytest tests/test_*.py` → 7128 passed, 60 skipped, 4 failed; run over 40 processes at once. The 4 (`test_agent_env_sites.py`, `test_memory_lock.py`, `test_remote_control_wiring.py`) pass alone, here and on dev: `pytest` on the three files → 24 passed
- 1: `ruff check` on the two source files → 37 findings, the same as dev
- 1 red: `pytest tests/test_plan_process_expected_version.py` → 8 failed, the new tests for the review findings, on c7018c53
- 1: `pytest` on the eight files of the Tests command → 418 passed, 5 skipped, with the review fixes
- 1: `git commit` hook, the serial suite → 7097 passed, 59 skipped, 0 failed, at 5399ec50; the run before it stopped at one elapsed-time test whose name was not kept
- 1: 5399ec50
- 2: `python -c "yaml.safe_load(open('openapi.yaml'))"` → loads, `PlanSession` has `plan_version`
- O1: `pytest tests/test_plan_process_expected_version.py` → 62 passed, the version tests among them
- O2: `pytest tests/test_plan_process_expected_version.py` → 62 passed, the parser-output test among them
- O3: `pytest tests/test_plan_process_expected_version.py` → 62 passed, the race tests among them
- O4: `pytest tests/test_plan_process_updates_route.py` and the six other files of the Tests command → 343 tests, none failed

## Review triage

- codex-plan r1: 5 findings
- codex-plan r1 F1 [blocker] A run can plan another caller's edit and replace its approval => fixed (spec/2026-12-28-1316-process-expected-version.md)
- codex-plan r1 F2 [blocker] plan_hash leaves out raw_text => fixed (spec/2026-12-28-1316-process-expected-version.md)
- codex-plan r1 F3 The action lock does not keep emit and stage changes out => fixed (spec/2026-12-28-1316-process-expected-version.md)
- codex-plan r1 F4 A newer approval or review leaves both expected values unchanged => fixed (spec/2026-12-28-1316-process-expected-version.md)
- codex-plan r1 F5 The O2 test passes when the fields are emptied => fixed (plan/2026-12-28-1316-process-expected-version.md)
- codex-diff r1: 6 findings
- codex-diff r1 F1 [blocker] Without a job store a concurrent edit can get in during the run => rejected: only development runs without a job store, and there every plan run has this gap already; production has the store
- codex-diff r1 F2 [blocker] The version is computed after the answer, so it can name newer text => fixed (5399ec50)
- codex-diff r1 F3 Criteria joined by newlines can give two sets one version => fixed (5399ec50)
- codex-diff r1 F4 New text is parsed on the event loop => fixed (5399ec50)
- codex-diff r1 F5 A revision keeps the old source_format => fixed (5399ec50)
- codex-diff r1 F6 The race tests do not act from another replica => fixed (5399ec50)
