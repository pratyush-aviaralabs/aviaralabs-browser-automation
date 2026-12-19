import asyncio
import base64
import time
from datetime import datetime

import httpx
import pytest
from httpx_oauth.clients.google import GoogleOAuth2
from httpx_oauth.oauth2 import OAuth2Token, RefreshTokenError

from dealercenter_agent.automation.gmail_mfa import GMAIL_SENDER, GMAIL_SUBJECT, GmailMfaCodeProvider, await_if_needed


def test_await_if_needed_works_even_when_a_loop_is_already_running_in_this_thread():
    """Confirmed required (2026-12-19), reproduced live: asyncio.run()
    unconditionally raises "cannot be called from a running event loop"
    whenever this runs inside an active create_playwright_driver()
    session — Playwright's sync API leaves the CALLING thread's
    event-loop state marked as running for its own greenlet dispatch,
    deterministically, not intermittently (confirmed via a minimal
    repro: a no-op asyncio.run() fails every time inside a
    `with create_playwright_driver(...)` block, succeeds identically
    outside one). This masqueraded as a Gmail-refresh-token failure in
    production, even wrongly flagging the Gmail connection as
    needs_reconnect, when nothing was wrong with the token at all.

    Reproduced here without needing a real Playwright session: calling
    the plain sync await_if_needed() from inside a coroutine that is
    itself already running under asyncio.run() puts this thread in the
    exact same state — a loop already running — that triggers the
    identical RuntimeError."""

    async def inner():
        return "token"

    async def outer():
        return await_if_needed(inner())

    assert asyncio.run(outer()) == "token"
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.db.models import Base, GmailMfaConnection


@pytest.fixture
def db_session_factory():
    # StaticPool + check_same_thread=False, not get_engine()'s plain
    # default (SQLAlchemy's auto-selected SingletonThreadPool for
    # ":memory:" URLs) — confirmed required (2026-12-19): await_if_needed
    # now legitimately runs on a worker thread (see its own docstring),
    # and test_refresh_does_not_clobber_a_concurrently_refreshed_token's
    # fake_refresh() opens its own session mid-"network call" to
    # simulate a concurrent writer. SingletonThreadPool hands a
    # different thread a brand new, empty in-memory database ("no such
    # table"); a real Postgres connection has no such per-thread
    # quirk, so this fixture should behave like one.
    engine = create_engine(
        "sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine)
    return SessionFactory


def _seed_connection(session_factory, token_expires_at=None, access_token="at-1", refresh_token="rt-1", needs_reconnect=False):
    if token_expires_at is None:
        token_expires_at = datetime(2030, 1, 1)
    with session_factory() as session:
        session.add(GmailMfaConnection(
            connected_email="software@aviaralabs.com",
            access_token=access_token, refresh_token=refresh_token,
            token_expires_at=token_expires_at, needs_reconnect=needs_reconnect,
        ))
        session.commit()


class _FakeResponse:
    def __init__(self, json_data):
        self._json = json_data
        self.status_code = 200

    def json(self):
        return self._json

    def raise_for_status(self):
        pass


def _fake_oauth2_token():
    # Real GoogleOAuth2.refresh_token() returns an OAuth2Token, whose own
    # __init__ computes expires_at from expires_in — match that exactly
    # rather than hand-rolling expires_at here.
    return OAuth2Token({"access_token": "at-2", "refresh_token": "rt-1", "expires_in": 3600})


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def test_raises_immediately_when_not_connected(db_session_factory):
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=60)
    t0 = time.monotonic()
    with pytest.raises(TimeoutError, match="not connected"):
        provider()
    assert time.monotonic() - t0 < 1  # must not have actually waited out the 60s timeout


