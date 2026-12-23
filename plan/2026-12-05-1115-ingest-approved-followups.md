---
status: approved
issue: 1115
spec: spec/2026-12-05-1115-ingest-approved-followups.md
coders:        # this wave is Fable-only: every step goes to a Claude Code worker
  1: claude    # independent: store method with its own test
  2: claude    # heavy and long: claim, renewal thread and wait loop in one hot function
  3: claude    # heavy and long: admission ticket lifetime, own check on the real JobStateStore
  4: claude    # independent: router only, own route tests
  5: claude    # independent: parser only, own test
  6: claude    # independent: tests only
  7: claude    # last: changelog and the full check
  8: codex     # owner rule (2026-12-10): Codex and agy implement, Claude manages
tiers:
  1: "standard — one new SQL UPDATE and its fake, with a regression test on the real store"
  2: "heavy — concurrency: claim lease, renewal thread, cross-replica wait"
  3: "heavy — admission cap rows: a wrong end state leaks or frees a slot"
  4: "standard — status mapping on one route, with route tests"
  5: "standard — new fence-tracking helper used by two parser loops, with a regression test"
  6: "standard — two new service-path tests, no product code"
  7: "light — changelog entry and the full test run"
  8: "heavy — concurrency: a renewal blocked on a row lock must not extend an expired lease (diff review, 2026-12-12)"
reviewers:
  - codex (plan)   # plan review before approval (wave rule)
  - codex (diff)   # diff review by a provider other than the implementer
  - claude (diff)  # step 8 is implemented by Codex, so Claude reviews the final diff
files:
  - apps/backend/plan/service.py                          # ingest-approved block, store Protocol, _durable_admit operation branch
  - apps/backend/plan/ingest/artifacts.py                 # fence helper, _section, step loop
  - apps/web-server/server/jobstore/plan_session_store.py # renew_emit_lease
  - apps/web-server/server/jobstore/store.py              # JobStateStore.delete
  - apps/web-server/server/mcp_stdio/router.py            # ingest-approved error mapping
  - tests/fake_session_store.py                           # renew_emit_lease
  - tests/test_ingest_approved.py
  - tests/test_ingest_artifacts.py
  - tests/test_mcp_stdio_proxy.py
  - tests/test_jobstore_state.py                          # JobStateStore.delete and the PlanSessionStore renewal test
  - CHANGELOG.md
  - tests/postgres/test_emit_lease_renew_pg.py            # step 8 regression on real PostgreSQL
  - tests/test_plan_service_durable_state.py              # dev merge: two #1168 tests use an operation that ends its own row
  - plan/2026-12-05-1115-ingest-approved-followups.md
dependencies: []
---

# Plan: ingest-approved follow-ups (claim lease, 409, job row, tests)

Base: `origin/dev` at 6fdf1d6d. Branch `fix/1115-ingest-approved-followups`. Line numbers below are
from that commit; re-locate by the quoted names after a rebase.

## Approved decisions (from the spec)

- **Claim TTL.** `_ARTIFACT_CLAIM_TTL = 60` seconds, a module constant in
  `apps/backend/plan/service.py`. `ingest_approved` uses it in place of `_emit_lease_ttl()`. No env
  variable.
- **Renewal.** New store method `renew_emit_lease(session_id, owner, ttl_seconds) -> bool`: one UPDATE
  setting `emit_lease_until = now + ttl` where `session_id` and `emit_lease_owner` match and the lease is
  still live (`emit_lease_until >= now`); False when no row matched. An expired claim is never revived. `acquire_emit_lease` is not changed (it returns False for the same owner, checked at
  `plan_session_store.py:188-201`). A daemon thread renews every `_ARTIFACT_CLAIM_TTL / 3` seconds
  while the claim is held and stops before the claim row is deleted. A renewal that raises is logged
  and retried on the next tick. A False result while not stopped is logged as a lost claim and ends
  the thread. The review is never aborted.
- **One busy message.** `_ARTIFACT_BUSY = "artifact intake in progress; retry"`, raised as
  `EmitInProgressError` by `_artifact_claim_lock` and by the cross-replica wait loop.
- **Wait loop.** Still 40 passes × 25 ms. No `find()` inside the loop. After the last failed pass:
  `find()` once, return the session as a dedupe if found, else raise. `find()` raises
  `EmitInProgressError("cannot confirm whether an artifact session exists")` when the list is
  incomplete (was bare `PlanServiceError`).
