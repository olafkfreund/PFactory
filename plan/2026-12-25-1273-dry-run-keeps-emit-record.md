---
status: approved
issue: 1273
tiers:
  1: "standard — local new logic with a regression test"
  2: "light — changelog and guide text"
reviewers:
  - agy (plan)   # independent read of the design
  - agy (diff)   # independent read of the change
files:
  - plan/2026-12-25-1273-dry-run-keeps-emit-record.md
  - apps/backend/plan/service.py
  - tests/test_emit_dry_run_record.py
  - guides/shipping.md
  - CHANGELOG.md
dependencies: []
---

# Plan: a dry run keeps the record of what a live emit created (#1273)

Draft: the choices below are recommendations for the manager, who holds the
owner's pre-approval of 2026-12-23.

## Why

`PlanService._emit` (`apps/backend/plan/service.py`) ends with
`session.emit_result = result.model_dump()` for every result. A dry run's result
has no epic number and `child_numbers = {}`. The next live emit reads its resume
data from `emit_result`, so it reuses the epic (also held in
`emitted_issue_number`) and creates every child again. A live emit that governance
refuses (`review is not ready_to_emit`) returns the same empty result and loses the
record the same way. Confirmed on the current code: a 5-child plan ended with 7
issues after a partial emit and 11 after a full one, instead of 6.

## Proposed outcome

- **O1.** A live emit after a dry run creates only the missing issues.
- **O2.** A refused live emit keeps the recorded numbers.
- **O3.** A session that already lost its numbers creates nothing and says why,
  already in the dry run.

## Design

- When a result has no `epic_number` (dry run or refusal), the stored record takes
  `epic_number` and `child_numbers` from the previous `emit_result`. The rest
  (`dry_run`, `planned`, `errors`, `warnings`) is the new result, so the portal
  preview does not change, apart from the error for a damaged session.
- The two values come from the previous record only, never from
  `emitted_issue_number`. So a damaged record stays damaged.
- Damaged means: the session has an epic number, the previous record has none, and
  the plan has children. A live emit then raises `PlanServiceError` (REST 400, shown
  in the Emit panel) before any GitHub call, and no emit record is changed (the
  readiness refresh before it may still save the session). A dry run puts the same
  text in `errors`, so the panel shows it before Dry run is unticked. The text names
  the repository and `Part of #<epic>`, and asks only for missing children. It does
  not claim that any is missing: a session may be `emitted` with all of them.
- A hosted session already `emitted` still returns early from `emit` and is not
  touched.
- Readers of `emit_result`: the resume path, `plan/completion.py` (child count),
  the job-row mirror, the REST and MCP session payload, and `EmitPanel.tsx` (shows
  `planned` and `errors`). None needs a change. A dry run on an emitted session now
  keeps the child count in the first three.

Rejected:

- A separate preview field: a model, API and portal change for the same result.
- Not saving a dry run on an emitted or partly emitted session: the preview would
  disappear from the portal.
- Finding lost children on GitHub: needs new runner calls. Sub-issue linking is
  best-effort and does not run after a killed emit, so the answer could be partial.
- Warning and creating anyway: the duplicates are in the user's repository before
  the warning is read.

Risks and limits:

- A damaged session has no way to finish its emit in PFactory. The user creates the
  missing issues by hand. This also covers a damaged session whose first emit made
  the epic and no child, where creating would have been safe.
- A session that already made duplicates has a record with numbers again. It is
  not detected.
- An issue can exist on GitHub with no saved number: the process is killed, a
  create call fails or times out after GitHub accepted it, or the session store
  refuses the progress save (then possibly several). The next emit creates it
  again. Closing this needs a lookup on GitHub. Not done here; the guide says to
  check the repository first.
- Children are still matched by key, and the epic is still reused across
  repositories. Both are unchanged.
- #1274 (reject and process on final plans) is separate and not touched.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no duplicates after a dry run | `test_live_emit_after_a_dry_run_creates_no_duplicates` (partial and full) | pre-merge |
| O2 a refusal keeps the record | `test_a_refused_live_emit_keeps_the_record` | pre-merge |
| O3 a damaged session is refused | `test_live_emit_is_refused_when_an_older_dry_run_lost_the_record` | pre-merge |

## Steps

1. `tests/test_emit_dry_run_record.py` (new, fake `gh` only), then
   `apps/backend/plan/service.py`, `PlanService._emit` (about line 3932):
   - after `existing_children = ...` (about line 3976), add
     `record_lost = existing_epic is not None and prior.get("epic_number") is None`.
     If `record_lost and session.epic.children`, build one message naming the
     repository and `Part of #<existing_epic>`; raise it as `PlanServiceError` when
     live, append it to `result.errors` when dry;
   - replace `session.emit_result = result.model_dump()` (about line 4001) with a
     `record` dict; when `result.epic_number is None`, set `record["epic_number"]`
     from `prior` and `record["child_numbers"]` to `existing_children`;
   - add `# noqa: PLR0912, PLR0915` on `def _emit(`, as on `_emit_contract`.
   → verify by the Tests commands (of the 5 new tests, 4 fail before the change;
   the childless one guards the refusal's condition)
   Deps: none
   Traps: do not fill the carried numbers from `emitted_issue_number`; do not
   change `result` itself (`emit_repo` is set from it).
   Skills: none

2. `CHANGELOG.md` (Unreleased, Bug Fixes) and `guides/shipping.md` (new
   "Emitting again" section before "Running more than one replica"): what is kept,
   what a damaged session gets, and when an issue can still be created twice. → verify by reading the diff
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

1. Nothing.

## Tests

`pytest tests/test_emit_dry_run_record.py tests/test_emit.py
tests/test_emit_resumable.py tests/test_plan_emit_lease.py
tests/test_plan_completion.py` → all pass, with a temporary HOME. No `tests/docker`.
`ruff format --check` on the changed Python files; `ruff check` on them adds no
finding.

## Rollback

Revert the commit. No stored data changes shape.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_emit_dry_run_record.py` on dev's code → 4 failed, 1 passed (7 issues instead of 6, and 11 instead of 6)
- 1: `pytest tests/test_emit_dry_run_record.py` → 5 passed
- 1: `pytest` on the 75 test files that name the plan service, emit or completion → 1284 passed
- 1: c08ef464
- 2: CHANGELOG.md
- 2: guides/shipping.md
- O1: `pytest tests/test_emit_dry_run_record.py` → 5 passed, with test_live_emit_after_a_dry_run_creates_no_duplicates
- O2: `pytest tests/test_emit_dry_run_record.py` → 5 passed, with test_a_refused_live_emit_keeps_the_record
- O3: `pytest tests/test_emit_dry_run_record.py` → 5 passed, with test_live_emit_is_refused_when_an_older_dry_run_lost_the_record

## Review triage

- agy-plan r1: 2 findings
- agy-plan r1 F1 name the repository the epic lives in, not the caller's => fixed (apps/backend/plan/service.py)
- agy-plan r1 F2 the damaged-session test must assert the dry-run error too => fixed (tests/test_emit_dry_run_record.py)
- agy-diff r1: 2 findings
- agy-diff r1 F1 the refusal test does not pin the epic number => fixed (tests/test_emit_dry_run_record.py)
- agy-diff r1 F2 the repository name in the message is not tested => fixed (tests/test_emit_dry_run_record.py)
