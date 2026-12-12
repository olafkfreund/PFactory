---
status: approved
issue: 1199
spec: spec/2026-12-12-1199-admission-cancel-races.md
tiers:
  1: "heavy — concurrency change on the admission ticket (cap can be exceeded)"
  2: "heavy — concurrency change on the slot release and its ordering against the ticket delete"
reviewers:
  - claude (plan) # both steps are heavy; a fresh Opus agent reviews the plan
  - claude (diff) # a fresh Opus agent reviews the diff against this plan
files:
  - apps/backend/plan/service.py
  - tests/test_admission_cancel_races.py
  - plan/2026-12-12-1199-admission-cancel-races.md
dependencies: []
---

# Plan: a cancelled caller neither exceeds the admission cap nor leaves a slot held

PFactory, branch `fix/1199-admission-cancel-races` off `dev`. The PR says `Closes #1199`. No step is handed off: the two steps are sequential, touch the same function, and stay with the team lead.

## Decisions carried from the spec

All code changes are in `apps/backend/plan/service.py`. The store (`apps/web-server/server/jobstore/store.py`) is not changed.

- **Race 1, "slot granted" flag.**
  - `_durable_admit` (signature at about line 1886) gains the keyword `on_granted: Callable[[], None] | None = None`. Directly after the grant loop (after the `while True:` block that ends at about line 1946, before `renew = asyncio.create_task(...)`): `if on_granted is not None: on_granted()`. No `await` sits between the grant returning and this call.
  - `ingest_approved_async` (about lines 1323-1372): add `granted = threading.Event()` next to `started`, and pass `on_granted=granted.set` to `self._durable_admit(job_id, operation=_review, ...)`.
  - Its `except BaseException:` block becomes two:
    - `except asyncio.CancelledError:` drop the ticket (the existing `with suppress(Exception): await asyncio.shield(_drop_after_insert())`) only `if not granted.is_set()`, then `raise`. Comment: `# #1199: once granted, the ticket ends with the worker.`
    - `except BaseException:` unchanged: drop when `not started.is_set()`, then `raise`.
  - `started` and `_review` are not changed.
- **Race 2, detached release.**
  - In `_durable_admit`'s `except asyncio.CancelledError:` branch (about line 1940), replace `await self._release_cancelled_grant(store, session_id, grant)` with:
    `release = asyncio.create_task(self._release_cancelled_grant(store, session_id, grant), name=f"release-grant:{session_id}")`, `self._detached_runs.add(release)`, `release.add_done_callback(self._detached_runs.discard)`, `await asyncio.shield(release)`. The `raise` after it stays.
  - `_release_cancelled_grant` is not changed.
- **Ticket drop waits for a pending release.** In `ingest_approved_async`'s `_drop_after_insert`, between the insert wait and `await asyncio.to_thread(_drop_ticket)`: collect `pending = [t for t in self._detached_runs if t.get_name() == f"release-grant:{job_id}"]` and, when non-empty, `await asyncio.wait(pending)`.
  - The wait has no timeout. A `try_start` that hangs makes a twice-cancelled caller wait as long as a once-cancelled caller already waits today (that path awaits the release, which awaits the grant), so this adds no new kind of hang.
- **The drop task is referenced.** Both `except` blocks in `ingest_approved_async` run the drop as `drop = asyncio.ensure_future(_drop_after_insert())`, add it to `self._detached_runs` with `drop.add_done_callback(self._detached_runs.discard)`, and `await asyncio.shield(drop)` inside the existing `with suppress(Exception):`. A small local helper holds these lines once. A caller cancelled again during the drop then leaves a referenced task behind, not one only the shield holds.
- **Docstring.** In `_durable_admit`'s docstring, after the #1188 sentence: the release runs detached so a second cancellation cannot skip it, and `on_granted` fires once the slot is held (#1199).
- **Fallback, unchanged:** a row left `running` without a release is reclaimed by the lease after `PFACTORY_PLAN_LEASE_TTL_SECONDS` (default 600 s) by the next `try_start`. Checked on `origin/dev` `aaf8f01f`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A caller of ingest_approved_async cancelled after the grant and before its worker thread starts leaves the ticket running until the review ends; no second review is admitted at cap 1 | test_cancel_after_grant_before_worker_start_keeps_the_ticket | pre-merge |
| O2 A caller of _durable_admit cancelled during the grant and again during the release still has its granted slot released when the grant returns | test_second_cancel_while_releasing_the_grant_frees_the_slot | pre-merge |
| O3 A caller of ingest_approved_async cancelled twice during the grant leaves no ticket row and no running slot | test_twice_cancelled_artifact_review_leaves_no_ticket, plus its recorded failure with the ordering lines removed | pre-merge |
| O4 Existing cancellation behaviour is unchanged | tests/test_ingest_approved.py, tests/test_plan_service_durable_state.py and tests/test_jobstore_state.py pass unchanged; ratchet PASSED | pre-merge |