- **Job row.** The `artifact-review:<uuid>` row is an admission ticket. It is deleted when the worker
  thread that runs the review ends (success, dedupe or any exception), from inside that thread, so a
  cancelled caller does not delete it while the review still runs. If the request ends before the
  worker starts (cancelled or failed during the grant), `ingest_approved_async` deletes the ticket. New
  `JobStateStore.delete(job_id) -> bool`. For an `operation`, `_durable_admit` writes neither `emitted`
  nor `failed`: a `failed` upsert after the delete would create the row again. A failed delete is
  logged and ignored; the lease reclaim then ends the row.
- **Not fixed here.** When the caller is cancelled, `_durable_admit` stops the heartbeat while the
  worker runs on, so after the job lease TTL the slot can be reclaimed during a running review.
  `process_async` behaves the same today. File a follow-up issue; do not change it in this PR.
- **Router.** `ArtifactIngestError` → 422 (unchanged). `EmitInProgressError` → 409 with header
  `Retry-After: 5`. `PlanInputError` → 422. Any other `PlanServiceError` → 409 without `Retry-After`.
- **Parser.** One helper marks lines that are a fence or inside one. A fence opens with three or more
  backticks or tildes and closes only on a line of the same character, at least as long, with nothing
  after it. `_section` and the step loop both use it. A marked line under `## Steps` is appended to
  the current step and never starts a new one.
- **Out of scope.** The emit lease of live emits (`_emit_lock`, `service.py:2536-2585`), the
  issue-intake claim (`service.py:1120-1157`), the schema, the cluster.

## Steps

1. `apps/web-server/server/jobstore/plan_session_store.py` after `_release_coro` (line 224), the store Protocol in `apps/backend/plan/service.py:481-483`, and `tests/fake_session_store.py:69`: add `renew_emit_lease`.
   - Store: `def renew_emit_lease(self, session_id, owner, ttl_seconds) -> bool` running an `update(PlanSessionRow).where(session_id == …, emit_lease_owner == owner, emit_lease_until >= now).values(emit_lease_until=until).returning(PlanSessionRow.session_id)`, with `now, until` from `self._now_and_until(ttl)` (the pattern of `_acquire_coro`, lines 189-201; the live-lease predicate is the one `_delete_if_lease_owner_coro` uses at line 235).
   - Protocol: one line next to `acquire_emit_lease`.
   - Fake: record the call in a new list `self.renew_calls: list[tuple[str, str, int]]`, return `self.lease.get(session_id) == owner`.
   - Test in `tests/test_jobstore_state.py` on a real `PlanSessionStore` (SQLite file under `tmp_path`; create `PlanSessionRow.__table__` and `PlanSessionCounter.__table__` as `tests/test_plan_session_org_scope.py:263-273` does; close the store at the end). Insert a row with `upsert(..., expected_version=0)`. `acquire_emit_lease(id, "A", 1)` is True. `renew_emit_lease(id, "A", 60)` is True. Sleep 2.1 s (the original deadline has passed; SQLite compares whole seconds). `acquire_emit_lease(id, "B", 60)` is False: without a working renewal it would be True. `renew_emit_lease(id, "B", 60)` is False. Then `renew_emit_lease(id, "A", 1)` is True, sleep 2.1 s, `renew_emit_lease(id, "A", 60)` is False (an expired lease is not revived; this is the late-renewal-after-cleanup case), `acquire_emit_lease(id, "B", 60)` is True and `renew_emit_lease(id, "A", 60)` is still False. Renew on a missing row is False.
   → verify by `pytest tests/test_jobstore_state.py -k renew`
   Deps: none
   Traps: the two fakes in `tests/test_issue_stage_machine.py:1413,1466` do not get the method (issue intake never renews; the Protocol is structural). Do not change `acquire_emit_lease`. The test sleeps about 4 s in total; that is the price of checking a real deadline, do not shorten it below the 1 s resolution of SQLite `datetime('now')`. `tests/postgres/` and `tests/test_plan_session_org_scope.py` are not in `files:`; do not edit them.

