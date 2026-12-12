---
status: draft
issue: 1209
spec: spec/2026-12-12-1209-admission-second-caller.md
tiers:
  1: "heavy — concurrency: a new conditional UPDATE in the job store that decides whether a running row is failed"
  2: "heavy — concurrency: the admission path refuses a second run and releases a cancelled grant conditionally"
  3: "standard — two route error arms and a changelog line, with a regression test"
reviewers:
  - claude (plan) # steps 1 and 2 are heavy; in this batch the manager (Opus) reviews the plan
  - claude (diff) # the manager (Opus) reviews the diff; the implementer is a separate Fable session
files:
  - plan/2026-12-12-1209-admission-second-caller.md
  - apps/web-server/server/jobstore/store.py
  - apps/backend/plan/service.py
  - apps/web-server/server/routes/plan_pipeline.py
  - tests/test_jobstore_state.py
  - tests/postgres/test_jobstore_for_update.py
  - tests/test_plan_service_durable_state.py
  - tests/test_plan_routes_conflict.py
  - CHANGELOG.md
dependencies: []
---

# Plan: one run per job, and a cancelled grant frees only its own slot

Everything needed is on this page. PFactory, branch `fix/1209-admission-second-caller`. The branch is based on PR #1204's head (`origin/fix/1199-admission-cancel-races`, `304c8fe0`), because #1204 changes the same functions and is not merged yet. The PR targets `dev`. One session does the three steps in order; nothing is handed off.

## Decisions carried from the spec

- **Store:** `JobStateStore` gets `release_grant(job_id, started_at, *, error) -> bool`. It is one UPDATE that sets `service_status` and `lifecycle_state` to `failed`, writes `error` and `ended_at`, and clears the lease, only where the row is `running` and `admission.started_at` equals `started_at`. It returns True when a row matched. No schema change: `try_start` already writes and returns `admission.started_at`.
- **Refusal:** in `PlanService._durable_admit`, a `try_start` answer that is a dict with `granted` exactly `False` raises `EmitInProgressError("session '<id>' is already being processed; retry")`. Nothing is started. `SlotDenied` still waits and retries.
- **Release:** `_release_cancelled_grant` calls `store.release_grant` with the grant's own `admission.started_at` in place of the unconditional `upsert`. #1204's detached release stays.
- **Error class:** `EmitInProgressError` is reused. The stage poller already catches it for the two internal callers and retries on the next tick.
- **Routes:** `plan_pipeline.process` and `plan_pipeline.apply_suggestions` answer 409 for it, by adding it to their `StaleSessionError` arm. `github.py` PR intake is unchanged: it processes a session it has just created.
- **Not chosen:** returning the running session, waiting for the running job, a new column, a new exception class.
- **Accepted costs:** a retry right after a pod crash gets 409 until the dead pod's lease lapses (600 s by default). An edit or accepted suggestions are saved before the 409.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A caller whose try_start answers granted False starts no work and gets an already being processed error | test_second_caller_of_a_running_job_is_refused in tests/test_plan_service_durable_state.py, red before step 2 | pre-merge |
| O2 The release of a cancelled grant fails the row only while that grant still owns it, in the PostgreSQL store, the SQLite store and the fake | two release_grant tests in tests/test_jobstore_state.py, test_release_grant_is_conditional_on_postgres on a real PostgreSQL, and test_cancelled_grant_leaves_a_later_grant_of_the_row_alone on the fake, each red before its step | pre-merge |
| O3 The process and suggestions/apply routes answer 409 for that error | test_process_of_a_running_session_is_409 in tests/test_plan_routes_conflict.py, both routes, red before step 3 | pre-merge |
| O4 Existing behaviour is otherwise unchanged | the three existing test files pass with one test updated; the Tests section commands pass | pre-merge |

## Steps

