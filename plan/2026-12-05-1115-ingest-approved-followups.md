---
status: draft
issue: 1115
spec: spec/2026-12-05-1115-ingest-approved-followups.md
coders:        # this wave is Fable-only: every step goes to a Claude Code worker
  1: claude    # independent: store method with its own test
  2: claude    # heavy and long: claim, renewal thread and wait loop in one hot function
  3: claude    # needs step 2 merged in the same file; own check on the real JobStateStore
  4: claude    # independent: router only, own route tests
  5: claude    # independent: parser only, own test
  6: claude    # independent: tests only
  7: claude    # last: changelog and the full check
tiers:
  1: "standard — one new SQL UPDATE and its fake, with a regression test"
  2: "heavy — concurrency: claim lease, renewal thread, cross-replica wait"
  3: "heavy — admission cap rows: a wrong end state leaks or frees a slot"
  4: "standard — status mapping on one route, with route tests"
  5: "light — six lines in one parser loop, one new test"
  6: "standard — two new service-path tests, no product code"
  7: "light — changelog entry and the full test run"
reviewers:
  - codex (plan)   # plan review before approval (wave rule)
  - codex (diff)   # diff review by a provider other than the implementer
files:
  - apps/backend/plan/service.py                          # ingest-approved block, store Protocol, _durable_admit operation branch
  - apps/backend/plan/ingest/artifacts.py                 # step loop
  - apps/web-server/server/jobstore/plan_session_store.py # renew_emit_lease
  - apps/web-server/server/jobstore/store.py              # JobStateStore.delete
  - apps/web-server/server/mcp_stdio/router.py            # ingest-approved error mapping
  - tests/fake_session_store.py                           # renew_emit_lease
  - tests/test_ingest_approved.py
  - tests/test_ingest_artifacts.py
  - tests/test_mcp_stdio_proxy.py
  - tests/test_jobstore_state.py
  - tests/test_plan_session_store.py                      # only if it exists; else the store test goes in tests/test_jobstore_state.py
  - CHANGELOG.md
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
  setting `emit_lease_until = now + ttl` where `session_id` and `emit_lease_owner` match; False when
  no row matched. `acquire_emit_lease` is not changed (it returns False for the same owner, checked at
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
- **Job row.** The `artifact-review:<uuid>` row is deleted when the request ends: on success, on
  dedupe and on `Exception`. Not on `asyncio.CancelledError`. New `JobStateStore.delete(job_id) -> bool`.
  `_durable_admit` stops writing `service_status="emitted"` after an `operation`; its `failed` write on
  an exception stays. A failed delete is logged and ignored.
- **Router.** `ArtifactIngestError` → 422 (unchanged). `EmitInProgressError` → 409 with header
  `Retry-After: 5`. `PlanInputError` → 422. Any other `PlanServiceError` → 409 without `Retry-After`.
- **Parser.** A line inside a ``` or `~~~` fence under `## Steps` is appended to the current step and
  never starts a new one.
- **Out of scope.** The emit lease of live emits (`_emit_lock`, `service.py:2536-2585`), the
  issue-intake claim (`service.py:1120-1157`), the schema, the cluster.

## Steps

1. `apps/web-server/server/jobstore/plan_session_store.py` after `_release_coro` (line 224), the store Protocol in `apps/backend/plan/service.py:481-483`, and `tests/fake_session_store.py:69`: add `renew_emit_lease`.
   - Store: `def renew_emit_lease(self, session_id, owner, ttl_seconds) -> bool` running an `update(PlanSessionRow).where(session_id == …, emit_lease_owner == owner).values(emit_lease_until=until).returning(PlanSessionRow.session_id)`, with `until` from `self._now_and_until(ttl)` (the pattern of `_acquire_coro`, lines 189-201).
   - Protocol: one line next to `acquire_emit_lease`.
   - Fake: record the call in a new list `self.renew_calls: list[tuple[str, str, int]]`, return `self.lease.get(session_id) == owner`.
   - Test: in the existing SQLite test file for `PlanSessionStore` (find it with `grep -rln "PlanSessionStore(" tests`; if none, add to `tests/test_jobstore_state.py` using its `sqlite_url` fixture and `PlanSessionRow.metadata.create_all`): insert a row, acquire as owner A with TTL 1, `renew_emit_lease(id, "A", 60)` is True, `acquire_emit_lease(id, "B", 60)` is False, `renew_emit_lease(id, "B", 60)` is False, renew on a missing row is False.
   → verify by `pytest <that test file> -k renew`
   Deps: none
   Traps: the two fakes in `tests/test_issue_stage_machine.py:1413,1466` do not get the method (issue intake never renews; the Protocol is structural). Do not change `acquire_emit_lease`.

2. `apps/backend/plan/service.py`: claim lease, renewal and wait loop in `ingest_approved` (lines 1185-1290) and `_artifact_claim_lock` (lines 541-548); tests in `tests/test_ingest_approved.py`.
   - Next to `_EMIT_LEASE_TTL_DEFAULT` (line 523) add `_ARTIFACT_CLAIM_TTL = 60` and `_ARTIFACT_BUSY = "artifact intake in progress; retry"`. `_artifact_claim_lock` raises `EmitInProgressError(_ARTIFACT_BUSY)`.
   - Below `_artifact_claim_lock` add `_start_claim_renewal(store, claim_id, owner) -> threading.Event`: starts a daemon thread running `while not stop.wait(_ARTIFACT_CLAIM_TTL / 3):` → `store.renew_emit_lease(claim_id, owner, _ARTIFACT_CLAIM_TTL)`; on an exception `logger.warning` and continue; on False, return, logging a warning only if `not stop.is_set()`. Returns `stop`. Read `_ARTIFACT_CLAIM_TTL` as a module global at call time so tests can monkeypatch it.
   - `find()` (lines 1213-1226): raise `EmitInProgressError` in place of `PlanServiceError` for the incomplete list, same text.
   - Wait loop (lines 1236-1254) becomes: `store.upsert(claim_id, payload="{}", seq=0, tenant_id=tenant_id, expected_version=0)`; `if store.acquire_emit_lease(claim_id, owner, _ARTIFACT_CLAIM_TTL): claimed = True; break`; on the last attempt `if existing := find(): return self.get(existing.session_id), False` then `raise EmitInProgressError(_ARTIFACT_BUSY)`; else `time.sleep(0.025)`.
   - Between the loop and the `try:` at line 1255: `stop_renew = _start_claim_renewal(store, claim_id, owner) if claimed else None`. In the `finally:` at line 1287, before `delete_if_lease_owner`: `if stop_renew is not None: stop_renew.set()`.
   - Tests: (a) rename `test_crash_before_review_save_is_not_deduped` (line 146) and rewrite it: inside the patched review, deep-copy `store.rows` and `store.lease`, then raise; after `pytest.raises`, put both copies back (the state a killed process leaves: session `reviewing`, claim leased, nothing cleaned up). Assert `_ingest(PlanService(session_store=store))` raises `EmitInProgressError`; then `store.lease.clear()` (the lease expired) and assert the next `_ingest` returns `created` with a review. (b) new renewal test: `monkeypatch.setattr("plan.service._ARTIFACT_CLAIM_TTL", 0.06)`, a review that waits on an Event until `store.renew_calls` is non-empty (bounded wait of 5 s); assert a renew call for a `__artifact_claim__:` id, and after the request ends wait 0.1 s and assert the call count no longer grows. (c) new test: with `FakeSessionStore` and a claim row leased by another owner (`store.upsert` + `store.acquire_emit_lease` by hand is not possible without the id, so hold the claim with a slow review in a second `PlanService` on the same store, as `test_concurrent_waiter_never_sees_unreviewed_session` at line 173 does), count calls to the waiter's `_list_sessions` and assert at most 2 and the message `in progress; retry`.
   → verify by `pytest tests/test_ingest_approved.py`
   Deps: 1
   Traps: other teams edit `service.py` in this wave: touch only the lines named here. `time` is imported inside the function (line 1234); keep that import where the loop is. `acquire_emit_lease` on the fake records every call in `lease_calls`; no existing test asserts its length for artifact claims, but run the whole file. The fake has no clock: `store.lease.clear()` is how a test expires a lease. Do not join the renewal thread in `finally` (a hung store call must not hold the request).

3. `apps/web-server/server/jobstore/store.py` (after `_get_async`, line 345) and `apps/backend/plan/service.py` `ingest_approved_async` (lines 1292-1312) and `_durable_admit` (lines 1853-1857): delete the admission ticket.
   - `JobStateStore.delete(job_id) -> bool`: `sa_delete(JobState).where(JobState.job_id == job_id)` in `session.begin()`, return `_rowcount(...) > 0`. Add `delete as sa_delete` to the `sqlalchemy` import at line 43.
   - `_durable_admit`: remove the line `await asyncio.to_thread(store.upsert, session_id, service_status="emitted")`; return the operation result directly. Fix the docstring sentence if it mentions the write.
   - `ingest_approved_async`: wrap the `_durable_admit` call: on `Exception`, delete the row and re-raise; on normal return, delete the row and return. The delete is `await asyncio.to_thread(store.delete, job_id)` inside `try/except Exception` with `logger.warning`. Do not catch `BaseException`: on `CancelledError` the row stays and the lease reclaim ends it.
   - Tests: replace `test_async_artifact_review_uses_durable_admission` (`tests/test_ingest_approved.py:219-245`) with a test on the real store: inside the test `pytest.importorskip("sqlalchemy")`, insert `apps/web-server` on `sys.path` as `tests/test_jobstore_state.py:25-27` does, create the schema on a `tmp_path` SQLite file as its `make_store` fixture does (lines 56-73), build `JobStateStore(database_url=url, max_concurrent=1)`, wrap `try_start` to record job ids, run `ingest_approved_async` twice with the same triple. Assert: first call `created`, second not; both recorded ids start with `artifact-review:`; `store.get(id) is None` for both; `store.running_count() == 0`. Add a third case: the review raises `RuntimeError` → the ticket row is gone too. Add one unit test for `JobStateStore.delete` in `tests/test_jobstore_state.py` (True for an existing row, False for a missing one).
   → verify by `pytest tests/test_ingest_approved.py tests/test_jobstore_state.py`
   Deps: 2 (same function block in `service.py`)
   Traps: do not put `importorskip` or the `server.jobstore` import at module level of `tests/test_ingest_approved.py`: it would skip or break the whole file in a venv without SQLAlchemy, and `tests/test_mcp_stdio_proxy.py` imports helpers from this file. The cap counts `lifecycle_state == "running"` only (`store.py:628`); the ticket is `running` from `try_start` until the delete. `_durable_admit`'s `except Exception` upserts `failed`, which would re-create a row deleted earlier: that is why the delete lives in `ingest_approved_async`, after `_durable_admit` has returned or raised. `process_async` also calls `_durable_admit` (line 1787) without `operation`: leave that branch alone. `PlanService(job_store=...)` mirrors the session row into the same store through `_save` → `_mirror`; a SQLite file store handles that, an in-memory URL does not.

4. `apps/web-server/server/mcp_stdio/router.py:760-763` and the import at line 47: split the error mapping.
   - Import `PlanInputError` from `plan.service`.
   - `except EmitInProgressError` → `HTTPException(status_code=409, detail=client_error(exc), headers={"Retry-After": "5"})`; `except PlanInputError` → 422; `except PlanServiceError` → 409. Order: `ArtifactIngestError`, `EmitInProgressError`, `PlanInputError`, `PlanServiceError`.
   - Tests in `tests/test_mcp_stdio_proxy.py`: one parametrized test built like `test_approved_artifact_bounds_and_blob_mismatch` (lines 629-690: `API_TOKEN`, `PlanAccessChecker.check`, `require_repo_project_role` mocked, `proxy.SERVICE` replaced by a `SimpleNamespace` whose `ingest_approved_async` is an async function that raises). Cases: `EmitInProgressError("x")` → 409 and `response.headers["Retry-After"] == "5"`; `PlanInputError("x")` → 422 and no `Retry-After`; `PlanServiceError("x")` → 409 and no `Retry-After`. The artifacts in the body need valid blob SHAs (`_artifacts()` from `tests.test_ingest_approved` has them).
   → verify by `pytest tests/test_mcp_stdio_proxy.py`
   Deps: none
   Traps: `EmitInProgressError` and `PlanInputError` are both `PlanServiceError` subclasses: the base class must be the last `except`. `client_error(exc)` builds the detail; never put `str(exc)` in a response (Gate 5 `raw-exception-in-response`). Change only this route; the other proxy routes delegate to `routes/plan_pipeline.py`.

5. `apps/backend/plan/ingest/artifacts.py:63-68`: track fences in the step loop.
   - Add `fenced = False` before the loop. For each line: `fence = bool(re.match(r"^\s*(```|~~~)", line))`; a new step starts only when `not fenced and not fence and re.match(r"^\d+[.)]\s+", line)`; otherwise append to the current step if there is one; then `if fence: fenced = not fenced`.
   - Test in `tests/test_ingest_artifacts.py` (after line 77): plan text `"## Steps\n1. Build\n```text\n1. not a step\n2) nor this\n```\n2. Test\n"` → `len(epic.children) == 2`, `"1. not a step" in epic.children[0].body`, `epic.children[1].title == "Test"`.
   → verify by `pytest tests/test_ingest_artifacts.py`
   Deps: none
   Traps: the existing test `test_steps_keep_preamble_wrapping_and_code_headings` (line 63) must still pass: fence lines themselves stay in the step body.

