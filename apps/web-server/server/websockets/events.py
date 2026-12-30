"""
Global Events WebSocket with per-client routing.

Supports both broadcast (legacy) and targeted delivery based on
user identity.  When a JWT-authenticated user connects, events
can be routed only to members of the relevant organization.
Legacy (bearer-token) connections receive all events (backward
compatible).
"""

import asyncio
import contextlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from factory_common.logsafe import sanitize_log
from server.auth import (
    WebSocketAuthError,
    _ws_acw_principal,
    _ws_extract_token,
    authenticate_websocket,
)
from server.config import get_settings
from server.routes.project_authz import guarded_by, project_guard
from server.services.project_paths import load_projects

from . import relay

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Client tracking
# ---------------------------------------------------------------------------


@dataclass
class ConnectedClient:
    """A connected WebSocket client with optional identity."""

    websocket: WebSocket
    user_id: str | None = None
    org_ids: set[str] = field(default_factory=set)
    key_org_id: str | None = None
    local_service: bool = False


# Active WebSocket connections — keyed by WebSocket object for fast lookup
_clients: dict[WebSocket, ConnectedClient] = {}

# Legacy set kept for backward compatibility with code that still
# references ``active_connections`` directly.
active_connections: set[WebSocket] = set()
SERVICE_ONLY_ORG = ""
_ORG_CACHE_SECONDS = 30.0
_KEY_RECHECK_SECONDS = 300.0
_org_cache: dict[str, tuple[float, str | None]] = {}

# How long a single client's send may take before it's treated as gone
# (#804 finding 5). Without this, one wedged client (a browser that stopped
# reading) blocks `ws.send_text` indefinitely, which — since the three
# `_deliver_local_*` loops below send to every client from a single task —
# stalls delivery to every OTHER client too; with the relay now waiting on
# this loop before it can even queue a notification for other pods, one
# wedged local client turns into a pod-wide outage. 5 seconds: long enough
# that a slow-but-alive connection (a mobile client with real latency or a
# stalled-but-recovering TCP window) survives, short enough that a genuinely
# dead one can't hold up delivery for more than a few seconds at a time.
_SEND_TIMEOUT = 5.0

# How long `events_websocket`'s own loop waits for a client message before
# sending a keepalive ping. A named constant (not a bare `30` inline) so
# tests can bound it down instead of actually waiting 30s.
_RECEIVE_POLL_INTERVAL = 30.0


def _register_client(ws: WebSocket, user_info: dict | None) -> ConnectedClient:
    """Register a new client connection."""
    client = ConnectedClient(
        websocket=ws,
        user_id=user_info["id"] if user_info else None,
        key_org_id=(user_info or {}).get("org_id"),
        org_ids={user_info["org_id"]}
        if user_info
        and user_info.get("api_key_id")
        and user_info.get("org_id")
        and not user_info.get("id")
        else set(),
        local_service=bool(
            (user_info or {}).get("is_service")
            or (get_settings().DISABLE_AUTH and (user_info or {}).get("id") == "default")
        ),
    )
    _clients[ws] = client
    active_connections.add(ws)
    return client


def _unregister_client(ws: WebSocket) -> None:
    """Remove a client connection."""
    _clients.pop(ws, None)
    active_connections.discard(ws)
    _slow_client_state.pop(ws, None)


async def _evict_client(ws: WebSocket) -> None:
    """Unregister a client AND close its socket (#804 finding 3 FINAL call).

    Reserved for a GENUINE send failure, not a timeout (see `_send_or_skip`).
    `_unregister_client` alone leaves the actual connection open: the
    browser still looks connected, and `events_websocket`'s own 30s
    keepalive loop keeps writing to it, but the client is no longer in
    `_clients`/`active_connections` so it will never again receive anything
    through `_deliver_local_*` — a silent blackhole. Closing here causes
    `events_websocket`'s `receive_text()` (running in ITS OWN task) to raise
    `WebSocketDisconnect`, which it already handles via its existing
    `except WebSocketDisconnect: pass` + `finally: _unregister_client(...)`
    (a harmless, idempotent second unregister) — so the browser's own
    reconnect logic kicks in instead of talking to a phantom socket forever.
    """
    with contextlib.suppress(Exception):
        # Bounded (#804 round 6 finding B): this usually runs on a socket
        # that JUST raised from `send_text`, but a half-open peer can hang
        # `close()` too, and it runs SEQUENTIALLY, after `gather`, for every
        # evicted client in the batch — one hung `close()` would otherwise
        # stall eviction of every other client behind it in that list.
        # `asyncio.wait_for`'s own `TimeoutError` is an `Exception` subclass,
        # already caught by this `suppress`.
        await asyncio.wait_for(ws.close(), timeout=_SEND_TIMEOUT)
    _unregister_client(ws)