2. `apps/backend/plan/service.py`: claim lease, renewal and wait loop in `ingest_approved` (lines 1185-1290) and `_artifact_claim_lock` (lines 541-548); tests in `tests/test_ingest_approved.py`.
   - Next to `_EMIT_LEASE_TTL_DEFAULT` (line 523) add `_ARTIFACT_CLAIM_TTL = 60` and `_ARTIFACT_BUSY = "artifact intake in progress; retry"`. `_artifact_claim_lock` raises `EmitInProgressError(_ARTIFACT_BUSY)`.
   - Below `_artifact_claim_lock` add `_start_claim_renewal(store, claim_id, owner) -> threading.Event`: starts a daemon thread running `while not stop.wait(_ARTIFACT_CLAIM_TTL / 3):` → `store.renew_emit_lease(claim_id, owner, _ARTIFACT_CLAIM_TTL)`; on an exception `logger.warning` and continue; on False, return, logging a warning only if `not stop.is_set()`. Returns `stop`. Read `_ARTIFACT_CLAIM_TTL` as a module global at call time so tests can monkeypatch it.
   - `find()` (lines 1213-1226): raise `EmitInProgressError` in place of `PlanServiceError` for the incomplete list, same text.
   - Wait loop (lines 1236-1254) becomes: `store.upsert(claim_id, payload="{}", seq=0, tenant_id=tenant_id, expected_version=0)`; `if store.acquire_emit_lease(claim_id, owner, _ARTIFACT_CLAIM_TTL): claimed = True; break`; on the last attempt `if existing := find(): return self.get(existing.session_id), False` then `raise EmitInProgressError(_ARTIFACT_BUSY)`; else `time.sleep(0.025)`.
   - Between the loop and the `try:` at line 1255: `stop_renew = _start_claim_renewal(store, claim_id, owner) if claimed else None`. In the `finally:` at line 1287, before `delete_if_lease_owner`: `if stop_renew is not None: stop_renew.set()`.
   - Tests: (a) rename `test_crash_before_review_save_is_not_deduped` (line 146) and rewrite it: inside the patched review, deep-copy `store.rows` and `store.lease`, then raise; after `pytest.raises`, put both copies back (the state a killed process leaves: the session row as saved before the review, status `ingested` because `_review_existing_epic(save=False)` keeps `reviewing` in memory, claim leased, nothing cleaned up). Assert that restored state first (one session payload with status `ingested`, one lease on a `__artifact_claim__:` id). Assert `_ingest(PlanService(session_store=store))` raises `EmitInProgressError`; then `store.lease.clear()` (the lease expired) and assert the next `_ingest` returns `created` with a review. (b) new renewal test: `monkeypatch.setattr("plan.service._ARTIFACT_CLAIM_TTL", 0.06)`, a review that waits on an Event until `store.renew_calls` is non-empty (bounded wait of 5 s); assert a renew call whose id starts with `__artifact_claim__:`, whose owner equals `store.lease[<that id>]` read during the review, and whose TTL is the patched value; after the request ends wait 0.1 s and assert the call count no longer grows. This test shows the service calls the store; that a renewal really moves the deadline is proven on the real store in step 1. (c) new test: with `FakeSessionStore` and a claim row leased by another owner (`store.upsert` + `store.acquire_emit_lease` by hand is not possible without the id, so hold the claim with a slow review in a second `PlanService` on the same store, as `test_concurrent_waiter_never_sees_unreviewed_session` at line 173 does), count calls to the waiter's `_list_sessions` and assert at most 2 and the message `in progress; retry`.
   → verify by `pytest tests/test_ingest_approved.py`
   Deps: 1
   Traps: other teams edit `service.py` in this wave: touch only the lines named here. `time` is imported inside the function (line 1234); keep that import where the loop is. `acquire_emit_lease` on the fake records every call in `lease_calls`; no existing test asserts its length for artifact claims, but run the whole file. The fake has no clock: `store.lease.clear()` is how a test expires a lease. Do not join the renewal thread in `finally` (a hung store call must not hold the request). A renewal still in flight at cleanup is safe only because `renew_emit_lease` matches a live lease of this owner: before the delete it extends a claim that is deleted next, after the delete it matches no row, and on an expired claim it matches nothing. Keep `stop_renew.set()` before `delete_if_lease_owner`.