6. `tests/test_ingest_approved.py`: two service-path tests, no product code.
   - Readback mismatch → unknown. Follow `test_lost_response_retry_uses_same_downstream_task` (lines 292-343) up to the user approval, with `PFACTORY_EMIT_FALLBACK=1`. Transport fake: `post` returns `{"taskId": "task-1"}`, `get` returns a task whose title differs from the contract's. Check `plan/emit/contract_emit.py:262-330` for how `get` is passed and what `_verify_readback` (lines 85-115) compares; if the service does not hand `http.get` through, use the seam `emit_contract` does offer. Assert `contract_result["outcome"] == "unknown"`, `contract_emit_record["outcome"] == "unknown"` and `aifactory_task_id is None` (the branch at `service.py:3400-3402`).
   - Hard readiness failure blocks emit. `_ready_artifacts()`, approve as a user (lines 306-312), then make the readiness gate fail: `monkeypatch.setattr(type(session.review.readiness), "unwaived_hard_failures", lambda _self, _plan: [SimpleNamespace(check_id="X1")])`. Assert live `emit_contract` raises `PlanServiceError` matching `unwaived hard readiness failures` and the transport saw no call (`service.py:3296-3311`). Rename the existing `test_hard_failure_blocks_approval` only if its name is now misleading; keep its assertions.
   → verify by `pytest tests/test_ingest_approved.py`
   Deps: none (touches the same test file as steps 2 and 3: add at the end of the file)
   Traps: the approval gate (`service.py:3242-3275`) runs before the readiness gate; the test must hold a valid user approval or it proves the wrong gate again. `refresh_readiness` (line 3302) runs before `unwaived_hard_failures`: patch the method, not the stored results. If the read-back retries sleep between attempts, patch the sleep so the test stays under a second. `UserApprovalRequiredError` is a `PlanServiceError`: use `match=` so the test cannot pass on the approval gate.