@dataclass
class _SlowClientState:
    """Per-client timeout tracking (#804 finding 3/4).

    KEYED BY WEBSOCKET, not a single module-level flag: under `gather`, a
    healthy client's SUCCESS and a wedged client's TIMEOUT land in the same
    broadcast call, and a shared flag conflates them — a reproduction
    confirmed 1 wedged + 1 healthy client, 3 broadcasts, logged 3 "send timed
    out" warnings instead of the claimed 1, because the healthy client's
    success reset the shared flag before the wedged one's own warning check
    ran. Per-client state makes "deduped" and "reset" both mean what they say
    for THAT client specifically.
    """

    consecutive_timeouts: int = 0
    warned: bool = False
    # Wall-clock time (loop-relative, from `loop.time()`) of the last
    # timeout that actually incremented `consecutive_timeouts` — see finding
    # 4's use of it below. `None` until the first counted timeout.
    last_counted_at: float | None = None


# OWNERSHIP RULE (#804 round 8): `_slow_client_state` is shared mutable
# state read and written by an unbounded number of concurrent tasks (one
# `_send_or_skip` call per client per broadcast, all in flight together via
# `gather`). Every prior round patched a symptom of not having this rule
# written down anywhere. The rule: STATE IS ONLY EVER TOUCHED BY A TASK THAT
# STILL FINDS `ws` IN `_clients`. A task that no longer finds its `ws`
# registered does not create, read, or mutate an entry for it — it just
# returns. Enforced at the one call site that can otherwise race
# `_unregister_client`'s `pop` below: `_send_or_skip`'s `TimeoutError`
# branch. Cleaned up in `_unregister_client` — a client that's gone doesn't
# leak an entry here forever.
_slow_client_state: dict[WebSocket, _SlowClientState] = {}

# How many DISTINCT STALL WINDOWS (#804 round 8 finding 4 — not individual
# timed-out sends, see `_send_or_skip`) before a "slow" client is
# reclassified as dead and evicted. `_send_or_skip`'s skip-not-evict policy
# assumes a TRANSIENT stall that self-heals on the next event; a client that
# never drains instead sits registered forever, receiving nothing, while
# taxing every subsequent broadcast with a full `_SEND_TIMEOUT` of `gather`
# latency. 3, matching `relay.py`'s `_DRAIN_MAX_ATTEMPTS` reasoning: 3
# separate stalls with zero successful sends in between (~15s of unbroken
# silence from a client that's supposedly still connected) is a dead client
# by any reasonable reading, not a bad TCP window during one burst.
_MAX_CONSECUTIVE_TIMEOUTS = 3