3. `apps/web-server/server/jobstore/store.py` (after `_get_async`, line 345) and `apps/backend/plan/service.py` `ingest_approved_async` (lines 1292-1312) and `_durable_admit` (lines 1853-1878): delete the admission ticket from the worker thread.
   - `JobStateStore.delete(job_id) -> bool`: `sa_delete(JobState).where(JobState.job_id == job_id)` in `session.begin()`, return `_rowcount(...) > 0`. Add `delete as sa_delete` to the `sqlalchemy` import at line 43.
   - `_durable_admit`: remove the line `await asyncio.to_thread(store.upsert, session_id, service_status="emitted")`; return the operation result directly. In the `except Exception` block (lines 1860-1876) do the `failed` upsert only when `operation is None`; always re-raise. Add one sentence to the docstring: an `operation` owns its row's end state.
   - `ingest_approved_async`: replace the lambda with a local sync function that runs in the worker thread: `try: return self.ingest_approved(artifacts, **kwargs)` / `finally:` `store.delete(job_id)` inside `try/except Exception` with `logger.warning` (the delete must never mask the result or the original error). The function sets a `threading.Event` named `started` as its first statement. Pass it as `operation=`. Wrap `await self._durable_admit(...)` in `try/except BaseException`: when `started` is not set, run the same guarded delete with `await asyncio.shield(asyncio.to_thread(...))` inside `suppress(Exception)`, then re-raise. This covers a caller cancelled, or a grant that fails, before the worker runs.
   - Tests: replace `test_async_artifact_review_uses_durable_admission` (`tests/test_ingest_approved.py:219-245`) with a test on the real store: inside the test `pytest.importorskip("sqlalchemy")`, insert `apps/web-server` on `sys.path` as `tests/test_jobstore_state.py:25-27` does, create the schema on a `tmp_path` SQLite file as its `make_store` fixture does (lines 56-73), build `JobStateStore(database_url=url, max_concurrent=1)`, wrap `try_start` to record job ids, run `ingest_approved_async` twice with the same triple. Assert: first call `created`, second not; both recorded ids start with `artifact-review:`; `store.get(id) is None` for both; `store.running_count() == 0`. Add a third case: the review raises `RuntimeError` → the ticket row is gone too (not `failed`). Add a cancellation test with `max_concurrent=1`: a review that blocks on a `threading.Event`; start `ingest_approved_async` as a task, wait until the review has started, cancel the task and await it (`CancelledError`); assert `store.get(id)["lifecycle_state"] == "running"` while the worker is held; release the Event, poll up to 5 s until `store.get(id) is None`; assert `running_count() == 0`. Add a second cancellation test, also `max_concurrent=1`, for the grant window: wrap `store.try_start` so it calls the real method and then blocks on a `threading.Event`; start `ingest_approved_async` as a task, wait until the wrapper has been entered, cancel the task and await it, release the Event; poll up to 5 s until `store.get(id) is None`; assert the review never ran and that a fresh `ingest_approved_async` on the same store (unwrapped `try_start`) completes, which shows the slot is free. Add one unit test for `JobStateStore.delete` in `tests/test_jobstore_state.py` (True for an existing row, False for a missing one).
   → verify by `pytest tests/test_ingest_approved.py tests/test_jobstore_state.py`
   Deps: 2 (same function block in `service.py`)
   Follow-up: after this step, open an issue for the heartbeat that stops when the caller of `_durable_admit` is cancelled (text under "Not fixed here"), and link it in the PR.
   Traps: do not put `importorskip` or the `server.jobstore` import at module level of `tests/test_ingest_approved.py`: it would skip or break the whole file in a venv without SQLAlchemy, and `tests/test_mcp_stdio_proxy.py` imports helpers from this file. The cap counts `lifecycle_state == "running"` only (`store.py:628`); the ticket is `running` from `try_start` until the delete. `JobStateStore.upsert` creates a missing row, so a `failed` upsert after the worker's delete would bring the ticket back: that is why the `failed` write is skipped for an `operation`. `process_async` also calls `_durable_admit` (line 1787) without `operation`: that branch, its `failed` write and the heartbeat handling stay exactly as they are. `store.delete` is the sync API and runs its own loop: call it from the worker thread, never from the event loop. If the caller is cancelled in the instant between the worker being scheduled and `started` being set, the ticket is deleted while the review runs and the cap is over by one for that review; accepted, do not add locking for it. In the cancellation tests, do not wait longer than the job lease TTL and do not assert on the slot after a lease lapse: that is the known defect listed under "Not fixed here". `PlanService(job_store=...)` mirrors the session row into the same store through `_save` → `_mirror`; a SQLite file store handles that, an in-memory URL does not.

