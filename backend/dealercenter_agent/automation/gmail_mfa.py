"""Polls the connected Gmail inbox for DealerCenter's MFA email and
extracts the 6-digit code — a Callable[[], str], the same interface
LoginTool's mfa_code_provider already expects (see web/runner.py's
MfaWaiter), so this slots in as a second implementation of it rather
than a new abstraction.

Lists RECENT messages (no q= search) — Gmail's search index has its
own propagation lag on top of poll-interval tuning, which competes
with the 5-minute code expiry; listing avoids that lag entirely."""

import asyncio
import base64
import concurrent.futures
import inspect
import re
import time
from datetime import datetime, timezone

import httpx
from httpx_oauth.clients.google import GoogleOAuth2
from httpx_oauth.oauth2 import RefreshTokenError

from ..config import AuthConfig, DBConfig
from ..db.engine import get_session_factory
from ..db.models import GmailMfaConnection

GMAIL_SENDER = "do-not-reply@dealercenter.net"
GMAIL_SUBJECT = "Your authentication code"
MFA_CODE_RE = re.compile(r"code is:\s*\n*\s*(\d{6})", re.IGNORECASE)
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
REFRESH_MAX_ATTEMPTS = 3
REFRESH_RETRY_BACKOFF_SECONDS = (1, 2)

# Confirmed via code review (2026-12-14): internalDate is stamped by
# Google's server, call_start_ms by this host's local clock — with no
# tolerance, a host running even slightly ahead of Google rejects a
# genuinely fresh code forever, degrading to silent fallback (live) or
# failure (headless) with no diagnostic. A few seconds comfortably
# covers normal NTP-synced drift without meaningfully reopening the
# window for re-returning an already-tried code (still blocked by
# _consumed_ids regardless of this tolerance).
CLOCK_SKEW_TOLERANCE_MS = 5000

_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


def await_if_needed(value):
    """httpx-oauth's OAuth methods are coroutines; tests replace them
    with plain sync functions for easy monkeypatching. Bridges both —
    a real call returns an awaitable, a test double returns the value
    directly.

    Confirmed required (2026-12-19): a bare asyncio.run(value) fails
    unconditionally with "cannot be called from a running event loop"
    whenever this runs inside an active create_playwright_driver()
    session — Playwright's sync API leaves the CALLING thread's own
    event-loop state marked as running for its greenlet dispatch,
    deterministically, not just occasionally. In production this
    masqueraded as a Gmail token-refresh failure and even wrongly
    flagged the Gmail connection as needing reconnection, when nothing
    was wrong with the token at all — it only ever surfaced once a
    refresh was actually needed, since the happy path (cached,
    not-yet-expired token) never reaches this call.

    Unlike Playwright's OWN sync API (browser.close() etc, which
    genuinely requires same-thread execution), a bare httpx-oauth
    coroutine has no thread affinity at all — running it to completion
    in a fresh event loop on a separate thread sidesteps the calling
    thread's loop state entirely and is safe regardless of what else
    is active there."""
    if not inspect.isawaitable(value):
        return value
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, value).result()


def list_recent_message_ids(access_token: str) -> list[str]:
    resp = httpx.get(_MESSAGES_URL, params={"maxResults": 10}, headers={"Authorization": f"Bearer {access_token}"})
    return [m["id"] for m in resp.json().get("messages") or []]