## Steps

Shared setup for every command below:

```bash
cd /tmp/claude-1000/s/923992629301/scratchpad/wt/pf1199 || exit 1
V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin
T="env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider"
```

The tests start from the bug-hunt file `/tmp/claude-1000/s/660918055287/scratchpad/test_hunt_pf_admission.py`. All tests are typed (`-> None`, typed arguments) and reuse `job_store` and `_ingest_async` from `tests/test_ingest_approved.py`.

1. **Race 1.** Create `tests/test_admission_cancel_races.py` with `test_cancel_after_grant_before_worker_start_keeps_the_ticket`:
   - `jobs, ids = job_store(1)`; `PlanService.ingest_approved` is patched with a review that sets a `threading.Event` and waits on a `release` event.
   - `asyncio.to_thread` is patched with a wrapper that, for the first function named `_review`, sets an asyncio event `submitted` and waits on an asyncio event `gate` before calling the real `to_thread`. Every other call goes straight through.
   - Sequence: start the ingest task; `await asyncio.wait_for(submitted.wait(), 10)`; cancel the task and expect `CancelledError`; assert `jobs.get(ids[0])["lifecycle_state"] == "running"` and `jobs.running_count() == 1`; `jobs.upsert("other", service_status="ingested")` and assert that `jobs.try_start("other")` (through the real `to_thread`) raises `SlotDenied`; set `gate` and `release`; `await asyncio.gather(*list(service._detached_runs), return_exceptions=True)`; assert `jobs.get(ids[0]) is None` and `jobs.running_count() == 0`.

   Run it and keep the failing output for the red line. Then apply the Race 1 decision.
   → verify by:
   ```bash
   $T tests/test_admission_cancel_races.py tests/test_ingest_approved.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   ```
   All tests pass; the ratchet says PASSED.
   Red run: `$T tests/test_admission_cancel_races.py -k before_worker_start` before the `service.py` change fails on the first assertion: the ticket is `None`.
   Deps: none
   Traps:
   - The patch on `asyncio.to_thread` is global for the test: the wrapper must delegate every call it does not hold, or the store's own `to_thread` calls hang.
   - Do not change the #1168 work and renewal code below the grant loop, other than the one `on_granted` line above it.
   - The new file is a test module in `tests/` (a collected path); it imports the `job_store` fixture by name, so keep the `# noqa: F401` and `# noqa: F811` markers the hunt file uses.
   - Commit with `--no-verify` (the local pre-commit hook fails on the stale `mcp` package); CI gates.

2. **Race 2 and the drop order.** Add two tests to `tests/test_admission_cancel_races.py`. Both replace `jobs.try_start` with a wrapper that calls the real one, sets `entered`, waits on `release`, and sets `finished` in a `finally`; both patch `PlanService._release_cancelled_grant` with a `staticmethod` wrapper that sets an asyncio event `in_release` and then awaits the real one.
   - `test_second_cancel_while_releasing_the_grant_frees_the_slot`: `jobs.upsert("job-1199", service_status="ingested")`; start `service._durable_admit("job-1199", operation=<recorder>)`; wait for `entered` (through `to_thread`); cancel; `await asyncio.wait_for(in_release.wait(), 10)`; cancel again; set `release`; expect `CancelledError`; wait for `finished`; `await asyncio.gather(*list(service._detached_runs), return_exceptions=True)`. Assert the recorder never ran, `jobs.get("job-1199")["service_status"] == "failed"` and `jobs.running_count() == 0`.
   - `test_twice_cancelled_artifact_review_leaves_no_ticket`: the same double cancellation through `_ingest_async(service)`, with `PlanService.ingest_approved` patched to `pytest.fail`. Two more wrappers make the order observable without a sleep:
     - `jobs.delete` is wrapped to call the real one and then `loop.call_soon_threadsafe(deleted.set)`, where `deleted` is an asyncio event;
     - `asyncio.wait` is patched on the module with a wrapper that sets an asyncio event `drop_waiting` and then awaits the real `asyncio.wait`. The test keeps a reference to the real function for its own use.

     After the second cancel the test awaits whichever of `deleted` and `drop_waiting` comes first (real `asyncio.wait`, `FIRST_COMPLETED`, bounded by `wait_for(..., 10)`), and only then sets `release`. With the ordering lines present, `drop_waiting` comes first and the delete happens after the release; without them, `deleted` comes first and the release then re-creates the row. Then expect `CancelledError` from the task, wait for `finished` and the detached tasks, and assert `jobs.get(ids[0]) is None` and `jobs.running_count() == 0`.

   Run the first test and keep the failing output for the red line. Apply the Race 2 decision only, run the second test, and keep its failing output (a `failed` ticket row is expected) for the O3 Evidence line. Then apply the drop-order decision and the docstring sentence.
   → verify by:
   ```bash
   $T tests/test_admission_cancel_races.py tests/test_ingest_approved.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   ```
   All tests pass; the ratchet says PASSED.
   Red run: `$T tests/test_admission_cancel_races.py -k second_cancel_while_releasing` before the `service.py` change fails: `running_count()` is 1 and the row is `running`.
   Deps: 1
   Traps:
   - `_release_cancelled_grant` is a `staticmethod`; the test wrapper must be one too, and the production call stays `self._release_cancelled_grant(...)`.
   - The done callback is `self._detached_runs.discard`, not `_finish` (that one cancels a renewal task that does not exist here).
   - If the second test does not fail with the ordering lines absent, stop and report: the spec's reason for those lines would be wrong, and the plan goes back to the spec.
   - The existing #1188 tests in `tests/test_plan_service_durable_state.py` use a `FakeStore`; they must pass unchanged. If one needs a change, stop and report.