4. `apps/web-server/server/mcp_stdio/router.py:760-763` and the import at line 47: split the error mapping.
   - Import `PlanInputError` from `plan.service`.
   - `except EmitInProgressError` → `HTTPException(status_code=409, detail=client_error(exc), headers={"Retry-After": "5"})`; `except PlanInputError` → 422; `except PlanServiceError` → 409. Order: `ArtifactIngestError`, `EmitInProgressError`, `PlanInputError`, `PlanServiceError`.
   - Tests in `tests/test_mcp_stdio_proxy.py`: one parametrized test built like `test_approved_artifact_bounds_and_blob_mismatch` (lines 629-690: `API_TOKEN`, `PlanAccessChecker.check`, `require_repo_project_role` mocked, `proxy.SERVICE` replaced by a `SimpleNamespace` whose `ingest_approved_async` is an async function that raises). Cases: `EmitInProgressError("x")` → 409 and `response.headers["Retry-After"] == "5"`; `PlanInputError("x")` → 422 and no `Retry-After`; `PlanServiceError("x")` → 409 and no `Retry-After`. The artifacts in the body need valid blob SHAs (`_artifacts()` from `tests.test_ingest_approved` has them).
   → verify by `pytest tests/test_mcp_stdio_proxy.py`
   Deps: none
   Traps: `EmitInProgressError` and `PlanInputError` are both `PlanServiceError` subclasses: the base class must be the last `except`. `client_error(exc)` builds the detail; never put `str(exc)` in a response (Gate 5 `raw-exception-in-response`). Change only this route; the other proxy routes delegate to `routes/plan_pipeline.py`.

5. `apps/backend/plan/ingest/artifacts.py`: one fence helper used by `_section` (lines 20-35) and the step loop (lines 63-68).
   - Add `_fenced(lines: list[str]) -> list[bool]`: True for a fence line and for every line inside a fence. State is the opening run (`""` when outside). A line matches `^\s*(`{3,}|~{3,})(.*)$`. Outside a fence a match opens one (remember the run). Inside, the fence closes only when the line matches, the run's character equals the opening character, the run is at least as long as the opening run, and the rest of the line is blank.
   - `_section`: build `unfenced` from the helper (blank every marked line, keep line lengths and newlines exactly as today so the offsets into `text` still hold).
   - Step loop: `lines = steps_text.splitlines()`; for each line with its mark: a new step starts only when the line is not marked and matches `^\d+[.)]\s+`; otherwise append to the current step if there is one.
   - Test in `tests/test_ingest_artifacts.py` (after line 77), two cases: (a) plan text `"## Steps\n1. Build\n```text\n1. not a step\n2) nor this\n```\n2. Test\n"`; (b) the same with a four-backtick block that contains a `~~~` line before the numbered lines: `"## Steps\n1. Build\n````md\n~~~\n1. not a step\n## Not a heading\n````\n2. Test\n"`. Both → `len(epic.children) == 2`, `"1. not a step" in epic.children[0].body`, `epic.children[1].title == "Test"`.
   → verify by `pytest tests/test_ingest_artifacts.py`
   Deps: none
   Traps: the existing test `test_steps_keep_preamble_wrapping_and_code_headings` (line 63) must still pass: fence lines themselves stay in the step body. `_section` slices the original `text` with offsets found in the blanked copy: the copy must stay the same length, character for character. Today `_section` leaves the closing fence line unblanked; blanking it too is fine (a fence line is never a `## ` heading).