def fetch_message_headers(access_token: str, message_id: str) -> tuple[str, str]:
    """Returns (from, subject) — cheap, no body download."""
    resp = httpx.get(
        f"{_MESSAGES_URL}/{message_id}",
        params={"format": "metadata", "metadataHeaders": ["From", "Subject"]},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    headers = resp.json().get("payload", {}).get("headers", [])
    by_name = {h["name"]: h["value"] for h in headers}
    return by_name.get("From", ""), by_name.get("Subject", "")


def is_dealercenter_mfa_email(sender: str, subject: str) -> bool:
    return GMAIL_SENDER in sender and subject.strip() == GMAIL_SUBJECT


def fetch_message_body_and_date(access_token: str, message_id: str) -> tuple[str, int]:
    """Returns (plain-text body, internalDate in epoch ms). DealerCenter's
    email is a flat, non-multipart text/plain message — no MIME-part
    recursion needed."""
    resp = httpx.get(
        f"{_MESSAGES_URL}/{message_id}",
        params={"format": "full"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    data = resp.json()
    internal_date_ms = int(data.get("internalDate", "0"))
    payload = data.get("payload", {})
    body_data = payload.get("body", {}).get("data", "")
    if not body_data:
        for part in payload.get("parts", []):
            if part.get("mimeType") == "text/plain":
                body_data = part.get("body", {}).get("data", "")
                break
    if not body_data:
        return "", internal_date_ms
    padded = body_data + "=" * (-len(body_data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace"), internal_date_ms


def extract_code(body_text: str) -> str | None:
    match = MFA_CODE_RE.search(body_text)
    return match.group(1) if match else None


class GmailMfaCodeProvider:
    """Callable[[], str] — same interface MfaWaiter implements. Raises
    TimeoutError if nothing matching shows up within the poll window —
    same shape as MfaWaiter's own timeout, so callers compose them
    identically."""

    def __init__(self, emit, session_factory=None, poll_timeout_seconds: int = 60, poll_interval_seconds: float = 3.0):
        self._emit = emit
        self._session_factory = session_factory or get_session_factory(DBConfig())
        self._poll_timeout_seconds = poll_timeout_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._consumed_ids: set[str] = set()
        self._mfa_requested_at_ms: int | None = None

    def note_mfa_requested_at(self, timestamp_ms: int) -> None:
        """Lets the caller (LoginTool) record when the MFA challenge
        screen actually rendered — i.e. when DealerCenter sent the
        email — instead of this method defaulting to the wall-clock
        time __call__ happens to run at. Confirmed required (2026-12-19):
        the Playwright automation between the challenge rendering and
        __call__ actually running (waiting for the MFA field, detecting
        SMS vs email) has enough variable overhead to routinely exceed
        CLOCK_SKEW_TOLERANCE_MS, so an already-delivered email was being
        wrongly rejected as stale about half the time. Consumed once,
        by the next __call__, so a later attempt that forgets to note a
        fresh time falls back to real wall-clock time rather than an
        increasingly stale leftover."""
        self._mfa_requested_at_ms = timestamp_ms

    def __call__(self) -> str:
        call_start_ms = self._mfa_requested_at_ms if self._mfa_requested_at_ms is not None else int(time.time() * 1000)
        self._mfa_requested_at_ms = None

        with self._session_factory() as session:
            row = session.query(GmailMfaConnection).first()
        if row is None:
            raise TimeoutError("Gmail not connected")

        access_token = self._ensure_fresh_token(row)

        deadline = time.monotonic() + self._poll_timeout_seconds
        while True:
            for message_id in list_recent_message_ids(access_token):
                if message_id in self._consumed_ids:
                    continue
                sender, subject = fetch_message_headers(access_token, message_id)
                if not is_dealercenter_mfa_email(sender, subject):
                    continue
                body, internal_date_ms = fetch_message_body_and_date(access_token, message_id)
                if internal_date_ms <= call_start_ms - CLOCK_SKEW_TOLERANCE_MS:
                    continue
                code = extract_code(body)
                if code is None:
                    continue
                self._consumed_ids.add(message_id)
                return code
            if time.monotonic() >= deadline:
                raise TimeoutError("no matching email found")
            time.sleep(self._poll_interval_seconds)

    @staticmethod
    def _is_transient_refresh_error(exc: Exception) -> bool:
        """RefreshTokenError.response is None for a connection-level
        failure (no HTTP response at all), and a real httpx.Response
        for an HTTP-level one. A 5xx is Google's side having issues;
        a 4xx (e.g. invalid_grant) is Google rejecting this specific
        refresh token — that one is permanent, not worth retrying."""
        if not isinstance(exc, RefreshTokenError):
            return False  # unexpected shape — treat conservatively as permanent
        if exc.response is None:
            return True
        return exc.response.status_code >= 500

    def _mark_needs_reconnect(self) -> None:
        with self._session_factory() as session:
            current = session.query(GmailMfaConnection).first()
            if current is not None:
                current.needs_reconnect = True
                session.commit()

    def _ensure_fresh_token(self, row: GmailMfaConnection) -> str:
        if row.token_expires_at > datetime.now(timezone.utc).replace(tzinfo=None):
            return row.access_token

        before_token = row.access_token
        cfg = AuthConfig()
        client = GoogleOAuth2(cfg.google_client_id, cfg.google_client_secret, scopes=GMAIL_SCOPES)

        new_token = None
        for attempt in range(REFRESH_MAX_ATTEMPTS):
            try:
                new_token = await_if_needed(client.refresh_token(row.refresh_token))
                break
            except Exception as exc:
                if not self._is_transient_refresh_error(exc):
                    # Google rejected the refresh token outright (e.g.
                    # invalid_grant) — the connection is dead until an
                    # admin reconnects via the Integrations page.
                    # Retrying won't help, so flag it right away and
                    # let the caller's fallback (GmailThenManualMfaProvider)
                    # take over.
                    self._mark_needs_reconnect()
                    raise
                if attempt == REFRESH_MAX_ATTEMPTS - 1:
                    # Exhausted retries on a transient failure (network
                    # blip, Google-side 5xx) — this says nothing about
                    # the refresh token itself, so leave needs_reconnect
                    # alone; it'll likely succeed next time.
                    raise
                time.sleep(REFRESH_RETRY_BACKOFF_SECONDS[attempt])

        with self._session_factory() as session:
            current = session.query(GmailMfaConnection).first()
            if current is not None and current.access_token == before_token:
                current.access_token = new_token["access_token"]
                current.token_expires_at = datetime.fromtimestamp(new_token["expires_at"], tz=timezone.utc).replace(tzinfo=None)
                current.needs_reconnect = False
                session.commit()
                return current.access_token
            # Someone else already refreshed it — use whatever is there now.
            return current.access_token if current is not None else new_token["access_token"]