async def _send_or_skip(ws: WebSocket, message: str, disconnected: list[WebSocket]) -> None:
    """Send one message to one client; append to ``disconnected`` only on a
    genuine failure OR a client stuck timing out for `_MAX_CONSECUTIVE_TIMEOUTS`
    distinct stall windows in a row.

    #804 finding 3: a `TimeoutError` (a slow-but-alive client — a full TCP
    window on a mobile link during a `task-logs:stream` burst, not a dead
    peer) is deliberately NOT treated as an immediate disconnect. Evicting on
    the FIRST timeout converts "slow" into "disconnected", and under the
    exact burst load that caused the timeout in the first place, that
    produces flapping: burst -> close -> reconnect -> burst -> close.
    Skipping loses one message and self-heals on the next event for a
    TRANSIENT stall. Finding 4: that reasoning stops holding for a client
    that never drains at all — see `_MAX_CONSECUTIVE_TIMEOUTS`. Any genuine
    send exception (not a timeout) still goes through `_evict_client`
    immediately, unchanged.

    #804 round 8 finding 4: several emitters broadcasting concurrently to the
    SAME wedged client produce several parallel timeouts for ONE stall — a
    naive per-timeout counter reaches `_MAX_CONSECUTIVE_TIMEOUTS` from a
    SINGLE stall event, which is exactly the eviction-on-one-stall behaviour
    round 5 deliberately chose not to do. Only count a timeout toward the
    threshold if at least `_SEND_TIMEOUT` has elapsed since the last one
    counted, so three increments require ~15s of genuinely UNBROKEN failure
    — what the constant's own docstring already promised — rather than three
    sends that all happened to be in flight during the same 5s window.
    """
    try:
        await asyncio.wait_for(ws.send_text(message), timeout=_SEND_TIMEOUT)
    except TimeoutError:
        if ws not in _clients:
            # Ownership rule (see `_slow_client_state`'s definition): this
            # client was unregistered by ANOTHER in-flight send (or a
            # delivery loop that started after it was already gone) while
            # THIS send was still pending. Touching state now would recreate
            # an entry keyed by a dead websocket that `_unregister_client`
            # already cleaned up (or will never be asked to clean up
            # again), leaking it forever, and would defeat the per-client
            # dedupe below by resetting `warned` to `False` for a client
            # nothing will ever evict-or-recover again. Scoped to this
            # branch only, not the whole function: a target drawn from
            # `active_connections` is still owed the SEND attempt itself
            # regardless of `_clients` membership — only STATE creation is
            # gated by the ownership rule, not delivery.
            return
        state = _slow_client_state.setdefault(ws, _SlowClientState())
        now = asyncio.get_event_loop().time()
        if state.last_counted_at is None or now - state.last_counted_at >= _SEND_TIMEOUT:
            state.consecutive_timeouts += 1
            state.last_counted_at = now
        if state.consecutive_timeouts >= _MAX_CONSECUTIVE_TIMEOUTS:
            # #804 round 9 finding 3: neither eviction branch used to log at
            # all, and by eviction time `warned` is already `True` (set on
            # the FIRST of the stalls that led here), so not even the skip
            # warning above fires again — a client got silently dropped with
            # nothing in the server log explaining why.
            logger.info(
                "[events] evicting client after %d consecutive stall windows (threshold %d)",
                state.consecutive_timeouts,
                _MAX_CONSECUTIVE_TIMEOUTS,
            )
            disconnected.append(ws)
            return
        if not state.warned:
            state.warned = True
            logger.warning("[events] client send timed out, skipping for this message")
        return
    except Exception as exc:  # noqa: BLE001 — one client's failure must not kill the batch (#804)
        logger.info("[events] evicting client after a genuine send failure: %s", exc)
        disconnected.append(ws)
        return
    _slow_client_state.pop(ws, None)


# ---------------------------------------------------------------------------
# Event routing
# ---------------------------------------------------------------------------


def _event_org(payload: dict[str, Any]) -> str | None:
    try:
        pid = payload.get("projectId")
        if not pid:
            task_id = payload.get("taskId")
            pid = task_id.split(":", 1)[0] if isinstance(task_id, str) and ":" in task_id else None
        if not isinstance(pid, str):
            return None
        cached = _org_cache.get(pid)
        now = time.monotonic()
        if cached and now - cached[0] < _ORG_CACHE_SECONDS:
            return cached[1]
        org = load_projects().get(pid, {}).get("org_id") or None
        _org_cache[pid] = (now, org)
        return org
    except Exception:  # noqa: BLE001 - unreadable registry must fail closed
        return None


def _payload_org(payload: dict[str, Any]) -> str | None:
    data = payload.get("data")
    return payload.get("org_id") or (data.get("org_id") if isinstance(data, dict) else None)


def _jwt_strict() -> bool:
    return bool(get_settings().RBAC_ENFORCE_TASK_ROUTES)


def _may_receive(client: ConnectedClient, org: str | None, shadow: bool = False) -> bool:  # noqa: ARG001
    """Authorize delivery for all broadcasts and direct organization events."""
    # Key rule first: an org-bound key with no owner must not pass as a service client.
    if client.local_service:
        return True
    if client.key_org_id is not None:
        # Also needs live membership: a failed lookup or a removed owner gets nothing.
        return org is not None and org == client.key_org_id and org in client.org_ids
    if client.user_id is None:
        return True
    strict_ok = org is not None and org in client.org_ids
    return strict_ok