6. `tests/test_ingest_approved.py`: two service-path tests, no product code.
   - Readback mismatch → unknown. Follow `test_lost_response_retry_uses_same_downstream_task` (lines 292-343) up to the user approval, with `PFACTORY_EMIT_FALLBACK=1` and `PFACTORY_AIFACTORY_HANDSHAKE=1` (without the handshake flag the service never reads back and records success). Transport fake: `post` returns `{"taskId": "task-1"}`, `get` returns a task whose title differs from the contract's. Check `plan/emit/contract_emit.py:262-330` for how `get` is passed and what `_verify_readback` (lines 85-115) compares; if the service does not hand `http.get` through, use the seam `emit_contract` does offer. Assert the fake saw at least one `get` call, `contract_result["outcome"] == "unknown"`, `contract_emit_record["outcome"] == "unknown"` and `aifactory_task_id is None` (the branch at `service.py:3400-3402`).
   - Hard readiness failure blocks emit. `_ready_artifacts()`, approve as a user (lines 306-312), then make the readiness gate fail: `monkeypatch.setattr(type(session.review.readiness), "unwaived_hard_failures", lambda _self, _plan: [SimpleNamespace(check_id="X1")])`. Assert live `emit_contract(..., dry_run=False, http=<fake>, key="test-signing-key")` raises `PlanServiceError` matching `unwaived hard readiness failures` and the transport saw no call (`service.py:3296-3311`). Rename the existing `test_hard_failure_blocks_approval` only if its name is now misleading; keep its assertions.
   → verify by `pytest tests/test_ingest_approved.py`
   Deps: none (touches the same test file as steps 2 and 3: add at the end of the file)
   Traps: the approval gate (`service.py:3242-3275`) runs before the readiness gate; the test must hold a valid user approval or it proves the wrong gate again. `refresh_readiness` (line 3302) runs before `unwaived_hard_failures`: patch the method, not the stored results. If the read-back retries sleep between attempts, patch the sleep so the test stays under a second. `UserApprovalRequiredError` is a `PlanServiceError`: use `match=` so the test cannot pass on the approval gate. The signing key is checked before readiness (`service.py:3243-3251`): pass `key=` explicitly in both tests.

7. `CHANGELOG.md` under `## Unreleased` (line 3): one `### Bug Fixes` entry, `- **ingest-approved (#1115):** …` naming the 60 s renewed claim, the single 409 message with `Retry-After: 5`, the deleted `artifact-review:*` job rows, the narrowed router mapping and the fenced-step parser fix. Then run the full check.
   → verify by `pytest tests/test_ingest_approved.py tests/test_mcp_stdio_proxy.py tests/test_ingest_artifacts.py tests/test_jobstore_state.py tests/test_issue_stage_machine.py tests/test_emit_resumable.py` and a commit that passes the pre-commit hooks
   Deps: 1-6
   Traps: never skip hooks. The hook uses the main clone's `apps/backend/.venv` on its own; symlink it into the worktree only if a hook asks for it.

8. `apps/web-server/server/jobstore/plan_session_store.py` `_renew_coro` (step 1): scope extension after the diff review (2026-12-12). On PostgreSQL `now()` is fixed at the start of the transaction. An `UPDATE` that waits on the row lock re-checks `emit_lease_until >= now()` against that old time when the lock frees, so it can extend a lease that expired while it waited.
   - In `_renew_coro`, on the `postgresql` dialect, compare and extend against the wall clock read after the lock is held: `now = func.clock_timestamp()`, `until = func.clock_timestamp() + func.make_interval(0, 0, 0, 0, 0, 0, ttl)`. `clock_timestamp()` is evaluated per row at re-check time. SQLite keeps `_now_and_until`, since it has no row locks.
   - Leave `_now_and_until`, `acquire_emit_lease` and `delete_if_lease_owner` unchanged.
   - New `tests/postgres/test_emit_lease_renew_pg.py`, marked `postgres` and `slow` like its neighbours, using the `test_postgres_url` fixture and the table setup of `tests/postgres/test_jobstore_for_update.py`:
     - insert a row and `acquire_emit_lease(id, "A", 2)`;
     - in a separate raw connection, `BEGIN; SELECT ... FOR UPDATE` on that row;
     - call `renew_emit_lease(id, "A", 60)` in a thread, and wait until it blocks;
     - sleep past the deadline (3 s), then commit the locking transaction;
     - the renewal returns False, and `acquire_emit_lease(id, "B", 60)` is True.
     The test must fail with `func.now()` (record a red run where PostgreSQL is reachable). Without `TEST_POSTGRES_URL` it skips locally and runs in the CI `postgres-acceptance` job.
   → verify by `pytest tests/test_jobstore_state.py -k renew` (SQLite unchanged) and the new test against a PostgreSQL (`TEST_POSTGRES_URL`); CI `postgres-acceptance` must be green.
   Deps: 1
   Traps: `clock_timestamp()` exists only on PostgreSQL; keep the dialect branch. Do not touch other leases.

## Post-merge

1. None on `dev`. After the next PFactory release is deployed (owner step, not this PR), with an
   admission cap of at least 2: submit an approved triple whose review takes longer than 2 s, and
   submit it again while the first is reviewing. The second answer is 409 with `Retry-After: 5` (if
   the first finished within the 1 s wait, the second is a dedupe with `created: false`; repeat with
   a slower review). When both have ended,
   `select count(*) from job_states where job_id like 'artifact-review:%' and created_at > <test start>`
   returns 0. Ticket rows written before this release stay; this PR does not clean them up.

