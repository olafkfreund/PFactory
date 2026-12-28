---
status: draft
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

`POST /api/plan/sessions/{id}/process` gains `text`, `expected_plan_hash` and
`expected_status`, and session answers gain `plan_hash`. Without the new fields nothing
changes. CFactory#723 uses this and is deployed after it. The manager does both steps.
PR to `dev`.

- `text` is parsed like an intake and replaces description, criteria and `raw_text`
  together. The title, channel, trust mark and repository stay.
- 422: `text` with `description` or `criteria`; an expected value without an edit.
- 409 on a mismatch: `{code: "plan_mismatch", message, status, plan_hash}`. The other
  409s keep a string `detail`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a caller can read an id of the plan's content | the `plan_hash` route test of step 1 | pre-merge |
| O2 new text replaces description, criteria and original text | the old-phrase and old-criterion test of step 1 | pre-merge |
| O3 a plan approved, emitted or edited after the read is left as it is, 409 | the race tests of step 1 | pre-merge |
| O4 nothing changes without the new fields | the existing files in the Tests command, unchanged | pre-merge |

## Steps

1. Test first, then code.
   - New `tests/test_plan_process_expected_version.py`. Import `svc`, `shared`, `store`,
     `url`, `_processed`, `_approve` from `tests/test_plan_row_writes_during_run.py`, as
     `tests/test_plan_discard_expected_status.py` does, and call the route function with
     `_guard_session` replaced. Cases:
     - a match plans the new text, status `processed`, new `plan_hash`, no approval;
     - approve after the read: 409 `plan_mismatch` with `approved`, approval still valid;
     - emitted or discarded after the read: 409 `plan_mismatch`, session unchanged;
     - an edit and re-process after the read: 409 with the current hash, the edit stays;
     - another replica on the shared store approves between this replica's read and its
       save: 409 (string), the approval stays;
     - a run holds the row: 409 (string), text unchanged;
     - after a match, a phrase and a criterion found only in the old text are in neither
       `raw_text`, `description` nor `criteria`;
     - title, `source_channel`, `content_trust` and `repo` stay;
     - blank `text`: 400, unchanged. The two 422 rules. An unknown status: 422.
     Run it on the unchanged code and record the failure.
   - `apps/backend/plan/service.py`: add `PlanMismatchError(PlanServiceError)` next to
     `StatusMismatchError` (line 537), with `status` and `plan_hash`, and to `__all__`.
   - `update_plan` (line 2070): add `text`, `expected_plan_hash`, `expected_status`. After
     the `source_artifacts` check and **before** `_refuse_final`, raise
     `PlanMismatchError` when a given value differs from `session.status` or
     `session.plan.compute_hash()`. Parse `text` with `plan.ingest.channels.ingest_text`
     where the criteria are validated, before anything is written; blank text or a parser
     `ValueError` is a `PlanInputError`. Then set the three fields from the parsed plan.
   - `plan_pipeline.py`: `_session_dict` (line 192) adds `plan_hash`; `PlanUpdateBody`
     (line 617) gets the fields and a validator; `process` (line 657) counts `text` as an
     edit, passes all three, and answers `PlanMismatchError` before `PlanServiceError`.
   → verify by the Tests command
   Deps: none
   Traps: `_refuse_final` first would answer without the code CFactory reads. Do not
   reformat `service.py`. No new ruff or mypy findings. Run tests with a temporary HOME.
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

None yet.

## Evidence

None yet.

## Review triage

None yet.