async def _deliver_local_broadcast(event_type: str, payload: dict[str, Any]) -> None:
    """Deliver an old broadcast envelope using current client permissions.

    Sends CONCURRENTLY (#804 round 5 finding 3), not one client at a time:
    finding 4 already took Postgres off the stdout path
    (`_emit_progress` → `broadcast_event` → here), but a sequential loop
    still costs N x `_SEND_TIMEOUT` inline on that same path when N clients
    are all slow at once. Each client gets its own message and its own
    independent outcome, so there is no ordering requirement between them.
    """
    message = json.dumps({"type": event_type, "payload": payload})
    disconnected: list[WebSocket] = []

    await asyncio.gather(
        *(
            _send_or_skip(ws, message, disconnected)
            for ws, client in list(_clients.items())
            if _may_receive(client, None, shadow=True)
        ),
        return_exceptions=True,
    )

    # Evict CONCURRENTLY (#804 round 9 finding 2): bounding each
    # `_evict_client`'s own `close()` caps the per-client cost, but a
    # sequential loop still pays N x that bound for the batch — measured
    # at 5 half-open clients, ~5x`_SEND_TIMEOUT` of serial closes on top of
    # the ~1x`_SEND_TIMEOUT` the `gather` above already costs, which sits
    # inline on the `_emit_progress` -> stdout path AND stalls `_listen_on`'s
    # inbound receive loop behind it (it awaits `deliver(...)` inline) — the
    # exact pod-wide stall this module exists to prevent, relocated from
    # send to close.
    await asyncio.gather(*(_evict_client(ws) for ws in disconnected), return_exceptions=True)


async def broadcast_event(event_type: str, payload: dict):
    """Route an event by its project organization.

    Delivers locally first, then relays to other pods over Postgres (#804).
    """
    org = _event_org(payload) or SERVICE_ONLY_ORG
    await _deliver_local_to_org(org, event_type, payload, shadow=True)
    await relay.publish(
        "ws:org", {"org_id": org, "event_type": event_type, "payload": payload, "shadow": True}
    )


async def _deliver_local_to_user(user_id: str, event_type: str, payload: dict[str, Any]) -> None:
    """Send an event to a specific user's connections on THIS pod.

    Sends CONCURRENTLY — see `_deliver_local_broadcast` for why.
    """
    message = json.dumps({"type": event_type, "payload": payload})
    disconnected: list[WebSocket] = []
    targets = [
        ws
        for ws, client in list(_clients.items())
        if client.user_id == user_id
        and (client.key_org_id is None or _may_receive(client, _payload_org(payload)))
    ]

    await asyncio.gather(
        *(_send_or_skip(ws, message, disconnected) for ws in targets), return_exceptions=True
    )

    # Evict CONCURRENTLY — see `_deliver_local_broadcast` for why.
    await asyncio.gather(*(_evict_client(ws) for ws in disconnected), return_exceptions=True)


async def send_to_user(user_id: str, event_type: str, payload: dict):
    """Send an event to a specific user (all their connections).

    Delivers locally first, then relays to other pods (#804) — the user's
    other connections may be on a different pod.
    """
    await _deliver_local_to_user(user_id, event_type, payload)
    await relay.publish(
        "ws:user", {"user_id": user_id, "event_type": event_type, "payload": payload}
    )


async def _deliver_local_to_org(
    org_id: str, event_type: str, payload: dict[str, Any], shadow: bool = False
) -> None:
    """Send an event to members of an org connected to THIS pod.

    Service (non-JWT) connections receive every org's events so they
    aren't excluded. Sends CONCURRENTLY — see `_deliver_local_broadcast` for
    why.
    """
    message = json.dumps({"type": event_type, "payload": payload})
    disconnected: list[WebSocket] = []
    # Service clients retain their legacy all-org delivery.
    targets = [
        ws for ws, client in list(_clients.items()) if _may_receive(client, org_id or None, shadow)
    ]

    await asyncio.gather(
        *(_send_or_skip(ws, message, disconnected) for ws in targets), return_exceptions=True
    )

    # Evict CONCURRENTLY — see `_deliver_local_broadcast` for why.
    await asyncio.gather(*(_evict_client(ws) for ws in disconnected), return_exceptions=True)