def test_raises_timeout_error_when_nothing_matches(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.2, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()


def _message_fixture(url, headers_only, *, sender=GMAIL_SENDER, subject=GMAIL_SUBJECT,
                      code="255576", internal_date_ms=None):
    if internal_date_ms is None:
        internal_date_ms = int(time.time() * 1000) + 3_600_000  # 1h in the future, safely "after start"
    if headers_only:
        return _FakeResponse({"payload": {"headers": [
            {"name": "From", "value": sender},
            {"name": "Subject", "value": subject},
        ]}})
    body_text = f"Your code is:\n\n{code}\nThis passcode will expire in 5 minutes."
    return _FakeResponse({
        "internalDate": str(internal_date_ms),
        "payload": {"mimeType": "text/plain", "body": {"data": _b64(body_text)}},
    })


def test_extracts_code_from_matching_message_and_ignores_others(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory)

    def fake_get(url, **k):
        if url.endswith("/messages"):
            return _FakeResponse({"messages": [{"id": "m1"}, {"id": "m2"}]})
        headers_only = k.get("params", {}).get("format") == "metadata"
        if url.endswith("/m1"):
            return _message_fixture(url, headers_only, sender="someone-else@example.com", subject="Unrelated")
        return _message_fixture(url, headers_only, code="255576")

    monkeypatch.setattr(httpx, "get", fake_get)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory)
    assert provider() == "255576"


def test_does_not_return_the_same_message_twice_on_retry(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory)

    def fake_get(url, **k):
        if url.endswith("/messages"):
            return _FakeResponse({"messages": [{"id": "m1"}]})
        headers_only = k.get("params", {}).get("format") == "metadata"
        return _message_fixture(url, headers_only, code="255576")

    monkeypatch.setattr(httpx, "get", fake_get)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.2, poll_interval_seconds=0.05)

    assert provider() == "255576"
    with pytest.raises(TimeoutError):
        provider()  # same message, already consumed — must not be returned again


def test_refreshes_expired_token_before_calling_gmail(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory, token_expires_at=datetime(2020, 1, 1))
    refreshed = {}

    async def fake_refresh(self, rt):
        refreshed["called"] = rt
        return _fake_oauth2_token()

    monkeypatch.setattr(GoogleOAuth2, "refresh_token", fake_refresh)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.1, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()
    assert refreshed["called"] == "rt-1"

    with db_session_factory() as session:
        row = session.query(GmailMfaConnection).first()
        assert row.access_token == "at-2"


def test_refresh_does_not_clobber_a_concurrently_refreshed_token(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory, token_expires_at=datetime(2020, 1, 1))

    async def fake_refresh(self, rt):
        # Simulate a concurrent writer (e.g. a "Test Connection" click)
        # refreshing and persisting a DIFFERENT token while this
        # refresh is in flight, before this call's own write happens.
        with db_session_factory() as session:
            row = session.query(GmailMfaConnection).first()
            row.access_token = "at-from-concurrent-writer"
            session.commit()
        return _fake_oauth2_token()  # would persist "at-2" if not CAS-guarded

    monkeypatch.setattr(GoogleOAuth2, "refresh_token", fake_refresh)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.1, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()

    with db_session_factory() as session:
        row = session.query(GmailMfaConnection).first()
        assert row.access_token == "at-from-concurrent-writer"


def test_marks_needs_reconnect_when_refresh_fails_with_a_permanent_error(db_session_factory, monkeypatch):
    """A revoked/expired refresh token (Google's invalid_grant, a 400)
    means the connection is dead until an admin reconnects — surface
    that on the row instead of letting the failure look like a
    transient Gmail hiccup. No point retrying this kind of failure."""
    _seed_connection(db_session_factory, token_expires_at=datetime(2020, 1, 1))
    attempts = {"count": 0}

    async def fake_refresh(self, rt):
        attempts["count"] += 1
        raise RefreshTokenError("invalid_grant", httpx.Response(400, request=httpx.Request("POST", "https://x")))

    monkeypatch.setattr(GoogleOAuth2, "refresh_token", fake_refresh)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory)
    with pytest.raises(RefreshTokenError):
        provider()

    assert attempts["count"] == 1  # permanent error — never retried
    with db_session_factory() as session:
        row = session.query(GmailMfaConnection).first()
        assert row.needs_reconnect is True


def test_retries_and_recovers_from_a_transient_refresh_error(db_session_factory, monkeypatch):
    """A connection blip or a Google-side 5xx is not the user's
    connection being broken — retry it silently and never flag
    needs_reconnect for something that fixes itself."""
    _seed_connection(db_session_factory, token_expires_at=datetime(2020, 1, 1), needs_reconnect=False)
    attempts = {"count": 0}

    async def fake_refresh(self, rt):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise RefreshTokenError("connection reset")  # no response — connection-level error
        return _fake_oauth2_token()

    monkeypatch.setattr(GoogleOAuth2, "refresh_token", fake_refresh)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.1, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()

    assert attempts["count"] == 3
    with db_session_factory() as session:
        row = session.query(GmailMfaConnection).first()
        assert row.needs_reconnect is False
        assert row.access_token == "at-2"