1. Store: add `release_grant`, tests first.
   Apply the two test hunks below, run the check and record the failures as `- 1 red:`. Then apply the `store.py` hunk: the new method goes directly above `def heartbeat` (line 380).

   ```diff
   diff --git a/tests/test_jobstore_state.py b/tests/test_jobstore_state.py
   --- a/tests/test_jobstore_state.py
   +++ b/tests/test_jobstore_state.py
   @@ -399,6 +399,39 @@ def test_reclaim_is_idempotent_and_single_shot_under_concurrency(make_store):
        assert store.reclaim_expired() == 0
 
 
   +def test_release_grant_fails_only_the_grant_that_still_owns_the_row(make_store):
   +    """#1209: a cancelled caller's release must not fail a later grant of the row."""
   +    store = make_store(max_concurrent=1)
   +    store.upsert("j", service_status="ingested")
   +    first = store.try_start("j")["admission"]["started_at"]
   +    assert store.release_grant("j", "not-this-grant", error="stale") is False
   +    assert store.get("j")["lifecycle_state"] == "running"
   +
   +    assert store.release_grant("j", first, error="caller cancelled") is True
   +    row = store.get("j")
   +    assert (row["lifecycle_state"], row["service_status"]) == ("failed", "failed")
   +    assert row["error"] == "caller cancelled"
   +    assert row["ended_at"] is not None
   +    assert store.running_count() == 0  # the slot is free again
   +
   +    second = store.try_start("j")["admission"]["started_at"]
   +    assert second != first
   +    assert store.release_grant("j", first, error="stale") is False  # a later grant owns it
   +    row = store.get("j")
   +    assert row["lifecycle_state"] == "running"
   +    assert row["admission"]["started_at"] == second
   +
   +
   +def test_release_grant_ignores_a_row_that_is_not_running(make_store):
   +    store = make_store()
   +    store.upsert("j", service_status="ingested")
   +    started = store.try_start("j")["admission"]["started_at"]
   +    store.upsert("j", service_status="processed")
   +    assert store.release_grant("j", started, error="late") is False
   +    assert store.get("j")["service_status"] == "processed"
   +    assert store.release_grant("missing", started, error="late") is False
   +
   +
    def test_heartbeat_only_renews_a_running_row(make_store):
        store = make_store()
        store.upsert("q", service_status="ingested")
   diff --git a/tests/postgres/test_jobstore_for_update.py b/tests/postgres/test_jobstore_for_update.py
   --- a/tests/postgres/test_jobstore_for_update.py
   +++ b/tests/postgres/test_jobstore_for_update.py
   @@ -121,3 +121,22 @@ def test_double_start_same_job_is_safe(test_postgres_url, pg_schema):
 
        # Idempotent: the job is running exactly once regardless of the races.
        assert store.running_count() == 1
   +
   +
   +@pytest.mark.usefixtures("pg_schema")
   +def test_release_grant_is_conditional_on_postgres(test_postgres_url):
   +    """#1209: the release UPDATE matches ``admission.started_at`` in a real JSON column."""
   +    store = JobStateStore(database_url=test_postgres_url, max_concurrent=1)
   +    store.upsert("j", service_status="ingested")
   +    first = store.try_start("j")["admission"]["started_at"]
   +    assert store.release_grant("j", "not-this-grant", error="stale") is False
   +    assert store.release_grant("j", first, error="caller cancelled") is True
   +    assert store.get("j")["lifecycle_state"] == "failed"
   +    assert store.running_count() == 0
   +
   +    second = store.try_start("j")["admission"]["started_at"]
   +    assert store.release_grant("j", first, error="stale") is False
   +    row = store.get("j")
   +    assert row["lifecycle_state"] == "running"
   +    assert row["admission"]["started_at"] == second
   +    store.close()
   ```

   ```diff
   diff --git a/apps/web-server/server/jobstore/store.py b/apps/web-server/server/jobstore/store.py
   --- a/apps/web-server/server/jobstore/store.py
   +++ b/apps/web-server/server/jobstore/store.py
   @@ -377,6 +377,35 @@ class JobStateStore:
            ttl = lease_ttl_seconds() if ttl_seconds is None else ttl_seconds
            return _now() + timedelta(seconds=ttl)
 
   +    def release_grant(self, job_id: str, started_at: str, *, error: str) -> bool:
   +        """Fail ``job_id`` only while the grant stamped ``started_at`` still owns it (#1209).
   +
   +        For a caller cancelled before it saw its grant. False when the row is no
   +        longer ``running`` or a later grant has replaced ``admission.started_at``:
   +        that row belongs to someone else's run and is left alone.
   +        """
   +        return bool(self._run(self._release_grant_async(job_id, started_at, error)))
   +
   +    async def _release_grant_async(self, job_id: str, started_at: str, error: str) -> bool:
   +        async with self._sessionmaker() as session, session.begin():
   +            res = await session.execute(
   +                update(JobState)
   +                .where(
   +                    JobState.job_id == job_id,
   +                    JobState.lifecycle_state == "running",
   +                    JobState.admission["started_at"].as_string() == started_at,
   +                )
   +                .values(
   +                    service_status="failed",
   +                    lifecycle_state="failed",
   +                    error=error,
   +                    ended_at=_now(),
   +                    lease_expires_at=None,
   +                )
   +                .execution_options(synchronize_session=False)
   +            )
   +            return _rowcount(res) > 0
   +
        def heartbeat(self, job_id: str, *, ttl_seconds: int | None = None) -> bool:
            """Renew ``job_id``'s lease; True when a ``running`` row was renewed.
 
   ```

   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_jobstore_state.py
   TEST_POSTGRES_URL=postgresql+asyncpg://<user>@127.0.0.1:<port>/<db> env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider -m postgres tests/postgres/test_jobstore_for_update.py -rs
   ```
   Expected before the `store.py` hunk: 2 failed in the first command (`AttributeError: 'JobStateStore' object has no attribute 'release_grant'`) and 1 failed in the second. Expected after: no failure, and no skip in the second command.
   Deps: none
   Traps:
   - The PostgreSQL test skips without `TEST_POSTGRES_URL`. A skip is not evidence. Start a throwaway server in the scratchpad (`nix shell nixpkgs#postgresql`, `initdb --auth=trust`, `pg_ctl ... -o '-p <free port> -k <dir> -c listen_addresses=127.0.0.1'`, `createdb`), run the test, then stop it and delete the directory. Never point the test at a shared database: the fixture drops and recreates `job_states`.
   - `admission` is a `JSON` column, not `JSONB`. Use `JobState.admission["started_at"].as_string()`; it renders `->>` on PostgreSQL and `json_extract` on SQLite.
   - `_rowcount` and `_now` already exist in `store.py`; do not add helpers.
   - Do not change `try_start`. Its `granted` flag and its idempotent answer are part of the contract and have their own tests.
   - Do not reformat `tests/test_jobstore_state.py`; `ruff format --check` already fails on it at the base, and the diff must stay small.