async def emit_org_less(principal: object, event_type: str, payload: dict[str, Any]) -> None:
    """Send an org-less event to the human who started it, else to service clients."""
    if isinstance(principal, dict) and principal.get("id") and not principal.get("is_service"):
        await send_to_user(str(principal["id"]), event_type, payload)
    else:
        await send_to_org(SERVICE_ONLY_ORG, event_type, payload)


async def send_to_org(org_id: str, event_type: str, payload: dict):
    """Send an event only to members of a specific organization.

    Delivers locally first, then relays to other pods (#804) — org
    members may be connected to a different pod.
    """
    await _deliver_local_to_org(org_id, event_type, payload)
    await relay.publish("ws:org", {"org_id": org_id, "event_type": event_type, "payload": payload})


def update_client_orgs(user_id: str, org_ids: set[str]) -> None:
    """Update the org memberships for all connections of a given user.

    Call this after the user's org memberships change so routing
    reflects the new state.
    """
    for client in _clients.values():
        if client.user_id == user_id:
            client.org_ids = org_ids


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------


async def _load_org_ids(client: ConnectedClient, user_info: dict[str, Any] | None) -> bool:
    """Load the user's org memberships for routing; a failed lookup leaves none.

    Returns False only when the lookup raised (#312); success, an empty
    membership and the no-user case return True.
    """
    if client.local_service or not (user_info and user_info.get("id")):
        return True
    try:
        from sqlalchemy import select

        from ..database import OrgMember
        from ..database.engine import async_session_factory

        async with async_session_factory() as session:
            result = await session.execute(
                select(OrgMember.org_id).where(OrgMember.user_id == user_info["id"])
            )
            org_ids = {row[0] for row in result.all()}
            if user_info.get("org_id"):
                org_ids &= {user_info["org_id"]}
            client.org_ids = org_ids
    except Exception as exc:  # noqa: BLE001 - fail closed, then tell the caller
        client.org_ids = set()
        logger.warning("Could not load org memberships for WS client: %s", type(exc).__name__)
        return False
    return True


@project_guard
async def _org_lookup_ok(
    websocket: WebSocket, client: ConnectedClient, user_info: dict[str, Any] | None
) -> bool:
    """Load orgs; on failure close a key (machine) socket with 1011 so it reconnects.

    Human sockets stay open: the browser reconnect drops its handlers (#312).
    """
    if await _load_org_ids(client, user_info):
        return True
    if (user_info or {}).get("api_key_id"):
        await websocket.close(code=1011)
        return False
    return True


