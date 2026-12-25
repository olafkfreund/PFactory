---
status: approved
issue: 1296
tiers:
  1: "standard — local new logic with a regression test"
  2: "light — changelog and guide text"
reviewers:
  - agy (plan)   # independent read of the design
  - agy (diff)   # independent read of the change
files:
  - plan/2026-12-25-1296-emit-resume-scope.md
  - apps/backend/plan/service.py
  - tests/test_emit_resume_scope.py
  - guides/shipping.md
  - CHANGELOG.md
dependencies: []
---

# Plan: a resumed emit reuses only issues made for this plan and repository (#1296)

Draft: the choices below are recommendations for the manager.

## Why

`PlanService._emit` (`apps/backend/plan/service.py`) reuses the epic number and
`emit_result["child_numbers"]` of an earlier attempt. Children are matched by
`child.key` only (`emit/github_emitter.py`), and keys (`C1`, `C2`, `TEST`,
`CICD`) repeat between plans. Nothing compares the plan or the repository.

Confirmed with a stand-in provider: a partial emit made the epic and `C1`. The
criteria were then edited, the plan processed and approved again, and emitted.
The new `C1` ("An admin can export all users as CSV") was not created and was
recorded as the old `C1` issue. The same happens when the second emit names
another repository: the old repository's numbers are reused there.

Which paths still reach this after #1274 (only `emitted` and `discarded` are
final):

- A partial emit leaves the session `approved`. Editing it (`update_plan`) or
  processing it again is allowed. Reachable.
- A partial emit, then an emit to another repository. Reachable.
- An `emitted` session: it cannot be planned again or discarded. Without a shared
  store it can still be emitted to another repository. Reachable there. With a
  shared store `emit` returns the stored record and creates nothing.

Another repository is reachable only for a session with no recorded repository
(`session.repo`), or for a direct caller of the service: the emit route answers
404 when `session.repo` names a different one.

## Proposed outcome

- **O1.** A live emit of a changed plan creates and reuses nothing; it is refused, and a dry run shows the same message.
- **O2.** A live emit to another repository than the one holding the session's issues is refused.
- **O3.** An interrupted emit of the same plan resumes and creates each issue once, also for a session stored before this change.

## Design

- A live emit stores `plan_hash` in `emit_result`: a SHA-256 of the epic title and
  body and each child's key, title, body and acceptance criteria. These are what
  the issues are written from. Labels and the meta block are left out, so a
  re-approval alone does not change it.
- The repository is already stored in `session.emit_repo`. Both sides are
  compared without case, URL scheme, user, port, `github.com/`, trailing `/` or
  `.git`; a leading `github:` is dropped (the qualified spelling `repo_ref.py`
  reads as GitHub), and any other `host:owner` counts as `host/owner`. Before
  #1099 the route stored the caller's spelling.