def test_gives_up_after_exhausting_retries_on_persistent_transient_errors(db_session_factory, monkeypatch):
    """Retries are bounded — a Gmail outage must not hang a login
    attempt forever, and must not be mistaken for a dead connection
    either, since it says nothing about the refresh token itself."""
    _seed_connection(db_session_factory, token_expires_at=datetime(2020, 1, 1))
    attempts = {"count": 0}

    async def fake_refresh(self, rt):
        attempts["count"] += 1
        raise RefreshTokenError("still down")  # no response — always transient

    monkeypatch.setattr(GoogleOAuth2, "refresh_token", fake_refresh)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory)
    with pytest.raises(RefreshTokenError):
        provider()

    assert attempts["count"] == 3  # exhausted all attempts
    with db_session_factory() as session:
        row = session.query(GmailMfaConnection).first()
        assert row.needs_reconnect is False  # never flagged — this wasn't an auth failure


def test_clears_needs_reconnect_on_a_successful_refresh(db_session_factory, monkeypatch):
    with db_session_factory() as session:
        session.add(GmailMfaConnection(
            connected_email="software@aviaralabs.com", access_token="at-1", refresh_token="rt-1",
            token_expires_at=datetime(2020, 1, 1), needs_reconnect=True,
        ))
        session.commit()

    async def fake_refresh(self, rt):
        return _fake_oauth2_token()

    monkeypatch.setattr(GoogleOAuth2, "refresh_token", fake_refresh)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.1, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()

    with db_session_factory() as session:
        row = session.query(GmailMfaConnection).first()
        assert row.needs_reconnect is False


def test_uses_a_noted_request_time_instead_of_call_time_for_staleness_check(db_session_factory, monkeypatch):
    """Confirmed root cause (2026-12-19) of the ~50% "no matching email
    found" failure rate: DealerCenter sends the MFA email as soon as the
    challenge screen renders, not when this provider's __call__ happens
    to run — and the Playwright automation in between (waiting for the
    MFA field, detecting SMS vs email) has enough variable overhead to
    routinely exceed CLOCK_SKEW_TOLERANCE_MS, so call_start_ms-based
    staleness wrongly rejected an email that had, in reality, already
    arrived for THIS attempt. note_mfa_requested_at() lets the caller
    (LoginTool) supply the real request-time reference instead."""
    _seed_connection(db_session_factory)
    requested_at_ms = int(time.time() * 1000) - 6000  # challenge screen rendered ~6s before __call__ runs

    def fake_get(url, **k):
        if url.endswith("/messages"):
            return _FakeResponse({"messages": [{"id": "m1"}]})
        headers_only = k.get("params", {}).get("format") == "metadata"
        return _message_fixture(url, headers_only, code="255576", internal_date_ms=requested_at_ms)

    monkeypatch.setattr(httpx, "get", fake_get)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.2, poll_interval_seconds=0.05)
    provider.note_mfa_requested_at(requested_at_ms)

    assert provider() == "255576"


def test_tolerates_small_clock_skew_between_this_host_and_gmails_server(db_session_factory, monkeypatch):
    """Confirmed via code review: internalDate is stamped by Google's
    server, call_start_ms by this host's local clock — a host running
    even slightly ahead of Google would otherwise reject a genuinely
    fresh code forever, with no error, just silent fallback/failure."""
    _seed_connection(db_session_factory)
    # Pinned once, relative to the call about to happen — simulates the
    # local host's clock running 2s ahead of Google's. Must NOT be
    # recomputed per poll iteration, or it drifts past call_start_ms on
    # its own after one poll_interval and the test proves nothing.
    skewed_date_ms = int(time.time() * 1000) - 2000

    def fake_get(url, **k):
        if url.endswith("/messages"):
            return _FakeResponse({"messages": [{"id": "m1"}]})
        headers_only = k.get("params", {}).get("format") == "metadata"
        return _message_fixture(url, headers_only, code="255576", internal_date_ms=skewed_date_ms)

    monkeypatch.setattr(httpx, "get", fake_get)
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.2, poll_interval_seconds=0.05)

    assert provider() == "255576"