7. `CHANGELOG.md` under `## Unreleased` (line 3): one `### Bug Fixes` entry, `- **ingest-approved (#1115):** …` naming the 60 s renewed claim, the single 409 message with `Retry-After: 5`, the deleted `artifact-review:*` job rows, the narrowed router mapping and the fenced-step parser fix. Then run the full check.
   → verify by `pytest tests/test_ingest_approved.py tests/test_mcp_stdio_proxy.py tests/test_ingest_artifacts.py tests/test_jobstore_state.py tests/test_issue_stage_machine.py tests/test_emit_resumable.py` and a commit that passes the pre-commit hooks
   Deps: 1-6
   Traps: never skip hooks. The hook uses the main clone's `apps/backend/.venv` on its own; symlink it into the worktree only if a hook asks for it.

## Post-merge

1. None on `dev`. After the next PFactory release is deployed (owner step, not this PR): submit the
   same approved triple twice at once and check that the second answer is 409 with `Retry-After: 5`,
   and that `select count(*) from job_states where job_id like 'artifact-review:%'` returns 0.

## Tests

Run from the worktree with the main clone's venv:

```
/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/python -m pytest \
  tests/test_ingest_approved.py tests/test_mcp_stdio_proxy.py tests/test_ingest_artifacts.py \
  tests/test_jobstore_state.py tests/test_issue_stage_machine.py tests/test_emit_resumable.py
```

Expected: all pass, none newly skipped. New tests: renew (store), crash as expired lease, renewal
thread, at most two session lists per waiter, real-JobStore admission (success, dedupe, failure),
`JobStateStore.delete`, router mapping (three cases), fenced step, readback unknown, readiness gate.

## Rollback

Revert the PR. No schema or data change: deleted ticket rows are not needed by anything, and a
lease written with the 60 s TTL expires on its own.

## Draft review

Pending.

## Deviations

None yet.

## Evidence

None yet.

## Review triage

None yet.
