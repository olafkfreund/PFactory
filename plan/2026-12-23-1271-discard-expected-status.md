---
status: approved
issue: 1271
spec: spec/2026-12-23-1271-discard-expected-status.md
tiers:
  1: "heavy — concurrency: the check must hold against approve and emit"
  2: "light — documentation"
reviewers:
  - agy (plan)  # look for a status writer the locks do not cover
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-23-1271-discard-expected-status.md
  - spec/2026-12-23-1271-discard-expected-status.md
  - plan/2026-12-23-1271-discard-expected-status.md
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_plan_discard_expected_status.py
  - openapi.yaml
  - CHANGELOG.md
dependencies: []
---

# Plan: discard a plan session only when its status is the expected one (#1271)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

`POST /api/plan/sessions/{id}/discard` takes an optional `expected_status`. It is checked while
the locks that approve and emit use are held. Without it nothing changes.

- A mismatch is 409 with `detail = {code: "status_mismatch", message, status, expected_status}`.
  The other 409s keep a string `detail`.
- An already discarded session stays a 200 no-op, whatever status is expected.
- An unknown status value is 422.
- CFactory (later) sends the `status` it read as `expected_status`. An older PFactory answers
  422 to it, so PFactory is deployed first.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 a session approved after the caller's read stays approved, discard answers 409 | the race tests (approve, emit, sweep) in `tests/test_plan_discard_expected_status.py` | pre-merge |
| O2 without the field discard is unchanged | the two `test_without_the_field_*` tests and `tests/test_plan_discard.py` | pre-merge |
| O3 the two 409 reasons differ | the object and string `detail` assertions | pre-merge |
| O4 an unknown status is refused | `test_an_unknown_status_is_rejected` and `test_every_session_status_can_be_expected` | pre-merge |

## Steps

1. Test first, then code.
   - Add `tests/test_plan_discard_expected_status.py`. It imports the `svc`, `shared`, `store`
     and `url` fixtures and `_processed`, `_approve` from
     `tests/test_plan_row_writes_during_run.py`, and calls the route function. Cases: approve
     then discard expecting `processed` (409 object, still approved); another replica approves
     just before `_holding_row` (same); `_emit_lock` held (string 409); row held by a run
     (string 409); matching status discards and a retry is a no-op; no field discards an
     approved session and does not take the emit lock; another replica discards just before the
     hold (200 no-op); the sweep's check is followed by an approve (stays approved); unknown value
     fails validation with `literal_error`; the literal has all ten values. See the new
     behaviour fail first.
   - `apps/backend/plan/service.py`: add `StatusMismatchError(PlanServiceError)` after
     `StaleSessionError`, with `status` and `expected`, and add it to `__all__`.
   - Same file: `discard(..., expected_status: str | None = None)` keeps the decorator and the
     docstring, and calls a new `_discard` with the old body inside
     `nullcontext() if expected_status is None else self._emit_lock(session_id)`.
   - In `_discard`, first thing inside `with self._holding_row(session):`, when a status is
     expected: `session = self.get(session_id)`, return it if it is `discarded`, and raise
     `StatusMismatchError` if its status differs.
   - Same file: `discard_stale_ingested` passes `expected_status="ingested"`.
   - `plan_pipeline.py`: add the `KnownStatus` literal (ten values, see the spec), the field on
     `DiscardBody`, pass it to the service, and answer `StatusMismatchError` with the object
     detail. Catch it before `PlanServiceError`.
   → verify by the Tests command.
   Deps: none
   Traps: do not reformat `service.py`; no new ruff findings; run tests with a temporary HOME.
   Skills: none
2. `openapi.yaml`: add the `/api/plan/sessions/{session_id}/discard` path with the body, the
   enum and both 409 shapes. `CHANGELOG.md`: one line under Unreleased, Bug Fixes.
   → verify by loading the YAML.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

None. It reaches users with the next PFactory release, before CFactory starts to send the field.

## Tests

`pytest tests/test_plan_discard_expected_status.py tests/test_plan_discard.py tests/test_plan_routes_conflict.py tests/test_plan_row_writes_during_run.py tests/test_plan_session_store_failure.py`
all pass, with a temporary `HOME`. Not `tests/docker`.

## Rollback

Revert the commit. No data or schema changes.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_plan_discard_expected_status.py` with the code of dev → 14 failed, 4 passed
- 1: 26207b97
- 1: `pytest` over all files directly in tests/, in two parts → 6654 passed, 61 skipped, 1 xpassed
- 2: openapi.yaml
- 2: CHANGELOG.md
- O1: `pytest tests/test_plan_discard_expected_status.py` → 18 passed
- O2: `pytest tests/test_plan_discard_expected_status.py` → 18 passed
- O3: `pytest tests/test_plan_discard_expected_status.py` → 18 passed
- O4: `pytest tests/test_plan_discard_expected_status.py` → 18 passed

## Review triage

- agy-plan r1: 0 findings
- agy-diff r1: 0 findings
