import importlib

import fakeredis
import pytest

from dealercenter_agent.queue import session_lock


def test_lock_key_defaults_to_the_existing_literal_value(monkeypatch):
    monkeypatch.delenv("SESSION_LOCK_KEY", raising=False)
    importlib.reload(session_lock)
    assert session_lock.LOCK_KEY == "dealercenter_agent:active_dealercenter_session"


def test_lock_key_honors_env_override(monkeypatch):
    monkeypatch.setenv("SESSION_LOCK_KEY", "dealercenter_agent:flowhub_tenant_7")
    importlib.reload(session_lock)
    assert session_lock.LOCK_KEY == "dealercenter_agent:flowhub_tenant_7"
    monkeypatch.delenv("SESSION_LOCK_KEY", raising=False)
    importlib.reload(session_lock)


@pytest.fixture
def fake_redis(monkeypatch):
    client = fakeredis.FakeStrictRedis()
    monkeypatch.setattr(session_lock, "get_redis_connection", lambda: client)
    # _held_tokens is process-global (it has to be — it's what lets a
    # real SIGTERM handler find every lock THIS process holds) and so
    # isn't reset by swapping the fake Redis client out from under it;
    # clear it explicitly so one test's un-released token can't leak
    # into the next.
    session_lock._held_tokens.clear()
    yield client
    session_lock._held_tokens.clear()


def test_acquire_succeeds_when_lock_is_free(fake_redis):
    token = session_lock.try_acquire_session_lock()
    assert token is not None
    assert session_lock.is_session_lock_held()


def test_second_acquire_fails_while_first_holds_it(fake_redis):
    first_token = session_lock.try_acquire_session_lock()
    assert first_token is not None

    second_token = session_lock.try_acquire_session_lock()
    assert second_token is None


def test_release_frees_the_lock_for_the_next_acquire(fake_redis):
    token = session_lock.try_acquire_session_lock()
    session_lock.release_session_lock(token)

    assert not session_lock.is_session_lock_held()
    assert session_lock.try_acquire_session_lock() is not None


def test_release_with_wrong_token_does_not_release_someone_elses_lock(fake_redis):
    real_token = session_lock.try_acquire_session_lock()

    session_lock.release_session_lock("not-the-real-token")

    assert session_lock.is_session_lock_held()
    assert session_lock.try_acquire_session_lock() is None  # still held by real_token
    session_lock.release_session_lock(real_token)  # cleanup


def test_release_all_held_locks_releases_a_token_this_process_acquired(fake_redis):
    """Confirmed live (2026-12-10): a `systemctl restart` sends SIGTERM
    mid-session, abandoning whatever thread was holding this lock
    without ever reaching its own try/finally release — every other
    /run, /login/refresh, and /inspect/start then 409s for up to the
    30-minute TTL. release_all_held_locks() is the graceful-shutdown
    hook that avoids waiting on that TTL."""
    session_lock.try_acquire_session_lock()

    session_lock.release_all_held_locks()

    assert not session_lock.is_session_lock_held()


def test_release_all_held_locks_is_a_safe_no_op_when_nothing_is_held(fake_redis):
    session_lock.release_all_held_locks()  # must not raise

    assert not session_lock.is_session_lock_held()


def test_release_all_held_locks_leaves_a_different_processs_lock_alone(fake_redis):
    """_held_tokens only ever contains tokens THIS process itself
    acquired — the cross-process queue worker has its own, separate
    set. Simulate that worker holding the real lock (set directly,
    bypassing try_acquire_session_lock so it's never tracked here) and
    confirm this process's shutdown hook doesn't touch it."""
    fake_redis.set(session_lock.LOCK_KEY, "worker-processs-token", nx=True)

    session_lock.release_all_held_locks()

    assert session_lock.is_session_lock_held()


def test_try_acquire_with_explicit_lock_key_does_not_touch_default_key(monkeypatch):
    calls = []

    class _FakeRedis:
        def set(self, key, token, nx, ex):
            calls.append(key)
            return True

    monkeypatch.setattr(session_lock, "get_redis_connection", lambda: _FakeRedis())
    token = session_lock.try_acquire_session_lock(lock_key="dealercenter_agent:flowhub_tenant_7")
    assert token is not None
    assert calls == ["dealercenter_agent:flowhub_tenant_7"]


def test_try_acquire_with_no_lock_key_uses_default(monkeypatch):
    calls = []

    class _FakeRedis:
        def set(self, key, token, nx, ex):
            calls.append(key)
            return True

    monkeypatch.setattr(session_lock, "get_redis_connection", lambda: _FakeRedis())
    session_lock.try_acquire_session_lock()
    assert calls == [session_lock.LOCK_KEY]