## Tests

Run from the worktree with the main clone's venv:

```
/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/python -m pytest \
  tests/test_ingest_approved.py tests/test_mcp_stdio_proxy.py tests/test_ingest_artifacts.py \
  tests/test_jobstore_state.py tests/test_issue_stage_machine.py tests/test_emit_resumable.py
```

Expected: all pass, none newly skipped. New tests: renewal on the real session store, crash as an
expired lease, renewal thread, at most two session lists per waiter, real-JobStore admission
(success, dedupe, failure, caller cancelled during the review, caller cancelled during the grant), `JobStateStore.delete`, router mapping (three cases),
fenced step (plain and mixed fences), readback unknown, readiness gate.

## Rollback

Revert the PR. No schema or data change: deleted ticket rows are not needed by anything, and a
lease written with the 60 s TTL expires on its own.

## Draft review

Codex plan review, read-only, `codex exec --sandbox read-only`, 2026-12-05.

Round 1: NOT READY. Five findings, all confirmed and fixed in this draft; the spec was revised and
re-approved for the two that came from it.

- F1 (high) cancellation: the ticket was kept on cancel but nothing ended it cleanly. Fixed: the
  delete moved into the worker thread, `_durable_admit` writes no end state for an `operation`, a
  cap-one cancellation test was added. The stopped heartbeat after a cancelled caller is shared with
  `process_async` and is listed under "Not fixed here" with a follow-up issue.
- F2 (high) lease tests could pass without a real extension. Fixed: step 1 tests the real
  `PlanSessionStore` across the original and the renewed deadline, in `tests/test_jobstore_state.py`,
  which is in the final run. The fake-based test in step 2 now only claims what it shows.
- F3 (medium) mixed fences (`~~~` inside a four-backtick block) still made steps. Fixed: one helper
  tracks the opening fence, used by `_section` and the step loop; mixed-fence test case added.
- F4 (medium) the readback test lacked `PFACTORY_AIFACTORY_HANDSHAKE=1`. Fixed: flag set, `get` call
  asserted, signing key passed explicitly in both step 6 tests.
- F5 (medium) the post-release check could fail on a correct build. Fixed: slow review, cap ≥ 2,
  count limited to rows created by the check.
- Refuted claim of the draft: the crash snapshot holds a persisted `ingested` session, not
  `reviewing`. Wording fixed in step 2 and in the spec.
- Unverified by the reviewer: full test run and hooks (read-only sandbox), Postgres behaviour.

Round 2: NOT READY. All round 1 fixes confirmed except F1, which was incomplete. Two findings, both
confirmed and fixed in this draft; the spec was revised and re-approved for both.

- B1 (high) a caller cancelled during the grant strands the ticket: the worker that deletes it never
  runs. Fixed: `ingest_approved_async` deletes the ticket when the request ends before the worker
  has started; a cap-one test cancels during `try_start` and checks removal and slot reuse.
- B2 (medium) a renewal in flight at cleanup could revive an expired claim for another 60 s. Fixed:
  `renew_emit_lease` matches a live lease only; the real-store test asserts that an expired lease is
  not renewed.
- Unverified by the reviewer: test run, hooks, Postgres behaviour, the deployed check.

The review limit for this wave is two rounds, so the round 2 fixes were not reviewed again. The diff
review (codex) must check B1 and B2 against the code. Review output is advice, not approval.

## Deviations

- Step 1 requires an owner decision. PostgreSQL `now()` is fixed at transaction start, so a
  renewal blocked on a row lock can extend a claim after its deadline. The approved single
  `UPDATE` using `_now_and_until()` remains in place. The plan needs to specify a wall-clock
  check after acquiring the row lock and a PostgreSQL regression test that holds the lock
  across the deadline.
- Step 2 starts the renewal thread inside the claim cleanup `try`. If `Thread.start()` raises,
  cleanup deletes the owned claim and the original error propagates.
  `test_claim_is_released_if_renewal_cannot_start` failed before the fix because the claim row
  remained, and passed after it.