2. Service: refuse a second run and release conditionally, tests first.
   Apply the test hunk below, run the check and record the failures as `- 2 red:`. Then apply the `service.py` hunk: the release call is in `_release_cancelled_grant` (line 1885, the `store.upsert` at 1902), the refusal is in `_durable_admit` right after `await asyncio.shield(grant)` (line 1966).

   ```diff
   diff --git a/tests/test_plan_service_durable_state.py b/tests/test_plan_service_durable_state.py
   --- a/tests/test_plan_service_durable_state.py
   +++ b/tests/test_plan_service_durable_state.py
   @@ -24,7 +24,7 @@ import time
 
    import pytest
 
   -from plan.service import PlanService
   +from plan.service import EmitInProgressError, PlanService
 
 
    class FakeStore:
   @@ -46,6 +46,7 @@ class FakeStore:
            self._lock = threading.Lock()
            self.upsert_calls: list[tuple[str, str]] = []
            self.heartbeats: list[str] = []
   +        self.grants = 0
 
        def upsert(self, job_id, *, service_status, **kw):
            with self._lock:
   @@ -67,8 +68,20 @@ class FakeStore:
                if self.max_concurrent > 0 and running >= self.max_concurrent:
                    raise FakeStore.SlotDenied("cap reached")
                row["service_status"] = "processing"
   +            self.grants += 1
   +            row["admission"] = {"started_at": f"grant-{self.grants}"}
                return {**row, "granted": True}
 
   +    def release_grant(self, job_id, started_at, *, error) -> bool:
   +        """Fail the row only while the grant stamped ``started_at`` owns it (#1209)."""
   +        with self._lock:
   +            row = self.rows.get(job_id, {})
   +            owned = (row.get("admission") or {}).get("started_at") == started_at
   +            if row.get("service_status") != "processing" or not owned:
   +                return False
   +            row.update(service_status="failed", error=error)
   +            return True
   +
        def heartbeat(self, job_id, *, ttl_seconds=None) -> bool:
            """Renew a running row's lease; False when there is nothing running."""
            with self._lock:
   @@ -463,15 +476,78 @@ async def test_cancelled_second_caller_leaves_the_running_job():
 
 
    @pytest.mark.asyncio
   -@pytest.mark.parametrize("failure", ["grant", "upsert"])
   +@pytest.mark.parametrize("failure", ["grant", "release"])
    async def test_cancelled_grant_errors_still_raise_cancelled(failure, monkeypatch, caplog):
        store = BlockingGrantStore("error" if failure == "grant" else "grant")
   -    if failure == "upsert":
   +    if failure == "release":
 
   -        def fail_upsert(*_args, **_kwargs):
   -            raise RuntimeError("upsert failed")
   +        def fail_release(*_args, **_kwargs):
   +            raise RuntimeError("release failed")
 
   -        monkeypatch.setattr(store, "upsert", fail_upsert)
   +        monkeypatch.setattr(store, "release_grant", fail_release)
        with caplog.at_level(logging.WARNING, logger="plan.service"):
            await _cancel_during_grant(store)
        assert any(r.name == "plan.service" and r.levelno == logging.WARNING for r in caplog.records)
   +
   +
   +# ── one run per job; a cancelled grant frees only its own slot (#1209) ───────
   +
   +
   +class AnswerInFlightStore(FakeStore):
   +    """The first grant is committed, but its answer has not reached the caller yet."""
   +
   +    def __init__(self) -> None:
   +        super().__init__()
   +        self.committed = threading.Event()
   +        self.release = threading.Event()
   +
   +    def try_start(self, job_id):
   +        result = super().try_start(job_id)
   +        if result["granted"] and self.grants == 1:
   +            self.committed.set()
   +            assert self.release.wait(timeout=5.0)
   +        return result
   +
   +
   +@pytest.mark.asyncio
   +async def test_second_caller_of_a_running_job_is_refused():
   +    """A caller told the job already runs starts no second run (#1209)."""
   +    store = AnswerInFlightStore()
   +    svc = PlanService(persist=False, job_store=store)
   +    ran = threading.Event()
   +    try:
   +        first = asyncio.create_task(svc._durable_admit("j", operation=lambda: None))
   +        await _wait_until(store.committed.is_set)
   +        first.cancel()  # cancelled while its granted answer is in flight
   +        with pytest.raises(EmitInProgressError, match="already being processed"):
   +            await asyncio.wait_for(svc._durable_admit("j", operation=ran.set), 5)
   +        assert not ran.is_set()
   +        assert store.rows["j"]["service_status"] == "processing"  # the first grant still holds
   +        store.release.set()
   +        with pytest.raises(asyncio.CancelledError):
   +            await first
   +        await _wait_until(lambda: store.rows["j"]["service_status"] == "failed")
   +        assert "#1188" in store.rows["j"]["error"]
   +    finally:
   +        store.release.set()
   +
   +
   +@pytest.mark.asyncio
   +async def test_cancelled_grant_leaves_a_later_grant_of_the_row_alone():
   +    """The release fails the row only while its own grant still owns it (#1209)."""
   +    store = AnswerInFlightStore()
   +    svc = PlanService(persist=False, job_store=store)
   +    try:
   +        first = asyncio.create_task(svc._durable_admit("j", operation=lambda: None))
   +        await _wait_until(store.committed.is_set)
   +        first.cancel()
   +        # The row was reclaimed and granted again before the first release ran.
   +        store.rows["j"]["admission"] = {"started_at": "a-later-grant"}
   +        store.release.set()
   +        with pytest.raises(asyncio.CancelledError):
   +            await first
   +        await _wait_until(lambda: not svc._detached_runs)
   +        assert store.rows["j"]["service_status"] == "processing"
   +        assert "error" not in store.rows["j"]
   +    finally:
   +        store.release.set()
   ```

   ```diff
   diff --git a/apps/backend/plan/service.py b/apps/backend/plan/service.py
   --- a/apps/backend/plan/service.py
   +++ b/apps/backend/plan/service.py
   @@ -1898,10 +1898,11 @@ class PlanService:
                return
            if isinstance(result, dict) and result.get("granted") is True:
                try:
   +                # Conditional: a later grant of this row is another caller's run (#1209).
                    await asyncio.to_thread(
   -                    store.upsert,
   +                    store.release_grant,
                        session_id,
   -                    service_status="failed",
   +                    (result.get("admission") or {}).get("started_at"),
                        error="caller cancelled before work started (#1188)",
                    )
                except Exception:  # noqa: BLE001
   @@ -1963,7 +1964,12 @@ class PlanService:
                    # Grant happens in a worker thread (the store's sync API drives
                    # its own loop via asyncio.run; calling it on the event loop
                    # would conflict), so run it via to_thread.
   -                await asyncio.shield(grant)
   +                granted = await asyncio.shield(grant)
   +                if isinstance(granted, dict) and granted.get("granted") is False:
   +                    # The row is another caller's run: never start a second one (#1209).
   +                    raise EmitInProgressError(
   +                        f"session {session_id!r} is already being processed; retry"
   +                    )
                    break
                except asyncio.CancelledError:
                    # #1199: detached, so a second cancellation cannot skip the release.
   ```

   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_plan_service_durable_state.py
   ```
   Expected before the `service.py` hunk: 3 failed (`test_second_caller_of_a_running_job_is_refused`, `test_cancelled_grant_leaves_a_later_grant_of_the_row_alone`, `test_cancelled_grant_errors_still_raise_cancelled[release]`). Expected after: no failure.
   Deps: 1
   Traps:
   - Compare with `is False`, not falsiness. A store answer without a `granted` key (older fakes in other test files) must keep working.
   - The refusal is raised inside the `try` of the grant loop. Its `except` arms are `CancelledError` and `SlotDenied` only, so it propagates; do not add an arm that swallows it.
   - Raise before `on_granted()`, the lease renewal task and the work task are created, so a refused caller leaves nothing behind.
   - Keep #1204's detached release task and its name `release-grant:<job id>`; `ingest_approved_async` waits on that name.
   - `EmitInProgressError` is already defined in `service.py` and exported; no import is needed there.
   - `ingest_approved_async` uses a new ticket id per call, so it can never be refused. Do not touch it.
   - The fake store's `release_grant` must not append to `upsert_calls`; two existing tests assert that list is empty.

3. Routes: answer 409, tests first, and the changelog line.
   Apply the test hunk below, run the check and record the two failures as `- 3 red:`. Then apply the `plan_pipeline.py` hunk (the `StaleSessionError` arms at lines 652 and 701). Add this line at the top of `### Bug Fixes` under `## Unreleased` in `CHANGELOG.md`:

   ```markdown
   - **admission (#1209):** processing a session that is already being processed answers 409 instead of starting a second pipeline on the same slot, and a cancelled caller's release no longer fails a row that a later grant took over.
   ```

   ```diff
   diff --git a/tests/test_plan_routes_conflict.py b/tests/test_plan_routes_conflict.py
   --- a/tests/test_plan_routes_conflict.py
   +++ b/tests/test_plan_routes_conflict.py
   @@ -69,6 +69,9 @@ def _call(route: str):
                sid, pp.RejectBody(approver="a", feedback="f"), _Request(), None
            ),
            "process": lambda: pp.process(sid, _Request(), None),
   +        "apply_suggestions": lambda: pp.apply_suggestions(
   +            sid, pp.ApplySuggestionsBody(accepted=[]), _Request(), None
   +        ),
        }
        return asyncio.run(calls[route]())
 
   @@ -132,6 +135,13 @@ def test_stale_write_is_409(monkeypatch, route):
        assert _status(monkeypatch, route, exc) == 409
 
 
   +@pytest.mark.parametrize("route", ["process", "apply_suggestions"])
   +def test_process_of_a_running_session_is_409(monkeypatch, route):
   +    """#1209: "already being processed" is a retry, not a missing session (404)."""
   +    exc = pp.EmitInProgressError("session 'PLAN-1' is already being processed; retry")
   +    assert _status(monkeypatch, route, exc) == 409
   +
   +
    @pytest.mark.parametrize(
        ("route", "status"),
        [("emit", 400), ("emit_contract", 400), ("approve", 400), ("discard", 400), ("process", 404)],
   ```

   ```diff
   diff --git a/apps/web-server/server/routes/plan_pipeline.py b/apps/web-server/server/routes/plan_pipeline.py
   --- a/apps/web-server/server/routes/plan_pipeline.py
   +++ b/apps/web-server/server/routes/plan_pipeline.py
   @@ -649,7 +649,8 @@ async def process(
                    criteria=updates.criteria,
                )
            return _session_dict(await SERVICE.process_async(session_id))
   -    except StaleSessionError as exc:  # another replica changed the session (#758)
   +    # Stale: another replica changed the session (#758). In progress: it is already running (#1209).
   +    except (EmitInProgressError, StaleSessionError) as exc:
            raise HTTPException(status_code=409, detail=client_error(exc)) from exc
        except ArtifactSessionError as exc:
            raise HTTPException(status_code=409, detail=client_error(exc)) from exc
   @@ -698,7 +699,8 @@ async def apply_suggestions(
                session = await service.process_async(session_id)
            else:
                session = service.get(session_id)
   -    except StaleSessionError as exc:  # another replica changed the session (#758)
   +    # Stale: another replica changed the session (#758). In progress: it is already running (#1209).
   +    except (EmitInProgressError, StaleSessionError) as exc:
            raise HTTPException(status_code=409, detail=client_error(exc)) from exc
        except ArtifactSessionError as exc:
            raise HTTPException(status_code=409, detail=client_error(exc)) from exc
   ```

   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_plan_routes_conflict.py
   ```
   Expected before the `plan_pipeline.py` hunk: 2 failed, both `assert 404 == 409`. Expected after: no failure.
   Deps: 2
   Traps:
   - There are eight `except StaleSessionError` arms with the same comment in `plan_pipeline.py`. Change only the two that follow `process_async`: in `process` (line 652) and in `apply_suggestions` (line 701).
   - `EmitInProgressError` is already imported in `plan_pipeline.py` (line 53).
   - Do not add `Retry-After`; the other 409 arms in this file do not send it.
   - `github.py` stays unchanged.

## Post-merge

None. If #1204 is squash-merged into `dev` before this PR, merge `origin/dev` into this branch (no rebase, no force push) so the diff shows only this change.

## Tests

```bash
env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_plan_service_durable_state.py tests/test_jobstore_state.py tests/test_plan_routes_conflict.py
TEST_POSTGRES_URL=<throwaway server> env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider -m postgres tests/postgres/test_jobstore_for_update.py -rs
env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server apps/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/ apps/backend/tests apps/web-server/tests
PATH=apps/backend/.venv/bin:$PATH env -u PYTHONPATH python scripts/ratchet_lint.py --base origin/fix/1199-admission-cancel-races --package apps/backend --package apps/web-server --package scripts
ruff format --check apps/backend/plan/service.py apps/web-server/server/jobstore/store.py apps/web-server/server/routes/plan_pipeline.py tests/test_plan_service_durable_state.py tests/test_plan_routes_conflict.py tests/postgres/test_jobstore_for_update.py
```

Prototype result on `304c8fe0` (then reverted): the first command gave 7 failed, 72 passed with the tests alone and 79 passed with the code; the PostgreSQL command gave 1 failed, 2 passed and then 3 passed on a throwaway PostgreSQL. `ruff check` counts on the seven files were unchanged. The third command and the ratchet were not run on the prototype. Use the ratchet base `origin/dev` once #1204 has merged.

## Rollback

Revert the squash commit on `dev`. No data changes: `release_grant` writes only what the old `upsert` wrote, to fewer rows. After a revert a second caller again starts a concurrent run and the release is unconditional again.

## Deviations

None yet.

## Evidence

None yet.

## Review triage

None yet.
