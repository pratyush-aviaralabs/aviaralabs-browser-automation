# Gmail-Based MFA Code Automation — Design

## Intent and why

Every DealerCenter login that requires MFA today needs a human watching
a live screen to type the code in. For the interactive Live Run page
that's merely inconvenient. For the headless workflow queue it's a hard
stop: `workflow/jobs.py`'s `_no_human_mfa_provider` raises immediately
the moment MFA is challenged, because "there's no human available in
headless mode." Any time the saved DealerCenter session expires, every
queued invoice fails until someone notices and manually runs
"Login / Refresh Session."

Connecting a Gmail inbox that receives DealerCenter's MFA emails lets
the system fetch the code itself — for both call sites. The headless
queue gets a real shot at surviving a session expiring unattended; the
live flow gets faster, less error-prone logins.

Decided in conversation: **Gmail is tried first, automatically, every
time** — not a button the user has to click. Manual entry is the
fallback when Gmail doesn't produce a code in time (not connected, API
error, no matching email, parsing failure), not a parallel option
offered up front.

## Goals

- MFA code retrieval tries the connected Gmail inbox first, automatically.
- Falls back to the existing human-typed flow (live) or fails clearly (headless) when Gmail doesn't produce a code.
- Admin UI to connect, disconnect, and test the Gmail connection.
- Admin UI to configure the DealerCenter account's own username/password, moving them off `.env` onto a DB row an admin can rotate without SSH access.
- No change to DealerCenter login mechanics, selectors, or the SMS→Email MFA-switch logic already in `LoginTool` — this sits entirely on the "where does the code come from" side.

## Non-goals