- Step 3's ticket-insert cancellation test now blocks before the real upsert, releases the
  insert independently of request completion, and verifies removal of the exact ticket after
  the insert and cancellation finish. `test_caller_cancelled_during_the_ticket_insert_leaves_no_row`
  failed when the wait for the insert in `_drop_after_insert` was temporarily removed, and
  passed with the wait restored.
- Step 7's pre-commit pytest hook remains blocked on `dev` as well. The standalone MCP server
  needs the `mcp` 1.x `Server` API and the web server requires `mcp>=2.0`. With `mcp` 2.3.0,
  `apps/backend/.venv/bin/python -m pytest -q tests/test_mcp_server.py::TestStdioJsonRpc::test_initialize_and_list_seven_tools`
  failed with EOF. Running the standalone server directly showed that `Server` has no
  `list_tools` attribute. The hook, standalone server, smoke test, and web requirement match
  `origin/dev`. The full hook was not rerun. Targeted results with the requested interpreter
  follow.

  ```sh
  apps/backend/.venv/bin/python -m pytest -q \
    tests/test_ingest_approved.py tests/test_mcp_stdio_proxy.py tests/test_ingest_artifacts.py \
    tests/test_jobstore_state.py tests/test_issue_stage_machine.py tests/test_emit_resumable.py
  ```

  All 143 passed. Running the two review regressions separately also passed both.
  `ruff check apps/backend/plan/service.py tests/test_ingest_approved.py` reported the same
  35 diagnostics as `HEAD`, with zero added. `git diff --check` passed.

- Step 8 (Codex, 2026-12-12): `clock_timestamp()` in the single `UPDATE`, as planned, still renewed an expired lease on PostgreSQL 16. With a lock-only blocker the tuple is unchanged, so PostgreSQL kept the predicate it evaluated before the wait. The renewal transaction therefore first takes `SELECT ... FOR UPDATE` on the owner's row, then runs the `UPDATE` with `clock_timestamp()`. The branch is gated on `supports_row_locking`; SQLite is unchanged.
- Dev merge (2026-12-12): `origin/dev` was merged into the branch. `service.py` keeps dev's detached run (#1168/#1188) with this plan's rule that an `operation` owns its row's end state. The two #1168 tests in `tests/test_plan_service_durable_state.py` now use an operation that ends its own row (commit 572ada4e).

- After the dev merge, the "heartbeat stops when the caller is cancelled" follow-up in this plan is obsolete: dev's #1168 keeps renewing until the worker ends (`test_cancelled_caller_keeps_renewing_until_the_worker_ends`). No follow-up issue is opened for it.

## Evidence

- 8 red: `TEST_POSTGRES_URL=<throwaway postgres:16> python -m pytest -q tests/postgres/test_emit_lease_renew_pg.py` → with `func.now()`: `assert await renewal is False` → `E assert True is False`, 1 failed (Codex run 103278c6)
- 8: same command with the row lock and `clock_timestamp()` → 1 passed; `pytest tests/test_jobstore_state.py tests/test_ingest_approved.py tests/postgres/test_emit_lease_renew_pg.py` without PostgreSQL → 55 passed, 1 skipped


## Review triage

- codex-plan r1: not obtained (the plan reviews ran before the triage format was used; their findings are in the spec and plan revision commits)
- codex-diff r1: 1 finding
- codex-diff r1 F1 [blocker] renewal must check lease expiry after acquiring the PostgreSQL row lock => fixed (plan step 8, commit 46d698a4)
- claude-diff r1: 7 findings
- claude-diff r1 F1 the plain `process` failure path lost its cancelled-caller test in the merge => fixed (`test_cancelled_caller_process_failure_still_records_failed`)
- claude-diff r1 F2 the plan's heartbeat follow-up is obsolete after dev's #1168 => fixed (Deviations note)
- claude-diff r1 F3 CI postgres-acceptance has not run on this head => fixed (runs on the PR; merge only on green)
- claude-diff r1 F4 the slot-freed assertion passes through `or ran` and would hang, not fail => fixed (`asyncio.wait_for` with a timeout, assert `ran == [1]`)
- claude-diff r1 F5 a test name no longer matches what it asserts => fixed (renamed `test_cancelled_caller_operation_ends_its_own_row`)
- claude-diff r1 F6 two new I001 import-sort warnings in test files => fixed (`ruff --select I001 --fix`)
- claude-diff r1 F7 a backtick line with backticks in its info string opens a fence => rejected: same as the old regex and the approved rule; low impact