@router.websocket("/ws/events")
@guarded_by(_org_lookup_ok)
async def events_websocket(websocket: WebSocket):  # noqa: PLR0912 - already branchy; #312 adds two guards
    """WebSocket endpoint for global events."""
    await websocket.accept()

    # Authenticate — get user info if JWT, None for legacy token
    try:
        user_info = await authenticate_websocket(websocket)
    except WebSocketAuthError:
        return

    client = _register_client(websocket, user_info)
    # Only a key principal carries api_key_id; org-less keys are re-checked too.
    raw_token = _ws_extract_token(websocket) if (user_info or {}).get("api_key_id") else None
    key_token = raw_token if raw_token and raw_token.startswith("acw_") else None
    last_key_check = time.monotonic()

    try:
        if not await _org_lookup_ok(websocket, client, user_info):
            return
        # Keep connection alive and listen for pings
        while True:
            try:
                if client.user_id and time.monotonic() - last_key_check >= _KEY_RECHECK_SECONDS:
                    if key_token:
                        principal: dict[str, Any] | None = await _ws_acw_principal(key_token)
                        if principal is None or not principal.get("id"):
                            await websocket.close(code=4001)
                            break
                        user_info = principal
                        org_id = principal.get("org_id")
                        client.key_org_id = str(org_id) if org_id else None
                        client.user_id = str(principal["id"])
                    last_key_check = time.monotonic()
                    if not await _org_lookup_ok(websocket, client, user_info):
                        break
                data = await asyncio.wait_for(
                    websocket.receive_text(), timeout=_RECEIVE_POLL_INTERVAL
                )

                # Handle ping/pong. Bounded (#804 round 7 finding 1): this,
                # not the keepalive branch below, is the HOT path — the
                # frontend pings every 25s (apps/frontend-web/src/lib/
                # websocket.ts), so nearly every client takes THIS branch,
                # not the keepalive fallback. A bare `send_text` here blocks
                # this task forever on a client that stopped reading but
                # keeps pinging (a backgrounded tab, a full receive window
                # during a log burst) — exactly the case
                # `_send_or_skip`/`_evict_client`/`_MAX_CONSECUTIVE_TIMEOUTS`
                # exist for on the delivery path, which this path bypasses
                # entirely since it never goes through `_deliver_local_*`.
                if data == "ping":
                    try:
                        await asyncio.wait_for(websocket.send_text("pong"), timeout=_SEND_TIMEOUT)
                    except Exception:
                        break
                    # #804 round 9 finding 3: `consecutive_timeouts` used to
                    # reset ONLY on a successful `_deliver_local_*` send, and
                    # the pong reply — the definitive "this client is alive"
                    # signal, firing every 25s from the frontend — never
                    # touched `_slow_client_state` at all. That let two
                    # stalls during a burst, then an HOUR of idle pongs
                    # proving the client is alive, then one more transient
                    # stall, evict it — inverting the "~15s of UNBROKEN
                    # silence" the threshold's own docstring promises into
                    # "3 stalls ever, unbounded in time". A successful pong
                    # is direct proof this socket drains; reset here exactly
                    # like a successful delivery does.
                    _slow_client_state.pop(websocket, None)

            except TimeoutError:
                try:
                    # Bounded (#804 round 6 finding B): a bare `send_text`
                    # here blocks THIS task forever on a wedged socket, which
                    # never reaches `finally: _unregister_client` — so even
                    # with consecutive-timeout eviction on the DELIVERY path
                    # (`_send_or_skip`), this endpoint's own task stays
                    # parked until the OS eventually tears the connection
                    # down, keeping the client "registered but unreachable"
                    # far longer than the delivery path's own eviction would
                    # suggest.
                    await asyncio.wait_for(
                        websocket.send_text(json.dumps({"type": "ping"})), timeout=_SEND_TIMEOUT
                    )
                except Exception:
                    break

    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        _unregister_client(websocket)


# Helper functions for different event types
async def emit_task_progress(task_id: str, progress: dict):
    import logging

    logging.getLogger(__name__).info(
        "[WebSocket] Emitting task:progress - taskId: %s, percentage: %s%%",
        sanitize_log(task_id),
        sanitize_log(progress.get("percentage", "N/A")),
    )
    await broadcast_event("task:progress", {"taskId": task_id, **progress})


async def emit_task_error(task_id: str, error: str):
    import logging

    logging.getLogger(__name__).info(
        "[WebSocket] Emitting task:error - taskId: %s, error: %s...",
        sanitize_log(task_id),
        sanitize_log(error[:100]),
    )
    await broadcast_event("task:error", {"taskId": task_id, "error": error})


async def emit_task_status(task_id: str, status: str, review_reason: str | None = None):
    import logging

    payload = {"taskId": task_id, "status": status}
    if review_reason:
        payload["reviewReason"] = review_reason
        logging.getLogger(__name__).info(
            "[WebSocket] Emitting task:status - taskId: %s, status: %s, reviewReason: %s",
            sanitize_log(task_id),
            sanitize_log(status),
            sanitize_log(review_reason),
        )
    else:
        logging.getLogger(__name__).info(
            "[WebSocket] Emitting task:status - taskId: %s, status: %s",
            sanitize_log(task_id),
            sanitize_log(status),
        )
    await broadcast_event("task:status", payload)


async def emit_task_log(task_id: str, log: str):
    import logging

    # Only log the first 50 chars to avoid flooding logs with full log content
    log_preview = log[:50].replace("\n", "\\n") if len(log) > 50 else log.replace("\n", "\\n")
    logging.getLogger(__name__).debug(
        "[WebSocket] Emitting task:log - taskId: %s, log: %s...",
        sanitize_log(task_id),
        sanitize_log(log_preview),
    )
    await broadcast_event("task:log", {"taskId": task_id, "log": log})