- A session with no recorded repository (`emit_repo` is `None` or empty, stored
  before #1775) matches any repository: it resumes, and an `emitted` one on a
  shared store still returns its record.
- With a shared store, `emit` returns the stored record of an `emitted` session
  only for the same repository. Another one goes on to `_emit` and is refused.
- On a mismatch the live emit raises `PlanServiceError` before any issue is
  created. The dry run adds the message to `errors` (the panel already shows
  them). A lost record (#1273) keeps its own message first.
- A dry run and a refused emit keep the stored `plan_hash`, as they keep the
  numbers.
- Old sessions (no `plan_hash`): the repository is checked, the plan is not. The
  issues are taken to belong to the current plan and the resume works as before.
  The resume then stores the current hash. A session whose plan had already
  changed before this fix cannot be detected.

Rejected:

- Let an `emitted` session on a shared store keep returning its record for
  another repository. Nothing is created, but the person is not told, and the two
  stores behave differently.

- Create a fresh epic and children on a mismatch. In the same repository this
  leaves two epics for one session, and the old one is no longer recorded.
- Refuse edit and process after a partial emit. It needs a guard on each path,
  and it blocks a re-run that yields the same issues.
- Match children by title. It still mixes two epics.

For a session that is not `emitted`, both messages say to discard it before
submitting the plan again: intake returns the same session until it is
discarded. An `emitted` session cannot be discarded, so its other-repository
message says to submit the plan as a new session. The new session starts from
the original documents, so edits made with `update_plan` must be made again.

Risk: during a rolling deploy or after a rollback, old code writes
`emit_result` without `plan_hash`. That session is then treated as an old one.

Risk: after a partial emit, a re-plan that changes the issues ends the session
for emitting. The message says what to do. The hash uses four fixed child fields,
so a new field on `ChildIssue` does not invalidate stored hashes.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 changed plan is refused, a dry run says so, and neither changes the stored `plan_hash` | `test_emit_after_a_new_plan_reuses_nothing_and_is_refused` (dry run, then refused live emit), `test_a_killed_emit_still_records_the_plan_version`, `test_every_text_an_issue_is_written_from_changes_the_hash` | pre-merge |
| O2 other repository is refused | `test_emit_to_another_repository_is_refused`, `test_an_emitted_session_does_not_move_to_another_repository`, `test_the_ssh_form_of_another_host_is_compared_with_its_host` | pre-merge |
| O3 resume makes no duplicates, also without a stored `plan_hash` or `emit_repo` | `test_an_interrupted_emit_resumes_without_duplicates` (`old-record`: no hash), `test_a_session_with_no_recorded_repository_still_emits`, `test_an_older_spelling_of_the_same_repository_resumes` | pre-merge |

## Steps

1. `apps/backend/plan/service.py`, with the new `tests/test_emit_resume_scope.py`:
   - Above `_refuse_final` (line 957) add `_other_repo(stored, repo)` (the
     comparison in Design; `False` when `stored` is `None` or empty),
     `_plan_hash(epic)` (`json.dumps` of
     `[epic_title, epic_body]` plus `[key, title, body, acceptance_criteria]` per
     child, SHA-256; `hashlib` and `json` are imported) and
     `_stale_reuse(session, plan_hash, repo) -> str`. It returns a message when
     `_other_repo(session.emit_repo, repo)`, or when
     `(session.emit_result or {}).get("plan_hash")` is neither `None` nor
     `plan_hash`; else `""`.
     The other-repository message for an `emitted` session does not say to
     discard it.
   - In `emit`, the shared-store early return also needs
     `not _other_repo(current.emit_repo, kwargs["repo"])`.
   - In `_emit` (line 3991), after the lost-record block and before
     `_save_progress` (line 4050): compute `plan_hash`, set
     `stale = "" if existing_epic is None else _stale_reuse(...)`, and raise
     `PlanServiceError(stale)` when not a dry run.
   - In `_save_progress` and in `record`, add `"plan_hash": plan_hash` to the
     dumped result. Where `result.epic_number is None`, set it back to
     `prior.get("plan_hash")`.
   - Replace the `if lost:` append with
     `result.errors.extend(e for e in (lost, stale) if e)`.

   Verify with the commands under Tests.
   Deps: none
   Traps: `tests/test_emit_dry_run_record.py` reads `errors[0]` as the
   lost-record message, so `lost` stays first. With a shared store `svc.get()`
   returns a copy: a test saves changes with `svc._save`.
   Skills: none
2. `guides/shipping.md` "Emitting again" (line 187): state when a repeated emit is
   refused, what to do, and what a session stored before this change does.
   `CHANGELOG.md`, Unreleased, Bug Fixes: one entry. No API schema changes.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

None.

## Tests

- `pytest tests/test_emit_resume_scope.py`: on the old code 12 fail and 12 pass
  (the resume, old-spelling and no-recorded-repository cases; 6 of the 12 fail
  only because the new helpers are absent).
  On the new code all 24 pass. The shared-store cases use `FakeSessionStore`, so
  they also run in a default test run.
- `pytest tests/test_emit*.py tests/test_gh_runner.py tests/test_plan_emit_lease.py
  tests/test_plan_service.py tests/test_plan_row_writes_during_run.py`: all 284
  pass, by default and with sign-in on (`APP_DISABLE_AUTH=false`) and
  `DATABASE_URL` set to a throwaway PostgreSQL database whose name contains
  `test`.
- `tests/docker` is excluded.

## Rollback

Revert the commit. A stored `plan_hash` key is ignored by the old code.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_emit_resume_scope.py` with dev's code → 12 failed, 12 passed
- 1: `pytest` over the planning and emit tests → 2844 passed, 9 skipped
- 1: `pytest tests/test_emit_resume_scope.py tests/test_plan_emit_lease.py` with sign-in on → 37 passed
- 1: `python scripts/ratchet_lint.py --base origin/dev` → passed
- 2: 836b1530
- O1: `pytest tests/test_emit_resume_scope.py` → 24 passed
- O2: `pytest tests/test_emit_resume_scope.py` → 24 passed
- O3: `pytest tests/test_emit_resume_scope.py` → 24 passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] an old session with no emit_repo could be refused on every repository => fixed (plan/2026-12-25-1296-emit-resume-scope.md now says None or empty matches any repository; the tried code in apps/backend/plan/service.py already did this; new test_a_session_with_no_recorded_repository_still_emits in tests/test_emit_resume_scope.py covers None and empty, for a partial resume and an emitted shared-store record)
- agy-plan r1 F2 Done when misses the dry-run and old-session parts, SSH-host test under the wrong outcome, plan_hash read without .get => fixed (plan/2026-12-25-1296-emit-resume-scope.md)
- agy-plan r1 F3 a stored github:owner/repo would compare as github/owner/repo => fixed (apps/backend/plan/service.py _other_repo drops a leading github:; the case is added in tests/test_emit_resume_scope.py and the plan's Design says so)
- agy-diff r1: 2 findings
- agy-diff r1 F1 no test that a resumed old session stores the plan's hash => fixed (tests/test_emit_resume_scope.py)
- agy-diff r1 F2 no test of a dry run to another repository => fixed (tests/test_emit_resume_scope.py)
