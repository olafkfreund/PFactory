"""Postgres-backed job-state store with multi-replica-safe admission.

RFC-0016 #217. Replaces PFactory's per-pod in-memory ``_sessions`` dict and
the optional per-pod JSON mirror with a row per job in shared Postgres, so
state survives a restart and is consistent across replicas.

Threading / async model
-----------------------
PFactory's ``process()`` runs in a worker thread (``asyncio.to_thread``,
#219), and the store's public methods are synchronous. Rather than spin up a
fresh event loop + connection per call (``asyncio.run`` + ``NullPool``, which
pays a full TCP+auth handshake on every ``_save`` and made the
whole-suite-against-Postgres lane time out), the store owns **one dedicated
background event loop in its own thread** with a normal **pooled** async
engine bound to that loop. Sync calls marshal their coroutine onto that loop
via :func:`asyncio.run_coroutine_threadsafe` and block for the result. This
keeps a persistent connection pool (fast, no per-call reconnect) while still
being safe from any thread, and keeps the store independent of the app's
request-loop engine (``server.database.engine``).

Concurrency rule (conventions §1)
---------------------------------
:meth:`try_start` grants a concurrency slot inside a single transaction. To be
both deadlock-free AND cap-correct under real multi-replica concurrency it
serialises the count-then-flip critical section with a transaction-scoped
``pg_advisory_xact_lock`` (a single, totally-ordered gate) rather than a
``FOR UPDATE`` over the whole in-flight set (which deadlocks when two
transactions lock different rows and wait on each other). Two replicas racing
for the last slot serialise cleanly on the advisory lock, so the cap can never
be exceeded and a ``job_id`` cannot be double-started.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from concurrent.futures import Future
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    and_,
    bindparam,
    case,
    delete as sa_delete,
    exists,
    func,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from server.db_pool import pool_kwargs

from .lifecycle import (
    IN_FLIGHT_LIFECYCLE,
    TERMINAL_LIFECYCLE,
    TERMINAL_NATIVE_STATUSES,
    lifecycle_state_for,
)
from .models import JOB_STATE_SCHEMA_VERSION, JobState
from .plan_session_models import PlanSessionRow

logger = logging.getLogger(__name__)


def _rowcount(result: Any) -> int:
    """Rows affected by an UPDATE, as an int.

    SQLAlchemy's async facade types the return as ``Result[Any]``, which has no
    declared ``rowcount``, so every call site read as a net-new mypy --strict
    error. Doing the narrowing once here keeps the three reclaim/renew paths
    honest instead of spreading identical ignores across them.
    """
    return int(result.rowcount or 0)


# Fixed key for the admission critical-section advisory lock (Postgres). Any
# stable 64-bit int works; this one is arbitrary but constant so every replica
# (and every grant) contends on the SAME lock. Scoped to pfactory's plan
# admission only.
_ADMISSION_LOCK_KEY = 0x5046414354 & 0x7FFFFFFFFFFFFFFF  # "PFACT" as int, masked

# Reason stamped on a row reclaimed from a dead owner (never-overclaim: a
# terminal failure MUST carry a reason).
_RECLAIM_ERROR = (
    "lease expired: the owning replica died mid-plan (pod killed, OOM, "
    "evicted or node lost) without stamping a terminal status; the row was "
    "reclaimed so its admission slot is not leaked (#300)"
)


class SlotDenied(RuntimeError):
    """Raised by :meth:`JobStateStore.try_start` when the cap is reached.

    The caller decides whether to wait-and-retry (queue) or surface the
    back-pressure. PFactory's admission gate retries with backoff so callers
    queue rather than error, preserving the in-memory semaphore's behaviour.
    """


def jobstore_enabled() -> bool:
    """True when a real ``DATABASE_URL`` is configured (Postgres or sqlite).

    Whitespace-only is treated as unset. When false, PFactory keeps the
    in-memory store and logs that it is not multi-replica safe.
    """
    return bool(os.environ.get("DATABASE_URL", "").strip())


def lifecycle_filter() -> tuple[str, ...]:
    """The lifecycle states a fresh replica reconstructs in-flight from."""
    return IN_FLIGHT_LIFECYCLE


def _now() -> datetime:
    return datetime.now(UTC)


def lease_ttl_seconds() -> int:
    """How long a ``running`` row is trusted without a heartbeat (#300).

    From ``PFACTORY_PLAN_LEASE_TTL_SECONDS`` (default 600s = 10min). This is a
    calibration knob, not a constant: the TTL MUST exceed the longest gap
    between two heartbeats of a HEALTHY plan, or a live long-running plan gets
    reclaimed out from under itself — which is worse than the leak it fixes.
    600s is ~10x the heartbeat interval below and comfortably longer than the
    heaviest real plan (the RFC-0010 recon git-clone; the rest of planning is
    deterministic and sub-second), so only a genuinely dead owner lapses.
    """
    try:
        return int(os.environ.get("PFACTORY_PLAN_LEASE_TTL_SECONDS", "600"))
    except ValueError:
        return 600


def lease_heartbeat_interval() -> float:
    """Seconds between lease renewals — a quarter of the TTL (min 5s).

    A quarter leaves room for three consecutive missed/slow renewals before a
    healthy job's lease could lapse.
    """
    return max(lease_ttl_seconds() / 4, 5.0)


class JobStateStore:
    """Durable job-state store for PFactory plan jobs (one row per job).

    Pass an explicit ``database_url`` / ``engine`` in tests; in production the
    URL is resolved from the ``DATABASE_URL`` env var. ``max_concurrent`` is
    the admission cap (``<= 0`` means unlimited).
    """

    def __init__(
        self,
        *,
        database_url: str | None = None,
        engine: AsyncEngine | None = None,
        max_concurrent: int | None = None,
    ) -> None:
        self._url = database_url or os.environ.get("DATABASE_URL", "").strip()
        # An explicit cap (store unit tests) is fixed; otherwise the cap is read
        # LIVE from PFACTORY_MAX_CONCURRENT_PLANS on every grant. The store is a
        # process-wide singleton, so a fixed-at-construction cap would ignore a
        # later env change (and break callers/tests that vary the cap).
        self._fixed_cap = max_concurrent

        # Dedicated background event loop in its own thread. All DB I/O runs on
        # this single loop, so the pooled async engine's connections are never
        # used cross-loop. Sync callers (from any thread) marshal coroutines
        # onto it via run_coroutine_threadsafe.
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(
            target=self._loop.run_forever,
            name="jobstore-loop",
            daemon=True,
        )
        self._loop_thread.start()

        if engine is not None:
            self._engine: AsyncEngine = engine
        else:
            if not self._url:
                raise RuntimeError("JobStateStore requires DATABASE_URL (or an explicit engine)")
            # Pooled engine created ON the background loop (asyncpg binds its
            # connections to the creating loop). pool_pre_ping guards against a
            # stale connection after an idle period.
            self._engine = self._run(self._make_engine_coro(self._url))
        self._sessionmaker = async_sessionmaker(self._engine, expire_on_commit=False)
        self._emit_leases_exist = False  # learned at the first reclaim that sees them

    @staticmethod
    async def _make_engine_coro(url: str) -> AsyncEngine:
        return create_async_engine(url, pool_pre_ping=True, **pool_kwargs(url, "JOBSTORE_DB", 2, 2))

    def _cap(self) -> int:
        """The admission cap: the explicit fixed cap, else the live env value."""
        return self._fixed_cap if self._fixed_cap is not None else _resolve_cap()

    def _run(self, coro: Any) -> Any:
        """Run a coroutine on the store's dedicated background loop and block.

        Safe to call from any thread (PFactory's worker threads, the event-loop
        thread, or tests): the coroutine always executes on ``self._loop``, so
        the pooled engine's connections stay on a single loop. We submit via
        :func:`asyncio.run_coroutine_threadsafe` and wait for the result.
        """
        fut: Future[Any] = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result()

    def is_ready(self) -> bool:
        """True when the backing DB is reachable AND the ``job_states`` table
        exists (migrations applied).

        Used so callers can fall back to the in-memory path when the durable
        store can't actually serve requests yet — e.g. a unit-test process that
        sets ``DATABASE_URL`` but never ran migrations, or a control-plane that
        booted before the Alembic Job finished. Never raises.
        """
        try:
            self._run(self._is_ready_coro())
            return True
        except Exception:  # noqa: BLE001 — any failure == not ready
            return False

    async def _is_ready_coro(self) -> None:
        async with self._sessionmaker() as session:
            await session.execute(select(func.count()).select_from(JobState))

    @property
    def supports_row_locking(self) -> bool:
        """True on Postgres (real ``FOR UPDATE``); False on SQLite.

        SQLite has no row-level ``FOR UPDATE`` — its writer is already
        serialised by a database-level lock, so the count-then-flip in
        :meth:`try_start` is still atomic within one transaction, but the
        multi-replica race the convention targets only exists on Postgres.
        Tests assert the cap holds on both; the FOR-UPDATE clause is emitted
        only where the dialect supports it.
        """
        return self._engine.dialect.name == "postgresql"

    # ── lifecycle writes ────────────────────────────────────────────────

    def upsert(
        self,
        job_id: str,
        *,
        service_status: str,
        correlation_key: str | int | None = None,
        phase: str | None = None,
        result: dict[str, Any] | None = None,
        usage: dict[str, Any] | None = None,
        error: str | None = None,
        admission: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a job's row, mapping native status -> lifecycle.

        Sets ``ended_at`` automatically when the new state is terminal, and
        records ``result``/``error`` (a terminal failure MUST carry a reason —
        when ``error`` is omitted for a failed/stuck state a generic reason is
        stored so the never-overclaim rule cannot be violated). ``artifacts``
        (RFC-0016 #190) are object-store ``artifacts[]`` references (URIs, never
        blobs) for the plan's emitted documents. Returns the row as a dict.
        """
        return self._run(
            self._upsert_async(
                job_id,
                service_status=service_status,
                correlation_key=correlation_key,
                phase=phase,
                result=result,
                usage=usage,
                error=error,
                admission=admission,
                artifacts=artifacts,
                tenant_id=tenant_id,
            )
        )

    async def _upsert_async(
        self,
        job_id: str,
        *,
        service_status: str,
        correlation_key: str | int | None,
        phase: str | None,
        result: dict[str, Any] | None,
        usage: dict[str, Any] | None,
        error: str | None,
        admission: dict[str, Any] | None,
        artifacts: list[dict[str, Any]] | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        lifecycle = lifecycle_state_for(service_status)
        terminal = lifecycle in TERMINAL_LIFECYCLE
        async with self._sessionmaker() as session, session.begin():
            row = await session.get(JobState, job_id)
            if row is None:
                row = JobState(
                    job_id=job_id,
                    schema_version=JOB_STATE_SCHEMA_VERSION,
                    service="pfactory",
                    kind="plan",
                    attempt=1,
                )
                session.add(row)
            row.service_status = service_status
            row.lifecycle_state = lifecycle
            if correlation_key is not None:
                row.correlation_key = str(correlation_key)
            if tenant_id is not None:
                row.tenant_id = tenant_id  # #308: tenant-scope the row
            if phase is not None:
                row.phase = phase
            if result is not None:
                row.result = result
            if usage is not None:
                row.usage = usage
            if artifacts is not None:
                row.artifacts = artifacts
            if admission is not None:
                row.admission = {**(row.admission or {}), **admission}
            if terminal:
                row.ended_at = _now()
                if lifecycle == "failed":
                    # never-overclaim: a terminal failure MUST carry a reason.
                    row.error = error or "plan failed (no detail provided)"
                elif error is not None:
                    row.error = error
            elif error is not None:
                row.error = error
            await session.flush()
            # Refresh so server-side defaults (created_at/updated_at) are
            # loaded before we serialise — otherwise _to_dict triggers a
            # lazy refresh outside the async greenlet context.
            await session.refresh(row)
            return _to_dict(row)

    def mirror_unless_running(  # noqa: PLR0913 - the columns upsert takes
        self,
        job_id: str,
        *,
        service_status: str,
        correlation_key: str | int | None = None,
        usage: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        tenant_id: str | None = None,
        only_over: str | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        holder: str | None = None,
        emit_owner: str | None = None,
    ) -> bool:
        """Write (or create) a job's row unless someone else's grant holds it (#1209, #1223).

        False, with nothing written, when ``holder`` is given and is not the row's
        ``admission.started_at``, or when no holder is given and the row is
        ``running``. An expired lease is reclaimed first, so a
        dead owner holds nothing. The check and the write are one UPDATE, so a
        grant cannot land between them. A status that maps to ``running`` is only
        ever written over the holder's own running row: only :meth:`try_start`
        creates one, so there is no ownerless, leaseless ``running`` row.
        ``only_over`` writes only while the row still has that service status,
        and never creates one: for undoing the caller's own earlier write.
        """
        values: dict[str, Any] = {
            "service_status": service_status,
            "lifecycle_state": lifecycle_state_for(service_status),
        }
        lifecycle = values["lifecycle_state"]
        if lifecycle in TERMINAL_LIFECYCLE:
            values["ended_at"] = _now()
            if lifecycle == "failed":  # never-overclaim, as upsert does
                error = error or "plan failed (no detail provided)"
        optional = {
            "result": result,
            "error": error,
            "correlation_key": None if correlation_key is None else str(correlation_key),
            "usage": usage,
            "artifacts": artifacts,
            "tenant_id": tenant_id,
        }
        values |= {k: v for k, v in optional.items() if v is not None}
        if holder and lifecycle != "failed":
            values.setdefault("error", None)  # a reclaim's text is stale (#1238)
        return bool(
            self._run(
                self._mirror_unless_running_async(job_id, values, only_over, holder, emit_owner)
            )
        )

    async def _mirror_unless_running_async(
        self,
        job_id: str,
        values: dict[str, Any],
        only_over: str | None,
        holder: str | None,
        emit_owner: str | None,
    ) -> bool:
        free = JobState.lifecycle_state != "running"
        owned = and_(
            JobState.lifecycle_state == "running",
            JobState.admission["started_at"].as_string() == holder,
        )
        if values["lifecycle_state"] == "running":
            if not holder:
                return False
            where = [JobState.job_id == job_id, owned]
        else:
            # A stamped write needs its own stamp even over a finished row: a
            # superseded run must not overwrite its replacement's result.
            mine = JobState.admission["started_at"].as_string() == holder
            where = [JobState.job_id == job_id, mine if holder else free]
        if only_over is not None:
            where.append(JobState.service_status == only_over)
        for _ in range(3):
            try:
                async with self._sessionmaker() as session, session.begin():
                    await self._reclaim_on(session, emit_owner)
                    res = await session.execute(
                        update(JobState)
                        .where(*where)
                        .values(**values)
                        .execution_options(synchronize_session=False)
                    )
                    if _rowcount(res):
                        return True
                    if only_over is not None or values["lifecycle_state"] == "running":
                        return False
                    row = await session.get(JobState, job_id)
                    if row is not None:
                        if holder or row.lifecycle_state == "running":
                            return False
                        continue  # inserted after the UPDATE looked: run it again
                    session.add(
                        JobState(
                            job_id=job_id,
                            schema_version=JOB_STATE_SCHEMA_VERSION,
                            service="pfactory",
                            kind="plan",
                            attempt=1,
                            **values,
                        )
                    )
                return True
            except IntegrityError:  # another writer inserted it first
                continue
        raise RuntimeError(f"job_states row {job_id!r} kept changing; not written")

    def get(self, job_id: str) -> dict[str, Any] | None:
        """Return a job's row as a dict, or ``None`` if absent."""
        return self._run(self._get_async(job_id))

    async def _get_async(self, job_id: str) -> dict[str, Any] | None:
        async with self._sessionmaker() as session:
            row = await session.get(JobState, job_id)
            return _to_dict(row) if row is not None else None

    def delete(self, job_id: str) -> bool:
        """Remove a job row; True when one existed (#1115 admission tickets)."""
        return bool(self._run(self._delete_async(job_id)))

    async def _delete_async(self, job_id: str) -> bool:
        async with self._sessionmaker() as session, session.begin():
            result = await session.execute(sa_delete(JobState).where(JobState.job_id == job_id))
            return _rowcount(result) > 0

    def in_flight_count(self) -> int:
        """Live count of jobs in (queued, running) — the admission basis."""
        return self._run(self._in_flight_count_async())

    async def _in_flight_count_async(self) -> int:
        async with self._sessionmaker() as session:
            stmt = select(func.count()).where(JobState.lifecycle_state.in_(IN_FLIGHT_LIFECYCLE))
            return int((await session.execute(stmt)).scalar_one())

    def running_count(self) -> int:
        """Rows in ``running``, including action holds, which the cap does not count."""
        return self._run(self._running_count_async())

    async def _running_count_async(self) -> int:
        async with self._sessionmaker() as session:
            stmt = select(func.count()).where(JobState.lifecycle_state == "running")
            return int((await session.execute(stmt)).scalar_one())

    # ── lease: heartbeat + reclaim (#300) ───────────────────────────────

    def _lease_deadline(self, ttl_seconds: int | None = None) -> datetime:
        ttl = lease_ttl_seconds() if ttl_seconds is None else ttl_seconds
        return _now() + timedelta(seconds=ttl)

    def release_grant(self, job_id: str, started_at: str | None, *, error: str) -> bool:
        """Fail ``job_id`` only while the grant stamped ``started_at`` still owns it (#1209).

        For a caller cancelled before it saw its grant. False when the row is no
        longer ``running``, when a later grant has replaced
        ``admission.started_at`` (that row is someone else's run), or when
        ``started_at`` is empty.
        """
        return bool(self._run(self._release_grant_async(job_id, started_at, error)))

    async def _release_grant_async(self, job_id: str, started_at: str | None, error: str) -> bool:
        if not started_at:  # no grant to match: never release on a missing stamp
            return False
        async with self._sessionmaker() as session, session.begin():
            res = await session.execute(
                update(JobState)
                .where(
                    JobState.job_id == job_id,
                    JobState.lifecycle_state == "running",
                    JobState.admission["started_at"].as_string() == started_at,
                )
                .values(
                    service_status="failed",
                    lifecycle_state="failed",
                    error=error,
                    ended_at=_now(),
                    lease_expires_at=None,
                )
                .execution_options(synchronize_session=False)
            )
            return _rowcount(res) > 0

    def take_over_run(self, job_id: str, started_at: str) -> str | None:
        """Turn the run granted at ``started_at`` into the caller's hold (CFactory #584).

        The hold's stamp, or None with nothing written when the row is not running
        under that stamp, or the stamp is a person's hold. The row is never free in
        between, and every write of the old grant is refused from here on.
        """
        taken: str | None = self._run(self._take_over_run_async(job_id, started_at))
        return taken

    async def _take_over_run_async(self, job_id: str, started_at: str) -> str | None:
        async with self._sessionmaker() as session, session.begin():
            await self._acquire_admission_lock(session)
            row = await session.get(JobState, job_id)
            if row is None:
                return None
            stamp = _now().isoformat()
            hold = JobState.admission["hold"].as_string()
            res = await session.execute(
                update(JobState)
                .where(
                    JobState.job_id == job_id,
                    JobState.lifecycle_state == "running",
                    JobState.admission["started_at"].as_string() == started_at,
                    or_(hold.is_(None), hold != started_at),
                )
                .values(
                    admission={**(row.admission or {}), "started_at": stamp, "hold": stamp},
                    lease_expires_at=self._lease_deadline(),
                )
                .execution_options(synchronize_session=False)
            )
            return stamp if _rowcount(res) else None

    def heartbeat(
        self, job_id: str, *, ttl_seconds: int | None = None, holder: str | None = None
    ) -> bool:
        """Renew ``job_id``'s lease; True when a ``running`` row was renewed.

        Called periodically by the owner while ``process()`` runs (see
        ``plan.service.PlanService._durable_admit``). False means the row is no
        longer ``running`` (already terminal, or reclaimed) — the caller has
        nothing to renew. ``ttl_seconds`` overrides the configured TTL (a
        negative value backdates the lease, which is how tests simulate an
        owner that died). ``holder`` renews only that grant, so a superseded run
        cannot keep a newer one alive (#1223).
        """
        return self._run(self._heartbeat_async(job_id, ttl_seconds, holder))

    async def _heartbeat_async(
        self, job_id: str, ttl_seconds: int | None, holder: str | None
    ) -> bool:
        where = [JobState.job_id == job_id, JobState.lifecycle_state == "running"]
        if holder:
            where.append(JobState.admission["started_at"].as_string() == holder)
        async with self._sessionmaker() as session, session.begin():
            res = await session.execute(
                update(JobState)
                .where(*where)
                .values(lease_expires_at=self._lease_deadline(ttl_seconds))
                .execution_options(synchronize_session=False)
            )
            return _rowcount(res) > 0

    def reclaim_expired(self, *, emit_owner: str | None = None) -> int:
        """Reclaim every ``running`` row whose lease has expired; return the count.

        This is the crash-safety path: a SIGKILL/OOM/eviction runs no cleanup
        code, so nothing stamps a terminal status and the row would hold its
        admission slot forever. Reclaimed rows go terminal ``failed`` (not back
        to ``queued``: nothing in PFactory re-drives a queued row, so requeueing
        would claim the plan is still coming when it is not — the honest state
        is failed-with-a-reason, and re-ingest is the resume path).

        Race-free across replicas by construction: ONE atomic conditional
        ``UPDATE ... WHERE lifecycle_state='running' AND lease_expires_at < now``
        — no read-then-write. Two replicas reclaiming the same row serialise on
        the row lock, and the loser's predicate no longer matches (the state is
        already ``failed``), so it reclaims 0 rows. Idempotent by the same rule.

        A row whose plan session has a live emit lease is left alone, unless that
        lease is the caller's ``emit_owner`` (#1234).
        """
        return self._run(self._reclaim_expired_async(emit_owner))

    async def _reclaim_expired_async(self, emit_owner: str | None) -> int:
        async with self._sessionmaker() as session, session.begin():
            return await self._reclaim_on(session, emit_owner)

    async def _no_live_emit(self, session: AsyncSession, emit_owner: str | None) -> list[Any]:
        """The reclaim condition that spares a live emit's row (#1234).

        Empty where ``plan_sessions`` has no lease columns: reclaim as before.
        "Live" is ``>= now``, the boundary ``renew_emit_lease`` accepts. With no
        ``emit_owner`` every live lease counts: an unknown holder is never own.
        """
        if not self._emit_leases_exist:

            def _look(conn: Any) -> bool:
                found = inspect(conn)
                table = PlanSessionRow.__tablename__
                return found.has_table(table) and any(
                    c["name"] == "emit_lease_until" for c in found.get_columns(table)
                )

            conn = await session.connection()
            self._emit_leases_exist = await conn.run_sync(_look)
            if not self._emit_leases_exist:
                return []
        now = func.now() if self._engine.dialect.name == "postgresql" else func.datetime("now")
        live = [
            PlanSessionRow.session_id == JobState.job_id,
            PlanSessionRow.emit_lease_until >= now,
        ]
        if emit_owner:
            live.append(
                or_(
                    PlanSessionRow.emit_lease_owner.is_(None),
                    PlanSessionRow.emit_lease_owner != emit_owner,
                )
            )
        return [~exists().where(*live)]

    async def _reclaim_on(self, session: AsyncSession, emit_owner: str | None = None) -> int:
        """The reclaim UPDATE on an existing session/transaction.

        Shared by the public :meth:`reclaim_expired` and :meth:`try_start` (which
        reclaims inline, inside its own admission transaction).
        """
        now = _now()
        res = await session.execute(
            update(JobState)
            .where(
                JobState.lifecycle_state == "running",
                JobState.lease_expires_at.is_not(None),
                JobState.lease_expires_at < now,
                *await self._no_live_emit(session, emit_owner),
            )
            .values(
                lifecycle_state="failed",
                service_status="failed",
                error=_RECLAIM_ERROR,
                ended_at=now,
                lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        n = _rowcount(res)
        if n:
            logger.warning(
                "reclaimed %d job_states row(s) whose lease expired: the owning "
                "replica died mid-plan; their admission slots are now free (#300)",
                n,
            )
        return n + await self._reclaim_leaseless_terminal_on(session)

    async def _reclaim_leaseless_terminal_on(self, session: AsyncSession) -> int:
        """Reclaim ``running`` rows that hold a slot with NO lease at all.

        The reclaim above only touches rows WITH an expired lease, because an
        expired lease is what proves the owner died. A row with
        ``lease_expires_at IS NULL`` is therefore permanently unreclaimable --
        and only ``try_start`` stamps a lease, so any path that records
        ``running`` without going through it leaks an admission slot forever.
        That is not hypothetical: 43 slots leaked over six days when
        ``discarded`` was missing from the status map, the running-fallback
        turned a terminal status into ``running``, and nothing could ever
        release the rows (#360, and the note in lifecycle.py).

        A MISSING LEASE IS NOT EVIDENCE OF DEATH, exactly as a missing
        heartbeat is not: a row can legitimately sit leaseless for the instant
        between insert and ``try_start``. So a missing lease alone must never
        reclaim anything. This requires a SECOND, independent signal -- the
        service's own status being terminal -- and reclaims only on both.

        Fail-closed on everything else. ``TERMINAL_NATIVE_STATUSES`` contains
        only statuses the map KNOWS are terminal; an unknown or NULL
        service_status is absent from it and is left alone, so a status we
        cannot classify is never reclaimed on the strength of the missing lease.
        Being unreclaimable is a leaked slot; reclaiming a live row kills a
        running plan. The first is recoverable and the second is not, so the
        tie goes to leaving it be.

        Race-free and idempotent by the same argument as the reclaim above: one
        atomic conditional UPDATE, and the loser's predicate no longer matches.
        """
        now = _now()
        # Map each terminal status to ITS canonical state, rather than writing
        # `failed` across the board: `emitted` is terminal AND successful, and
        # recording a plan that emitted as failed would be a false report of
        # failure -- the row is being released, not condemned.
        terminal = sorted(TERMINAL_NATIVE_STATUSES)
        res = await session.execute(
            update(JobState)
            .where(
                JobState.lifecycle_state == "running",
                JobState.lease_expires_at.is_(None),
                JobState.service_status.in_(terminal),
            )
            .values(
                lifecycle_state=case(
                    *[
                        (JobState.service_status == native, lifecycle_state_for(native))
                        for native in terminal
                    ],
                    else_="failed",
                ),
                ended_at=now,
                lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        n = _rowcount(res)
        if n:
            logger.warning(
                "reclaimed %d job_states row(s) held at 'running' with NO lease "
                "whose service status was already terminal: they could never "
                "have been reclaimed by the lease path, and were holding "
                "admission slots permanently (#360)",
                n,
            )
        return n

    def end_orphaned_queued(self, older_than: datetime, live_ids: set[str]) -> int:
        """End ``queued`` rows created before ``older_than`` that have no session (#901).

        The stale-ingest sweep (#808) walks ``plan_sessions``, so a row whose
        session was lost stays ``queued`` forever and KEDA counts it. Rows whose
        ``job_id`` is in ``live_ids`` (the sessions the sweep just listed) are
        left alone. Candidates are selected first, so the UPDATE never carries
        every session id; it repeats the predicate, so a row that moved on in
        between is not touched. Returns the number of rows ended.
        """
        return int(self._run(self._end_orphaned_queued_async(older_than, live_ids)))

    async def _end_orphaned_queued_async(self, older_than: datetime, live_ids: set[str]) -> int:
        predicate = (
            JobState.service == "pfactory",
            JobState.lifecycle_state == "queued",
            JobState.ended_at.is_(None),
            JobState.created_at < older_than,
        )
        async with self._sessionmaker() as session, session.begin():
            candidates = (
                await session.execute(select(JobState.job_id).where(*predicate))
            ).scalars()
            orphans = [job_id for job_id in candidates if job_id not in live_ids]
            if not orphans:
                return 0
            result = await session.execute(
                update(JobState)
                .where(JobState.job_id.in_(orphans), *predicate)
                .values(
                    service_status="discarded",
                    lifecycle_state=lifecycle_state_for("discarded"),
                    ended_at=_now(),
                    error="orphaned session: queued past the stale-ingest TTL "
                    "with no plan_sessions row (#901)",
                )
                .execution_options(synchronize_session=False)
            )
            return _rowcount(result)

    # ── admission: grant a concurrency slot under a row lock ─────────────

    def try_start(
        self, job_id: str, *, capped: bool = True, emit_owner: str | None = None
    ) -> dict[str, Any]:
        """Atomically grant a concurrency slot for ``job_id`` -> ``running``.

        In ONE transaction, serialised against every other replica granting a
        slot: take the admission critical-section lock (a transaction-scoped
        ``pg_advisory_xact_lock`` on Postgres — see :meth:`_acquire_admission_lock`),
        reclaim any ``running`` row whose lease expired (its owner died without
        stamping a terminal status — see :meth:`reclaim_expired`, #300),
        count how many jobs are already ``running``, and only if that is below
        the cap flip this job's row to ``running`` + stamp
        ``admission.started_at``. The advisory lock (not per-row ``FOR UPDATE``
        on the whole in-flight set) is what makes this both **deadlock-free**
        and **cap-correct** under real concurrency: every grant takes the SAME
        single lock in the SAME order, so two replicas racing for the last slot
        serialise cleanly instead of each grabbing a different row and waiting
        on the other (the classic FOR-UPDATE-over-a-set deadlock).

        Raises :class:`SlotDenied` when the cap is full (the caller queues/
        retries) and is idempotent for a row already ``running`` (returns it
        without consuming a second slot). An unlimited cap (``<= 0``) skips the
        count and starts immediately. The returned ``granted`` flag is true only
        when this call acquired the slot. ``capped=False`` skips the cap count:
        for holding a row while a person's action is applied (#1223). Such a hold
        is not counted against the cap while it lasts either (#1237).
        """
        return self._run(self._try_start_async(job_id, capped, emit_owner))

    async def _acquire_admission_lock(self, session: AsyncSession) -> None:
        """Serialise the admission critical section across replicas.

        Postgres: a transaction-scoped advisory lock on a fixed key — released
        automatically at COMMIT/ROLLBACK, and every grant uses the same key, so
        there is a single, totally-ordered gate (no row-ordering deadlock).
        SQLite: a single-process writer is already serialised by the database
        lock, so no extra lock is needed here.
        """
        if self._engine.dialect.name == "postgresql":
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:k)").bindparams(
                    bindparam("k", _ADMISSION_LOCK_KEY)
                )
            )

    async def _try_start_async(
        self, job_id: str, capped: bool, emit_owner: str | None
    ) -> dict[str, Any]:
        async with self._sessionmaker() as session, session.begin():
            # Enter the admission critical section (deadlock-free gate).
            await self._acquire_admission_lock(session)

            # Reclaim dead owners' rows BEFORE counting, inside this same
            # transaction, so the count below sees the freed slots (#300).
            # ponytail: admission IS the reclaim trigger — no sweeper task,
            # no startup hook. The leak is only ever observable here (the
            # cap), and _durable_admit retries try_start while it waits for
            # a slot, so a wedged queue self-heals as the leases lapse. Add
            # a periodic sweeper only if a stale `running` row ever needs to
            # be cleared for something other than admission (e.g. a portal
            # view), which nothing needs today.
            await self._reclaim_on(session, emit_owner)

            # Lock just THIS job's row so two grants of the same job_id
            # serialise (idempotency) — a single row, so no ordering issue.
            me = await session.get(JobState, job_id, with_for_update=self.supports_row_locking)
            if me is None:
                raise SlotDenied(f"job '{job_id}' has no queued row to start")

            # Idempotent: already running -> return without a second slot.
            if me.lifecycle_state == "running":
                return {**_to_dict(me), "granted": False}

            # Count running jobs under the advisory lock — a plain COUNT is
            # accurate here because no other grant can run concurrently.
            cap = self._cap()
            if capped and cap > 0:
                # A person's hold on a row is not a running plan (#1237): its
                # ``hold`` stamp is its ``started_at``. A later grant drops the
                # key; an old replica's keeps it but stamps a new ``started_at``.
                # A missing value counts: one too many beats one too few.
                hold = JobState.admission["hold"].as_string()
                started = JobState.admission["started_at"].as_string()
                count_stmt = select(func.count()).where(
                    JobState.lifecycle_state == "running",
                    or_(hold.is_(None), started.is_(None), hold != started),
                )
                running = int((await session.execute(count_stmt)).scalar_one())
                if running >= cap:
                    raise SlotDenied(f"admission cap {cap} reached ({running} running)")

            me.lifecycle_state = "running"
            me.service_status = "processing"
            # Start the lease (#300). The owner renews it while process()
            # runs; if the owner dies, the lease lapses and the row (and its
            # slot) is reclaimed by the next grant.
            me.lease_expires_at = self._lease_deadline()
            stamp = _now().isoformat()
            me.admission = {
                **{k: v for k, v in (me.admission or {}).items() if k != "hold"},
                "started_at": stamp,
                **({} if capped else {"hold": stamp}),
            }
            await session.flush()
            # Refresh so the onupdate-bumped updated_at is loaded before
            # serialising (avoids a lazy refresh outside the greenlet).
            await session.refresh(me)
            return {**_to_dict(me), "granted": True}

    def close(self) -> None:
        """Dispose the engine and stop the background loop (tests / shutdown)."""
        try:
            self._run(self._engine.dispose())
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop_thread.join(timeout=5)


def _resolve_cap() -> int:
    """Admission cap from ``PFACTORY_MAX_CONCURRENT_PLANS`` (default 4)."""
    try:
        return int(os.environ.get("PFACTORY_MAX_CONCURRENT_PLANS", "4"))
    except ValueError:
        return 4


def _to_dict(row: JobState) -> dict[str, Any]:
    """Serialise a :class:`JobState` row to a plain dict (schema-shaped)."""
    return {
        "schema_version": row.schema_version,
        "job_id": row.job_id,
        "correlation_key": row.correlation_key,
        "tenant_id": row.tenant_id,
        "service": row.service,
        "kind": row.kind,
        "lifecycle_state": row.lifecycle_state,
        "service_status": row.service_status,
        "phase": row.phase,
        "attempt": row.attempt,
        "admission": row.admission,
        "worker_ref": row.worker_ref,
        "artifacts": row.artifacts,
        "result": row.result,
        "usage": row.usage,
        "error": row.error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "ended_at": row.ended_at.isoformat() if row.ended_at else None,
    }