async def emit_task_update(task_id: str, task_data: dict):
    """Emit task data update for frontend to refresh task card."""
    import logging

    exec_progress = task_data.get("executionProgress", {})
    phase = exec_progress.get("phase", "N/A") if exec_progress else "N/A"
    progress = exec_progress.get("phaseProgress", "N/A") if exec_progress else "N/A"
    logging.getLogger(__name__).info(
        "[WebSocket] Emitting task:update - taskId: %s, phase: %s, progress: %s%%",
        sanitize_log(task_id),
        sanitize_log(phase),
        sanitize_log(progress),
    )
    await broadcast_event("task:update", {"taskId": task_id, **task_data})


async def emit_changelog_progress(project_id: str, progress: dict):
    await broadcast_event("changelog:progress", {"projectId": project_id, **progress})


async def emit_insights_chunk(project_id: str, chunk: str):
    await broadcast_event("insights:chunk", {"projectId": project_id, "chunk": chunk})


async def emit_insights_status(project_id: str, status: str):
    await broadcast_event("insights:status", {"projectId": project_id, "status": status})


async def emit_profile_switch(task_id: str, switch_data: dict):
    """Emit profile switch event for reactive failover."""
    import logging

    from_profile = switch_data.get("fromProfile", "N/A")
    to_profile = switch_data.get("toProfile", "N/A")
    logging.getLogger(__name__).info(
        "[WebSocket] Emitting task:profile-switch - taskId: %s, from: %s, to: %s",
        sanitize_log(task_id),
        sanitize_log(from_profile),
        sanitize_log(to_profile),
    )
    await broadcast_event("task:profile-switch", {"taskId": task_id, **switch_data})


async def emit_task_logs_stream(spec_id: str, chunk: dict, project_id: str | None = None):
    """Emit a task log chunk for real-time streaming to open task detail modals.

    This event streams individual log entries as they're added to task_logs.json,
    enabling live updates in the frontend without file polling.

    Args:
        spec_id: The spec/task identifier (e.g., "007-task-update-progress-logs")
        chunk: The log chunk dict matching TaskLogStreamChunk interface:
            - type: 'text' | 'tool_start' | 'tool_end' | 'phase_start' | 'phase_end' | 'error'
            - content: (optional) Log message content
            - phase: (optional) Current phase (planning, coding, validation)
            - timestamp: (optional) ISO timestamp
            - tool: (optional) { name: string, input?: string, success?: boolean }
            - subtask_id: (optional) Current subtask identifier
    """
    import logging

    chunk_type = chunk.get("type", "unknown")
    content_preview = (
        chunk.get("content", "")[:50].replace("\n", "\\n") if chunk.get("content") else ""
    )
    logging.getLogger(__name__).debug(
        "[WebSocket] Emitting task-logs:stream - specId: %s, type: %s, content: %s...",
        sanitize_log(spec_id),
        sanitize_log(chunk_type),
        sanitize_log(content_preview),
    )
    payload: dict[str, Any] = {"specId": spec_id, "chunk": chunk}
    if project_id:
        payload["projectId"] = project_id
    await broadcast_event("task-logs:stream", payload)


async def emit_subtask_update(
    task_id: str, subtask_id: str, status: str, previous_status: str | None = None
):
    """Emit a subtask status change event for granular real-time updates.

    This event is emitted when an individual subtask's status changes, allowing
    the frontend to update subtask checkmarks in real-time without waiting for
    the full task update cycle.

    Args:
        task_id: The task/spec identifier
        subtask_id: The subtask identifier (e.g., "1.1", "2.3")
        status: The new status ("pending", "in_progress", "completed", "failed")
        previous_status: The previous status (optional, for logging/debugging)
    """
    import logging

    logger = logging.getLogger(__name__)
    if previous_status:
        logger.info(
            "[WebSocket] Emitting task:subtask-update - taskId: %s, subtaskId: %s, status: %s -> %s",
            sanitize_log(task_id),
            sanitize_log(subtask_id),
            sanitize_log(previous_status),
            sanitize_log(status),
        )
    else:
        logger.info(
            "[WebSocket] Emitting task:subtask-update - taskId: %s, subtaskId: %s, status: %s",
            sanitize_log(task_id),
            sanitize_log(subtask_id),
            sanitize_log(status),
        )
    await broadcast_event(
        "task:subtask-update",
        {
            "taskId": task_id,
            "subtaskId": subtask_id,
            "status": status,
            "previousStatus": previous_status,
        },
    )
