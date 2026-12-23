"""Cross-process lock ensuring only one real DealerCenter browser
session is ever active at a time — across the web process (manual Run,
Login/Refresh, Inspector) and the future workflow-run queue worker
(separate process, can't see the web process's in-memory
_ACTIVE_RUN_ID check). Needed because two concurrent logins to the
same account previously corrupted the shared session file (confirmed
live, 2026-11-17) — this generalizes that same guarantee across
process boundaries.

TTL is a dead-process safety net, not the primary release path — every
caller should release explicitly (try/finally) the moment its browser
session ends, success or failure. Confirmed live (2026-12-10): a
`systemctl restart` sends SIGTERM to the whole process mid-session,
abandoning whatever thread was holding the lock without ever reaching
its `finally` — the TTL safety net then means every other /run,
/login/refresh, and /inspect/start 409s for up to 30 minutes, which is
exactly what happened. _held_tokens tracks every token THIS process
currently holds so a graceful-shutdown hook (see app.py) can release
them immediately on SIGTERM, instead of leaving it to the TTL. Still
not a substitute for the TTL — a SIGKILL/OOM-kill gives no chance to
run any shutdown hook at all."""

import os
import threading
import uuid

from redis.exceptions import WatchError

from .connection import get_redis_connection

# Overridable per org (e.g. a Flowhub container sets its own value) so
# a second org's concurrent browser session isn't needlessly serialized
# against DealerCenter's — unset, this is exactly today's literal value,
# so the existing DealerCenter container is unaffected.
LOCK_KEY = os.environ.get("SESSION_LOCK_KEY", "dealercenter_agent:active_dealercenter_session")
LOCK_TTL_SECONDS = 30 * 60

_held_tokens: set[str] = set()
_held_tokens_guard = threading.Lock()


def try_acquire_session_lock(lock_key: str | None = None) -> str | None:
    """Returns a token to pass to release_session_lock later, or None
    if another session already holds the lock. lock_key overrides the
    module-level LOCK_KEY for one call — needed by Flowhub Live Run,
    which computes its own per-tenant key at runtime rather than one
    fixed key per process (see live_runner.py)."""
    key = lock_key or LOCK_KEY
    token = uuid.uuid4().hex
    redis = get_redis_connection()
    acquired = redis.set(key, token, nx=True, ex=LOCK_TTL_SECONDS)
    if not acquired:
        return None
    with _held_tokens_guard:
        _held_tokens.add(token)
    return token


def release_session_lock(token: str, lock_key: str | None = None) -> None:
    """Only releases if we're still the holder — WATCH/MULTI/EXEC makes
    the compare-and-delete atomic (no separate Lua/EVAL dependency), so
    a lock that's already expired and been re-acquired by someone else
    is never accidentally released out from under them."""
    key = lock_key or LOCK_KEY
    redis = get_redis_connection()
    with redis.pipeline() as pipe:
        try:
            pipe.watch(key)
            current = pipe.get(key)
            if current is not None and current.decode() == token:
                pipe.multi()
                pipe.delete(key)
                pipe.execute()
            else:
                pipe.unwatch()
        except WatchError:
            # Someone else changed the key between our GET and DELETE —
            # exactly the case we must NOT delete in.
            pass
    with _held_tokens_guard:
        _held_tokens.discard(token)


def release_all_held_locks() -> None:
    """Called from app.py's shutdown hook — releases every lock token
    this process currently holds, so a graceful `systemctl restart`
    while a session is active doesn't leave Redis holding a stale lock
    for the rest of its 30-minute TTL."""
    with _held_tokens_guard:
        tokens = list(_held_tokens)
    for token in tokens:
        release_session_lock(token)


def is_session_lock_held() -> bool:
    return bool(get_redis_connection().exists(LOCK_KEY))