## Post-merge

None. No deploy or configuration change.

## Tests

The commands under steps 1 and 2, all green.

## Rollback

Revert the merge commit.

## Deviations

- **Rebase.** `origin/dev` moved to `a03f45a1` (#1195, which also touches `service.py`) after step 1 was first committed. The unpushed branch was rebased onto it without conflicts, so the approval commit is now `3202c53c`. The line hints in this plan are from `aaf8f01f` and sit about 8 lines lower now.
- **Step 1: Evidence written late.** Step 1's lines below were written in the commit that finishes step 2, not in step 1's own commit: the ratchet could only run once the code was committed, and it first failed against the stale base.
- **Step 1: the test's `SlotDenied` import is inside the test function** with `# noqa: PLC0415`, because `apps/web-server` is put on `sys.path` by the `job_store` fixture, not at collection.
- **Step 2: the `asyncio.wait` wrapper is installed just before the second cancel,** not at the start of the test, so nothing earlier can set `drop_waiting`. The test waits are bounded at 30 seconds, not 10, because the machine was heavily loaded during the run.
- **Step 2: `_drop_shielded`** is the local helper's name; it holds the `suppress(Exception)` too, so both `except` blocks call one line.

## Evidence

- 1: `$T tests/test_admission_cancel_races.py tests/test_ingest_approved.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py` (step 1 code only, before the rebase) → 75 passed
- 1: 0f2f17d5
- 1 red: `$T tests/test_admission_cancel_races.py -k before_worker_start` (before the service.py change) → 1 failed: AssertionError: None, assert (None is not None): the ticket was deleted
- 2: `$T tests/test_admission_cancel_races.py tests/test_ingest_approved.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py` → 77 passed
- 2: `PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → ratchet PASSED: no changed file regressed (ruff + mypy); new violations: none
- 2: 51542357
- 2 red: `$T tests/test_admission_cancel_races.py -k second_cancel_while_releasing` (step 1 code only) → 1 failed: assert 1 == 0 where 1 = running_count(); the row is still running
- O1: `$T tests/test_admission_cancel_races.py -k before_worker_start` → passed
- O2: `$T tests/test_admission_cancel_races.py -k second_cancel_while_releasing` → passed
- O3: `$T tests/test_admission_cancel_races.py -k twice_cancelled` → passed
- O3: `$T tests/test_admission_cancel_races.py -k twice_cancelled` (detached release applied, ordering lines absent) → 1 failed: the ticket row exists again after the delete (assert {...} is None)
- O4: `$T tests/test_ingest_approved.py tests/test_plan_service_durable_state.py tests/test_jobstore_state.py` (part of the 77) → passed with no change to those files

## Review triage

- claude-plan r1: 5 findings
- claude-plan r1 F1 [blocker] the red run of test 3 without the ordering lines is a race between the delete and the test setting release => fixed (plan): the test waits for a deleted or drop_waiting event before it sets release
- claude-plan r1 F2 asyncio.wait(pending) in the ticket drop has no timeout => fixed (plan): stated with the decision; a hung try_start holds a twice-cancelled caller no longer than the once-cancelled path does today
- claude-plan r1 F3 the shielded _drop_after_insert task is referenced only by the shield => fixed (plan): it is added to _detached_runs
- claude-plan r1 F4 nothing drains _detached_runs when the process stops => rejected: lease fallback accepted in spec
- claude-plan r1 F5 reviewers wording names the manager, not a fresh Opus agent => fixed (plan)
- claude-diff r1: 3 findings
- claude-diff r1 F1 SlotDenied imported inside the test function => rejected: recorded deviation, the job_store fixture puts apps/web-server on sys.path
- claude-diff r1 F2 asyncio.wait wrapper is global => rejected: installed just before the second cancel, no other asyncio.wait on the loop path
- claude-diff r1 F3 30 s waits => rejected: upper bounds only, no sleeps