- Per-tenant Gmail connections. DealerCenter automation is a single shared account today (`DEALER_CENTER_USERNAME`/`PASSWORD` is one global env var, not tenant-scoped) — the Gmail connection mirrors that: one shared connection for the one inbox that receives this account's codes.
- Encrypting the stored OAuth tokens at the application layer. The existing `oauth_accounts` table (fastapi-users' own Google-login tokens) already stores access/refresh tokens in plaintext DB columns — this follows the same precedent. Worth revisiting later if the bar needs to be higher; flagged, not solved, here.
- Gmail message search beyond exact sender + subject match. DealerCenter's email format is fixed and already in hand (see below) — no fuzzy matching, no supporting other MFA senders.
- Any change to how DealerCenter triggers MFA, or to the SMS→Email auto-switch already shipped.

## Anti-goals

- Returning a stale/already-tried code on a retry. LoginTool retries MFA up to twice; a naive "fetch latest matching email" re-read would hand back the same rejected code both times.
- Silently blocking the live UI with no feedback while Gmail is being checked, making it look hung (echoes the exact "nothing streams, looks broken" bug from earlier this week).
- A single human-mistypeable Gmail OAuth flow that can't tell the admin *why* it's not connected (expired refresh token vs. never connected vs. revoked access).

## Constraints

- `LoginTool.run(..., mfa_code_provider: Callable[[], str])` is the existing extension point — this feature must plug into it, not change its signature.
- The real email, confirmed from the account's inbox:
  - From: `do-not-reply@dealercenter.net`
  - Subject: `Your authentication code`
  - Body contains: `Your code is:\n\n255576\nThis passcode will expire in 5 minutes.`
  - Code expires 5 minutes after send.
- `httpx` and `httpx-oauth` are already dependencies — no new package needed. Gmail's REST API is called directly via `httpx` (not the heavier `google-api-python-client`), same as the rest of this codebase's dependency philosophy.
- `GoogleOAuth2` (httpx-oauth) is already used for app-login OAuth with `userinfo.profile`/`userinfo.email` scopes — this feature needs its own client instance with `gmail.readonly` scope and its own callback route; it must **not** reuse fastapi-users' `get_oauth_router()`, which is wired to log someone into *this app*, not store a side-channel token.
- Google only returns a `refresh_token` when the authorization request includes `access_type=offline&prompt=consent` — required for a long-lived connection that outlives the admin's own browser session.

## Approaches (recap — already agreed in conversation)

A `GmailMfaCodeProvider` implementing the existing `Callable[[], str]`
interface, composed with the existing human-waiter for the live flow.
Rejected: a Tool (fights the Tool abstraction, which expects a
`BrowserDriver` and produces a ToolRun log tied to browser action —
fetching an email does neither), and a separate Workflow (a Workflow is
a tracked per-invoice sequence; this is login plumbing shared by every
workflow, not an invoice outcome).

## Decided design

### Data model — one new table

```python
class GmailMfaConnection(Base):
    """Singleton in practice (one shared DealerCenter account, one
    inbox) — enforced by the service layer always operating on the
    single existing row, not a DB constraint, same spirit as the
    single global DEALER_CENTER_USERNAME/PASSWORD."""
    __tablename__ = "gmail_mfa_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connected_email: Mapped[str] = mapped_column(String(320))
    access_token: Mapped[str] = mapped_column(String(2048))
    refresh_token: Mapped[str] = mapped_column(String(2048))
    token_expires_at: Mapped[datetime] = mapped_column(DateTime)
    connected_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    connected_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
```

One alembic migration (`alembic revision --autogenerate`), no changes
to any existing table.

### OAuth connect/disconnect/test — new router, superadmin-only

New `dealercenter_agent/web/gmail_integration.py`, mounted in `app.py`
the same way `organizations_router` is, gated with the existing
`require_superadmin` dependency (same as `/organizations`):

- `GET /integrations/gmail/status` → `{connected: bool, email: str | None, connected_at: str | None}`.
- `GET /integrations/gmail/connect` → redirects to Google's consent screen. Builds its own `GoogleOAuth2(client_id, client_secret, scopes=["https://www.googleapis.com/auth/gmail.readonly"])` (reusing the same `AuthConfig.google_client_id/secret` already configured — same Google Cloud project, different scope/route, not the login client), with `access_type=offline` and `prompt=consent` as `extras_params` on `get_authorization_url`.
- `GET /integrations/gmail/callback` → exchanges the code via `get_access_token`, upserts the single `GmailMfaConnection` row (replacing whatever was there before — reconnecting is just connecting again), redirects back to the integrations page.
- `POST /integrations/gmail/disconnect` → `revoke_token` then delete the row. Must not fail the whole request if `revoke_token` 400s (Google already expired it, etc.) — log and delete the row regardless, since the goal is "stop using this," not "guarantee Google's side is clean."
- `POST /integrations/gmail/test` → two pieces of evidence, both read-only, neither consumes/marks anything:
  1. Calls Gmail's `users.getProfile` to confirm the token is live and show the connected email.
  2. Runs the same search the real provider uses (see below) and reports what it finds: either the most recent matching email's received time and the code it would parse out, or "no matching email found in the last 5 minutes."

### GmailMfaCodeProvider

New `dealercenter_agent/automation/gmail_mfa.py`:

```python
class GmailMfaCodeProvider:
    """Callable[[], str] — same interface MfaWaiter implements. Polls
    the connected Gmail inbox for a NEW DealerCenter MFA email (newer
    than either when this instance was created, or the last code it
    already returned) and extracts the 6-digit code. Raises
    TimeoutError if nothing matching shows up within the poll window —
    same shape as MfaWaiter's own timeout, so callers compose them
    identically."""

    def __init__(self, emit: EventSink, poll_timeout_seconds: int = 60, poll_interval_seconds: float = 3.0):
        ...

    def __call__(self) -> str:
        # 1. Load the single GmailMfaConnection row; raise TimeoutError
        #    immediately (not a 60s wait) if there isn't one — "not
        #    connected" shouldn't cost a minute before falling back.
        # 2. Refresh the access token if token_expires_at has passed
        #    (httpx_oauth's refresh_token()). Persist with a
        #    compare-and-swap, not a blind overwrite: only write if the
        #    row's access_token still equals what was read before
        #    refreshing (same WATCH/compare-and-delete spirit as
        #    session_lock.py) — a concurrent Test Connection call and a
        #    real login can both decide to refresh around the same
        #    moment, and the loser must not clobber the winner's
        #    possibly-rotated refresh_token with a stale one.
        # 3. Poll (up to poll_timeout_seconds, every poll_interval_seconds):
        #    GET /gmail/v1/users/me/messages?maxResults=10
        #    (list RECENT messages, no q= search — Gmail's search index
        #    has its own propagation lag on top of poll-interval
        #    tuning, which competes with the 5-minute code expiry;
        #    listing avoids that lag entirely). Filter the returned
        #    messages client-side by From/Subject headers (fetched via
        #    messages.get, format=metadata — cheap, no body download
        #    until a candidate matches).
        #    Take the newest match whose internalDate is AFTER this
        #    call's start time (not "after connection", per-call —
        #    this is what makes a retry fetch a FRESH code instead of
        #    re-returning an already-rejected one) and whose id hasn't
        #    already been returned by this same provider instance.
        # 4. Fetch that message's body (messages.get, format=full),
        #    decode the text/plain part, extract via
        #    re.search(r"code is:\s*\n*\s*(\d{6})", body, re.IGNORECASE).
        # 5. Record the message id as consumed; return the code.
        # 6. Nothing matched within the window -> raise TimeoutError.
```

### Composing "Gmail first, manual fallback" — live flow

New small wrapper in `web/runner.py`, replacing the bare `MfaWaiter`
instance passed to `LoginTool`:

```python
class GmailThenManualMfaProvider:
    """The actual mfa_code_provider LoginTool receives for every live
    run. Emits mfa_checking_gmail first so the UI can show that state
    instead of looking hung; only emits mfa_required (today's manual
    prompt) if Gmail didn't come through."""

    def __init__(self, emit, manual_waiter: MfaWaiter):
        self._emit = emit
        self._gmail = GmailMfaCodeProvider(emit)
        self._manual = manual_waiter

    def __call__(self) -> str:
        self._emit({"type": "mfa_checking_gmail"})
        try:
            return self._gmail()
        except TimeoutError:
            return self._manual()
```

`LoginTool`'s own retry loop (`MFA_MAX_ATTEMPTS = 2`) calls the whole
provider again on a rejected code — meaning a rejected Gmail-sourced
code falls through to manual entry on retry 2, which is the right
behavior (if Gmail handed back a wrong/stale code once, trying Gmail
again is less promising than asking the human watching the screen).

### Composing it — headless queue

`workflow/jobs.py`'s `_no_human_mfa_provider` is replaced with a
`GmailMfaCodeProvider` used directly (no manual fallback exists
headless — there's no human). Its `TimeoutError` propagates up through
`LoginTool` → `_run_step`'s existing generic exception handling, same
as today's immediate failure, just with a real attempt in between and
a clearer reason (`"Gmail did not produce an MFA code within 60s"`
instead of `"no human available in headless mode"`).

### Live UI changes

- New `mfa_checking_gmail` WebSocket message type → `index.html` shows
  a lightweight "Checking Gmail for your code…" state (reusing the
  existing `mfa-box` container, not a new one) instead of immediately
  showing the manual input.
- `mfa_required` (unchanged message type) → swaps to today's manual
  6-digit input, exactly as now.
- New `/app-relay/integrations.html` page (sidebar link, superadmin-only
  — hidden for admin role, matching how `/organizations` is already
  superadmin-gated): connection status card, Connect/Reconnect button,
  Disconnect button, Test Connection button showing both pieces of
  evidence from `/integrations/gmail/test`.

### DealerCenter credentials via UI (added in conversation)

Same motivation as the Gmail connection: `DEALER_CENTER_USERNAME`/
`PASSWORD` are currently hardcoded in `.env`, readable only by whoever
has shell access to the VM. Moving them to a DB row editable from the
same superadmin-gated Integrations page means rotating the DealerCenter
password doesn't require an SSH session and a service restart.

**Data model — one more new table:**

```python
class DealerCenterCredentials(Base):
    """Singleton, same spirit as GmailMfaConnection. Write-only from
    the UI's perspective — the password is never read back out through
    any API response, only ever overwritten."""
    __tablename__ = "dealercenter_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(320))
    password: Mapped[str] = mapped_column(String(1024))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
```

**Fallback, not a breaking change:** a new
`get_dealercenter_credentials() -> tuple[str, str]` helper (new module,
e.g. `db/dealer_credentials.py`) — queries the single row; if absent,
falls back to `os.environ["DEALER_CENTER_USERNAME"]`/`PASSWORD` exactly
as today. `runner.py`'s `_login()` and `jobs.py`'s login call both
switch to this helper instead of reading `os.environ` directly. This
means the feature ships without requiring anyone to migrate data on
day one — the env vars keep working until someone actually uses the
UI to set a DB-stored credential, which then takes precedence.

**Routes (superadmin-only, same router/page as Gmail):**

- `GET /integrations/dealercenter-credentials/status` → `{configured: bool, username: str | None, updated_at: str | None}` — username is fine to show (it's not secret), password never is.
- `POST /integrations/dealercenter-credentials` → body `{username, password}`, upserts the singleton row. Response echoes back username/updated_at only, never the password.

**UI:** a second card on the same Integrations page — current
username (or "using .env fallback" if no row exists yet), a form with
username + password fields, Save button. No "test" action here (unlike
Gmail, there's no safe read-only way to test a DealerCenter login
without actually attempting one — the existing "Login / Refresh
Session" button on the Live Run page already is that test).

**Left open, matching the Gmail tokens non-goal above:** the password
column is plaintext, same precedent as `oauth_accounts` and the new
`GmailMfaConnection` table. Worth the same later revisit if the bar
needs to be higher.

## Open questions — resolved

1. **`gmail.readonly` grantable today?** Yes — the Google Cloud project is in Testing publishing status; the connecting account (`software@aviaralabs.com`) is being added as a test user. No CASA review needed; this is the ship-now path. (Testing mode caps at 100 test users and tokens need re-consent roughly every 7 days until the app is published — fine for a single internal connection, worth knowing if the token mysteriously needs reconnecting weekly.)
2. **Connected inbox:** `software@aviaralabs.com`, not the `casey@tailgatemotorco.com` address the sample email happened to come from — DealerCenter's account recovery/MFA-notification address will presumably be pointed at this inbox separately (outside this app's scope).

Everything else (poll timing, UI copy, whether Test Connection shows
the raw code) is either settled above or explicitly left to the
builder.

## What's left to the builder

- Exact copy/wording on the integrations page and the "checking
  Gmail…" UI state.
- Whether "Test Connection" displays the actual parsed code value or
  redacts it — showing it is more useful for verifying the parse logic
  works; redacting is more conservative. Either is defensible; pick one
  and note it.
- `poll_timeout_seconds`/`poll_interval_seconds` exact values beyond
  the 60s/3s starting point above — tune against how long DealerCenter
  actually takes to deliver the email in practice.
- Log verbosity for the Gmail polling loop (print-based, matching the
  existing `[session] ...` style, or structured).
