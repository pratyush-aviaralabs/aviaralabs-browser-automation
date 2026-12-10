# Gmail-Based MFA Code Automation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** DealerCenter MFA codes are fetched automatically from a connected Gmail inbox (tried first, every time), falling back to the existing human-typed flow live or failing clearly headless; DealerCenter's own login credentials move from `.env` to a UI-editable DB row.

**Architecture:** One new `Callable[[], str]` implementation (`GmailMfaCodeProvider`) slots into the exact extension point `LoginTool` already exposes, composed with the existing `MfaWaiter` for the live flow and used directly (no fallback possible) for the headless queue. Two new singleton DB tables back a new superadmin-only router and UI page for connecting Gmail and setting DealerCenter credentials.

**Tech Stack:** FastAPI, SQLAlchemy/Alembic, httpx (direct REST calls, no SDK), httpx-oauth's `GoogleOAuth2` (OAuth dance only), plain HTML/JS static pages (existing pattern, no framework).

**Spec:** `docs/superpowers/specs/2026-12-10-gmail-mfa-automation-design.md`

## Global Constraints

- `LoginTool.run(..., mfa_code_provider: Callable[[], str])`'s signature does not change.
- No new Python dependency — `httpx` and `httpx-oauth` are already in `requirements.txt`.
- Gmail scope is `https://www.googleapis.com/auth/gmail.readonly` only — read access, never send/modify/delete.
- One shared `GmailMfaConnection` row and one shared `DealerCenterCredentials` row (singleton tables, enforced in the service layer, not a DB constraint) — no per-tenant scoping.
- DealerCenter email to match: From `do-not-reply@dealercenter.net`, Subject `Your authentication code`, body containing `Your code is:\n\n<6 digits>\nThis passcode will expire in 5 minutes.`
- `get_dealercenter_credentials()` must fall back to `os.environ["DEALER_CENTER_USERNAME"]`/`PASSWORD` when no DB row exists — existing deployments keep working unmodified.
- All new routes superadmin-only, via the existing `require_superadmin` dependency (`auth/backend.py`) — same pattern as `web/organizations.py`.
- httpx calls follow the existing module-level `httpx.get(...)`/`httpx.post(...)` pattern (see `ingestion/callback.py`), so tests can `monkeypatch.setattr(httpx, "get", ...)` the same way `test_callback.py` already does.

## Review Focus

- **Gmail not connected at all** when `GmailMfaCodeProvider` is called — must fail fast (no 60s wait) so the live flow falls back to manual promptly instead of looking hung.
- **A rejected MFA code retried** — `LoginTool` calls the provider again; it must not hand back the exact same already-tried code (the anti-goal the design calls out explicitly).
- **An expired access token** at the moment a code is needed — must transparently refresh before the first Gmail call, not surface a raw 401 as "no code found."
- **Two refreshes racing** (a live login and a concurrent "Test Connection" click) — the loser of the race must not persist a stale token over the winner's.
- **No `DealerCenterCredentials` row ever created** (fresh deploy, nobody's touched the new UI yet) — `get_dealercenter_credentials()` must still work exactly as today via the env vars, with no behavior change for existing deployments.

---

### Task 1: DB models + migration

**Files:**
- Modify: `backend/dealercenter_agent/db/models.py` (add two classes)
- Create: `backend/alembic/versions/<rev>_add_gmail_mfa_and_dealercenter_credentials.py`
- Test: `backend/tests/db/test_models.py` (add two round-trip tests)

**Interfaces:**
- Produces: `GmailMfaConnection` (`id`, `connected_email: str`, `access_token: str`, `refresh_token: str`, `token_expires_at: datetime`, `connected_at: datetime`, `connected_by_user_id: int | None`) and `DealerCenterCredentials` (`id`, `username: str`, `password: str`, `updated_at: datetime`, `updated_by_user_id: int | None`) — both `Base` subclasses, both with a plain `Integer` `id` primary key, no uniqueness constraint beyond "the service layer always operates on the single existing row" per the design.

- [ ] **Step 1: Write the failing round-trip tests**

```python
def test_gmail_mfa_connection_round_trip(db_session):
    conn = GmailMfaConnection(
        connected_email="software@aviaralabs.com",
        access_token="at-1", refresh_token="rt-1",
        token_expires_at=datetime(2026, 12, 10, 12, 0),
    )
    db_session.add(conn)
    db_session.commit()
    fetched = db_session.get(GmailMfaConnection, conn.id)
    assert fetched.connected_email == "software@aviaralabs.com"

def test_dealercenter_credentials_round_trip(db_session):
    creds = DealerCenterCredentials(username="dc-user", password="dc-pass")
    db_session.add(creds)
    db_session.commit()
    fetched = db_session.get(DealerCenterCredentials, creds.id)
    assert fetched.username == "dc-user"
    assert fetched.password == "dc-pass"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/db/test_models.py -k "gmail_mfa_connection or dealercenter_credentials" -v`
Expected: FAIL with `ImportError`/`NameError` — the classes don't exist yet.

- [ ] **Step 3: Add `GmailMfaConnection` and `DealerCenterCredentials` to `db/models.py`**

Match the existing `Tenant`/`User` style exactly: `Mapped[...]` + `mapped_column(...)`, `String` lengths explicit (`String(320)` for emails/usernames, `String(2048)` for tokens, `String(1024)` for the password — matches `User.hashed_password`'s own length), `DateTime` (not `Date`), `connected_at`/`updated_at` default to `_utcnow` (already defined in this file). `connected_by_user_id`/`updated_by_user_id` are `ForeignKey("users.id")`, `nullable=True`.

- [ ] **Step 4: Generate and inspect the migration**

Run: `cd backend && venv/bin/python -m alembic revision --autogenerate -m "add gmail mfa connection and dealercenter credentials"`

Open the generated file and confirm it only adds the two new tables — no unrelated autogenerate noise (a known alembic quirk with SQLite/Postgres type diffs; strip anything not about these two tables).

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/db/test_models.py -v`
Expected: PASS, full file, no regressions.

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/db/models.py backend/alembic/versions/ backend/tests/db/test_models.py
git commit -m "feat: add GmailMfaConnection and DealerCenterCredentials tables"
```

---

### Task 2: `get_dealercenter_credentials()` helper

**Files:**
- Create: `backend/dealercenter_agent/db/dealer_credentials.py`
- Test: `backend/tests/db/test_dealer_credentials.py`

**Interfaces:**
- Consumes: `DealerCenterCredentials` (Task 1), `get_session_factory` (`db/engine.py`, same pattern `web/organizations.py` uses).
- Produces: `get_dealercenter_credentials(session_factory=None) -> tuple[str, str]` — returns `(username, password)`. `session_factory` is optional (defaults to building one from `DBConfig()`, same pattern as `web/organizations.py`'s module-level `_SESSION_FACTORY`) purely so tests can inject an in-memory one.

- [ ] **Step 1: Write the failing tests**

```python
def test_returns_env_vars_when_no_row_exists(db_session_factory, monkeypatch):
    monkeypatch.setenv("DEALER_CENTER_USERNAME", "env-user")
    monkeypatch.setenv("DEALER_CENTER_PASSWORD", "env-pass")
    assert get_dealercenter_credentials(db_session_factory) == ("env-user", "env-pass")

def test_returns_db_row_when_present(db_session_factory):
    with db_session_factory() as session:
        session.add(DealerCenterCredentials(username="db-user", password="db-pass"))
        session.commit()
    assert get_dealercenter_credentials(db_session_factory) == ("db-user", "db-pass")

def test_db_row_takes_precedence_over_env_vars(db_session_factory, monkeypatch):
    monkeypatch.setenv("DEALER_CENTER_USERNAME", "env-user")
    monkeypatch.setenv("DEALER_CENTER_PASSWORD", "env-pass")
    with db_session_factory() as session:
        session.add(DealerCenterCredentials(username="db-user", password="db-pass"))
        session.commit()
    assert get_dealercenter_credentials(db_session_factory) == ("db-user", "db-pass")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/db/test_dealer_credentials.py -v`
Expected: FAIL — module doesn't exist.

- [ ] **Step 3: Implement `get_dealercenter_credentials`**

Query `session.query(DealerCenterCredentials).first()` (singleton — only ever one row); if `None`, return `(os.environ["DEALER_CENTER_USERNAME"], os.environ["DEALER_CENTER_PASSWORD"])`; else `(row.username, row.password)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/db/test_dealer_credentials.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/db/dealer_credentials.py backend/tests/db/test_dealer_credentials.py
git commit -m "feat: add get_dealercenter_credentials() with env-var fallback"
```

---

### Task 3: `GmailMfaCodeProvider`

**Files:**
- Create: `backend/dealercenter_agent/automation/gmail_mfa.py`
- Test: `backend/tests/automation/test_gmail_mfa.py`

**Interfaces:**
- Consumes: `GmailMfaConnection` (Task 1); `httpx.get`/`httpx.post` (module-level, monkeypatchable per `ingestion/callback.py`'s pattern); `httpx_oauth.clients.google.GoogleOAuth2.refresh_token` for expired-token refresh.
- Produces: `GmailMfaCodeProvider` — a class whose instances are `Callable[[], str]` (implements `__call__`), constructor `GmailMfaCodeProvider(emit: EventSink, session_factory=None, poll_timeout_seconds: int = 60, poll_interval_seconds: float = 3.0)`. Also produces `GMAIL_SENDER = "do-not-reply@dealercenter.net"`, `GMAIL_SUBJECT = "Your authentication code"`, `MFA_CODE_RE = re.compile(r"code is:\s*\n*\s*(\d{6})", re.IGNORECASE)` as module constants — `web/gmail_integration.py` (Task 4) reuses these same constants for its `/test` endpoint rather than redefining the match logic.

- [ ] **Step 1: Write the failing tests for the no-connection and timeout paths**

```python
def test_raises_immediately_when_not_connected(db_session_factory):
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=60)
    with pytest.raises(TimeoutError, match="not connected"):
        provider()  # must not actually sleep/poll for 60s — assert via a wall-clock bound in the test

def test_raises_timeout_error_when_nothing_matches(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.2, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/automation/test_gmail_mfa.py -v`
Expected: FAIL — module doesn't exist.

- [ ] **Step 3: Implement the no-connection and empty-poll paths**

`__call__`: load the single `GmailMfaConnection` row; if `None`, `raise TimeoutError("Gmail not connected")` immediately (no polling). Otherwise poll in a loop bounded by `poll_timeout_seconds`, sleeping `poll_interval_seconds` between attempts, calling a private `_list_recent_message_ids()` each iteration (`httpx.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", params={"maxResults": 10}, headers={"Authorization": f"Bearer {token}"})`, return `[]` if the `"messages"` key is absent or empty). If every iteration returns nothing new within the timeout, `raise TimeoutError("no matching email found")`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/automation/test_gmail_mfa.py -v`
Expected: PASS (the two tests above).

- [ ] **Step 5: Write the failing test for filtering, parsing, and not re-returning a consumed code**

```python
def test_extracts_code_from_matching_message_and_ignores_others(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory)
    responses = iter([
        _FakeResponse({"messages": [{"id": "m1"}, {"id": "m2"}]}),
    ])
    monkeypatch.setattr(httpx, "get", lambda url, **k: (
        next(responses) if "messages?" in url or url.endswith("/messages")
        else _message_fixture(url, headers_only="metadata" in k.get("params", {}).get("format", ""))
    ))
    # m1: From a different sender -> filtered out. m2: matches, body has code 255576.
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory)
    assert provider() == "255576"

def test_does_not_return_the_same_message_twice_on_retry(db_session_factory, monkeypatch):
    # same matching message present both times; first call consumes it,
    # second call (simulating LoginTool's retry) must time out rather
    # than return "255576" again, since no NEWER message exists.
    ...
```

Build the `_FakeResponse`/`_message_fixture` test helpers around the real Gmail API response shapes: `messages.list` → `{"messages": [{"id": ..., "threadId": ...}]}`; `messages.get?format=metadata` → `{"payload": {"headers": [{"name": "From", "value": ...}, {"name": "Subject", "value": ...}]}}`; `messages.get?format=full` → `{"internalDate": "<epoch ms str>", "payload": {"mimeType": "text/plain", "body": {"data": "<base64url>"}}}` (flat, non-multipart — matches DealerCenter's simple transactional email).

- [ ] **Step 6: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/automation/test_gmail_mfa.py -v`
Expected: FAIL on the two new tests.

- [ ] **Step 7: Implement filtering, body parsing, and consumed-id tracking**

For each listed message id (newest-first, as Gmail returns them): fetch `format=metadata&metadataHeaders=From&metadataHeaders=Subject`; skip if `From`/`Subject` headers don't match `GMAIL_SENDER`/`GMAIL_SUBJECT`, or if `internalDate` isn't after this `__call__`'s own start time, or if the id is in `self._consumed_ids` (instance-level `set[str]`, initialized empty in `__init__`). On the first match: fetch `format=full`, walk `payload`/`payload["parts"]` for the first part with `mimeType == "text/plain"`, base64url-decode `body["data"]`, run `MFA_CODE_RE.search(...)`; if no match, treat as not-a-match and continue to the next candidate (malformed email, don't crash). On success: add the id to `self._consumed_ids`, return the matched group.

- [ ] **Step 8: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/automation/test_gmail_mfa.py -v`
Expected: PASS, full file.

- [ ] **Step 9: Write the failing test for token refresh (expired + compare-and-swap)**

```python
def test_refreshes_expired_token_before_calling_gmail(db_session_factory, monkeypatch):
    _seed_connection(db_session_factory, token_expires_at=datetime(2020, 1, 1))  # long expired
    refreshed = {}
    monkeypatch.setattr(GoogleOAuth2, "refresh_token", lambda self, rt: refreshed.setdefault("called", rt) or _fake_oauth2_token())
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _FakeResponse({"messages": []}))
    provider = GmailMfaCodeProvider(emit=lambda p: None, session_factory=db_session_factory,
                                     poll_timeout_seconds=0.1, poll_interval_seconds=0.05)
    with pytest.raises(TimeoutError):
        provider()
    assert refreshed["called"] == "rt-1"  # the seeded refresh_token

def test_refresh_does_not_clobber_a_concurrently_refreshed_token(db_session_factory, monkeypatch):
    # seed with an expired token; before this provider persists its own
    # refresh, simulate a concurrent writer changing access_token in the
    # DB row; assert the provider's write is skipped (CAS miss) rather
    # than overwriting the concurrent value.
    ...
```

- [ ] **Step 10: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/automation/test_gmail_mfa.py -v`
Expected: FAIL on the two new tests.

- [ ] **Step 11: Implement refresh-before-use with compare-and-swap persistence**

Before polling: if `token_expires_at <= now`, read the row's current `access_token` value (`before_token`), call `GoogleOAuth2(client_id, client_secret, scopes=["https://www.googleapis.com/auth/gmail.readonly"]).refresh_token(row.refresh_token)` (sync call — httpx-oauth's methods are async; wrap with `asyncio.run(...)`, consistent with there being no existing sync/async bridge precedent in this codebase for httpx-oauth — note this in a code comment), then re-fetch the row and persist the new `access_token`/`expires_at` only if its `access_token` still equals `before_token` (otherwise skip — someone else already refreshed it, use whatever is there now).

- [ ] **Step 12: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/automation/test_gmail_mfa.py -v`
Expected: PASS, full file.

- [ ] **Step 13: Commit**

```bash
git add backend/dealercenter_agent/automation/gmail_mfa.py backend/tests/automation/test_gmail_mfa.py
git commit -m "feat: add GmailMfaCodeProvider — polls connected Gmail inbox for DealerCenter MFA codes"
```

---

### Task 4: `gmail_integration` router (OAuth connect/disconnect/test + DealerCenter credentials)

**Files:**
- Create: `backend/dealercenter_agent/web/gmail_integration.py`
- Modify: `backend/dealercenter_agent/web/app.py` (mount the router, same line pattern as `organizations_router`)
- Test: `backend/tests/web/test_gmail_integration_router.py`

**Interfaces:**
- Consumes: `GmailMfaConnection`, `DealerCenterCredentials` (Task 1); `GMAIL_SENDER`/`GMAIL_SUBJECT`/`MFA_CODE_RE` (Task 3, reused by `/test`); `require_superadmin` (`auth/backend.py`).
- Produces: `router` (FastAPI `APIRouter`), mounted at no prefix (routes below are fully-qualified paths, matching `organizations.py`'s style of putting the full path in each `@router.get(...)`):
  - `GET /integrations/gmail/status` → `{"connected": bool, "email": str | None, "connected_at": str | None}`
  - `GET /integrations/gmail/connect` → 307 redirect to Google's consent URL
  - `GET /integrations/gmail/callback?code=...&state=...` → exchanges code, upserts the row, 307 redirect to `/app-relay/integrations.html`
  - `POST /integrations/gmail/disconnect` → 204
  - `POST /integrations/gmail/test` → `{"profile_email": str, "latest_match": {"received_at": str, "code": str} | None}`
  - `GET /integrations/dealercenter-credentials/status` → `{"configured": bool, "username": str | None, "updated_at": str | None}`
  - `POST /integrations/dealercenter-credentials` (body `{"username": str, "password": str}`) → `{"username": str, "updated_at": str}` (never echoes password)

- [ ] **Step 1: Write the failing tests for the DealerCenter-credentials endpoints (simplest — no OAuth involved)**

```python
def test_status_reports_not_configured_when_no_row_exists(client):
    resp = client.get("/integrations/dealercenter-credentials/status")
    assert resp.json() == {"configured": False, "username": None, "updated_at": None}

def test_post_creates_row_and_status_reflects_it(client):
    resp = client.post("/integrations/dealercenter-credentials", json={"username": "dc-user", "password": "dc-pass"})
    assert resp.status_code == 200
    assert resp.json()["username"] == "dc-user"
    assert "password" not in resp.json()
    status = client.get("/integrations/dealercenter-credentials/status").json()
    assert status == {"configured": True, "username": "dc-user", "updated_at": status["updated_at"]}

def test_post_requires_superadmin(client_as_admin):
    resp = client_as_admin.post("/integrations/dealercenter-credentials", json={"username": "x", "password": "y"})
    assert resp.status_code == 403
```

Follow `test_organizations_router.py`'s exact fixture shape: an in-memory sqlite `db_session`/`_SESSION_FACTORY` monkeypatch, a `FastAPI()` app with just this router mounted, `app.dependency_overrides[current_active_user] = lambda: <fake user>` for the superadmin-vs-admin cases.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_integration_router.py -v`
Expected: FAIL — module doesn't exist.

- [ ] **Step 3: Implement the DealerCenter-credentials endpoints**

Mirror `organizations.py`'s structure exactly (module-level `_SESSION_FACTORY`, `with _SESSION_FACTORY() as session`, `session.query(DealerCenterCredentials).first()`, update-in-place-or-create). POST upserts the singleton row (update if one exists, else create); response model never includes `password`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_integration_router.py -v`
Expected: PASS (the three tests above).

- [ ] **Step 5: Write the failing tests for Gmail status/disconnect (no live OAuth call needed)**

```python
def test_gmail_status_reports_not_connected(client):
    assert client.get("/integrations/gmail/status").json() == {"connected": False, "email": None, "connected_at": None}

def test_gmail_status_reports_connected(client, db_session):
    db_session.add(GmailMfaConnection(connected_email="software@aviaralabs.com", access_token="a", refresh_token="r", token_expires_at=datetime(2030, 1, 1)))
    db_session.commit()
    status = client.get("/integrations/gmail/status").json()
    assert status["connected"] is True
    assert status["email"] == "software@aviaralabs.com"

def test_disconnect_deletes_the_row_even_if_google_revoke_fails(client, db_session, monkeypatch):
    db_session.add(GmailMfaConnection(connected_email="x", access_token="a", refresh_token="r", token_expires_at=datetime(2030, 1, 1)))
    db_session.commit()
    monkeypatch.setattr(GoogleOAuth2, "revoke_token", lambda self, token, token_type_hint=None: (_ for _ in ()).throw(Exception("boom")))
    resp = client.post("/integrations/gmail/disconnect")
    assert resp.status_code == 204
    assert client.get("/integrations/gmail/status").json()["connected"] is False
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_integration_router.py -v`
Expected: FAIL on the three new tests.

- [ ] **Step 7: Implement `/integrations/gmail/status` and `/integrations/gmail/disconnect`**

`revoke_token` call wrapped in `try/except Exception: pass` per the design's explicit call-out — deletion of the row always proceeds.

- [ ] **Step 8: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_integration_router.py -v`
Expected: PASS.

- [ ] **Step 9: Write the failing tests for connect/callback/test (mock `GoogleOAuth2` and `httpx`)**

```python
def test_connect_redirects_to_google_consent_url(client, monkeypatch):
    monkeypatch.setattr(GoogleOAuth2, "get_authorization_url", lambda self, redirect_uri, state=None, scope=None, extras_params=None: "https://accounts.google.com/o/oauth2/auth?fake=1")
    resp = client.get("/integrations/gmail/connect", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "https://accounts.google.com/o/oauth2/auth?fake=1"

def test_callback_exchanges_code_and_stores_connection(client, db_session, monkeypatch):
    monkeypatch.setattr(GoogleOAuth2, "get_access_token", lambda self, code, redirect_uri: _fake_oauth2_token())
    monkeypatch.setattr(httpx, "get", lambda url, headers=None, **k: _FakeResponse({"emailAddress": "software@aviaralabs.com"}))
    resp = client.get("/integrations/gmail/callback?code=abc", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/app-relay/integrations.html"
    assert db_session.query(GmailMfaConnection).count() == 1

def test_test_endpoint_reports_profile_and_latest_match(client, db_session, monkeypatch):
    db_session.add(GmailMfaConnection(connected_email="software@aviaralabs.com", access_token="a", refresh_token="r", token_expires_at=datetime(2030, 1, 1)))
    db_session.commit()
    monkeypatch.setattr(httpx, "get", _fake_gmail_responses_with_one_match)
    resp = client.post("/integrations/gmail/test").json()
    assert resp["profile_email"] == "software@aviaralabs.com"
    assert resp["latest_match"]["code"] == "255576"
```

- [ ] **Step 10: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_integration_router.py -v`
Expected: FAIL on the three new tests.

- [ ] **Step 11: Implement `/connect`, `/callback`, and `/test`**

`/connect`: build `GoogleOAuth2(cfg.google_client_id, cfg.google_client_secret, scopes=["https://www.googleapis.com/auth/gmail.readonly"])`, call `get_authorization_url(redirect_uri=<this server's own /integrations/gmail/callback URL>, extras_params={"access_type": "offline", "prompt": "consent"})`, `RedirectResponse` to it. `/callback`: `get_access_token(code, redirect_uri=<same URL>)`, call Gmail's `users.getProfile` via plain `httpx.get` to learn `connected_email`, upsert the `GmailMfaConnection` row (delete-then-create or update-in-place — either is fine, it's a singleton), `RedirectResponse("/app-relay/integrations.html")`. `/test`: call `users.getProfile` for `profile_email`; reuse `GmailMfaCodeProvider`'s own `_list_recent_message_ids`/filter/parse helpers (import them from `automation/gmail_mfa.py` rather than reimplementing — exactly why Task 3 exposed them as reusable) with a short bounded attempt (no multi-second poll loop needed here — one pass over currently-listed messages is enough for a manual "test" click), returning `None` for `latest_match` if nothing matches instead of raising.

- [ ] **Step 12: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_integration_router.py -v`
Expected: PASS, full file.

- [ ] **Step 13: Mount the router in `app.py`**

Add `from .gmail_integration import router as gmail_integration_router` and `app.include_router(gmail_integration_router)`, same line pattern as `organizations_router`.

- [ ] **Step 14: Run the full backend suite**

Run: `cd backend && venv/bin/python -m pytest -q`
Expected: PASS, no regressions.

- [ ] **Step 15: Commit**

```bash
git add backend/dealercenter_agent/web/gmail_integration.py backend/dealercenter_agent/web/app.py backend/tests/web/test_gmail_integration_router.py
git commit -m "feat: add Gmail connect/disconnect/test and DealerCenter-credentials endpoints"
```

---

### Task 5: Wire the provider into the live flow and the headless queue

**Files:**
- Modify: `backend/dealercenter_agent/web/runner.py` (new `GmailThenManualMfaProvider`, swap what's passed to `LoginTool`, swap `os.environ` reads)
- Modify: `backend/dealercenter_agent/workflow/jobs.py` (replace `_no_human_mfa_provider`, swap `os.environ` reads)
- Test: `backend/tests/web/test_gmail_then_manual_mfa_provider.py`
- Test: modify `backend/tests/workflow/test_jobs.py` (the existing headless-MFA-failure test now expects the Gmail-timeout reason instead of "no human available")

**Interfaces:**
- Consumes: `GmailMfaCodeProvider` (Task 3), `MfaWaiter` (existing, unchanged), `get_dealercenter_credentials` (Task 2).
- Produces: `GmailThenManualMfaProvider` in `runner.py` — `Callable[[], str]`, constructor `(emit: EventSink, manual_waiter: MfaWaiter)`.

- [ ] **Step 1: Write the failing tests for `GmailThenManualMfaProvider`**

```python
def test_emits_checking_gmail_before_attempting_gmail():
    events = []
    gmail = lambda: "123456"  # stand-in callable, monkeypatched in via dependency injection below
    ...

def test_falls_back_to_manual_waiter_on_gmail_timeout(monkeypatch):
    events = []
    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: (lambda: (_ for _ in ()).throw(TimeoutError())))
    manual = MfaWaiter(emit=events.append)
    manual.submit_code("654321")
    provider = runner.GmailThenManualMfaProvider(emit=events.append, manual_waiter=manual)
    assert provider() == "654321"
    assert {"type": "mfa_checking_gmail"} in events

def test_returns_gmail_code_directly_when_it_succeeds(monkeypatch):
    monkeypatch.setattr(runner, "GmailMfaCodeProvider", lambda emit, **k: (lambda: "111222"))
    manual = MfaWaiter(emit=lambda p: None)
    provider = runner.GmailThenManualMfaProvider(emit=lambda p: None, manual_waiter=manual)
    assert provider() == "111222"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_then_manual_mfa_provider.py -v`
Expected: FAIL — class doesn't exist.

- [ ] **Step 3: Implement `GmailThenManualMfaProvider` in `runner.py`**

Exact shape from the design doc: `__call__` emits `{"type": "mfa_checking_gmail"}`, tries `self._gmail()` (a `GmailMfaCodeProvider` instance built in `__init__`), falls back to `self._manual()` on `TimeoutError`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && venv/bin/python -m pytest tests/web/test_gmail_then_manual_mfa_provider.py -v`
Expected: PASS.

- [ ] **Step 5: Wire it into `run_pipeline`/`run_inspector_session`/`run_login_refresh_session` and swap credential reads**

In each of the three functions in `runner.py` that currently build a bare `MfaWaiter` and pass it as `mfa_code_provider`, wrap it: construct the `MfaWaiter` as before, then pass `GmailThenManualMfaProvider(emit=emit, manual_waiter=mfa_waiter)` to `LoginTool().run(...)` instead of the bare waiter. **Note:** `MfaWaiter` is still what `app.py`'s WebSocket handler calls `.submit_code()` on, and is still what's stored on `RunState.mfa_waiter` — only the object handed to `LoginTool` changes. Also replace `os.environ["DEALER_CENTER_USERNAME"]`/`PASSWORD` in `_login()` with `get_dealercenter_credentials()`.

- [ ] **Step 6: Replace the headless queue's MFA provider**

In `workflow/jobs.py`, delete `_no_human_mfa_provider` and pass `GmailMfaCodeProvider(emit=<existing emit/no-op>)` directly as `mfa_code_provider` to `LoginTool().run(...)`. Replace its `os.environ[...]` reads with `get_dealercenter_credentials()` too.

- [ ] **Step 7: Update the existing headless MFA test**

`tests/workflow/test_jobs.py` almost certainly has a test asserting the old `"no human available in headless mode"` reason — update its expected reason to match `GmailMfaCodeProvider`'s `TimeoutError` message (e.g. `"Gmail not connected"` when no connection row exists in that test's fixture, which is the realistic default for a test DB).

- [ ] **Step 8: Run the full backend suite**

Run: `cd backend && venv/bin/python -m pytest -q`
Expected: PASS, no regressions.

- [ ] **Step 9: Commit**

```bash
git add backend/dealercenter_agent/web/runner.py backend/dealercenter_agent/workflow/jobs.py backend/tests/web/test_gmail_then_manual_mfa_provider.py backend/tests/workflow/test_jobs.py
git commit -m "feat: try Gmail first for MFA codes, falling back to manual live / failing clearly headless"
```

---

### Task 6: Frontend — Integrations page + live MFA-checking state

**Files:**
- Create: `backend/dealercenter_agent/web/static/integrations.html`
- Modify: `backend/dealercenter_agent/web/app.py` (serve the new static page + route, same pattern as `/app-relay/invoices.html`)
- Modify: `backend/dealercenter_agent/web/static/index.html` (handle `mfa_checking_gmail`, add sidebar link)
- Modify: `backend/dealercenter_agent/web/static/invoices.html`, `schedulers.html`, `workflow_runs.html` (add the same sidebar link, matching how every existing page repeats the same sidebar block)

**Interfaces:**
- Consumes: all `/integrations/gmail/*` and `/integrations/dealercenter-credentials/*` endpoints (Task 4); the existing `mfa_checking_gmail` WebSocket message type (Task 5 emits it; this task is the first thing that reads it).

- [ ] **Step 1: Add the `/app-relay/integrations.html` route in `app.py`**

Same one-line pattern as `invoices_page()`: `_no_cache_file(STATIC_DIR / "integrations.html", "text/html")`.

- [ ] **Step 2: Build `integrations.html`**

Copy `invoices.html`'s shell (sidebar, `requireAuth()`, `auth.js` script tag) and replace its body with two cards:
  - **Gmail connection**: on load, `authFetch('/integrations/gmail/status')`; render "Connected as `<email>` since `<connected_at>`" or "Not connected". Buttons: Connect (`window.location.href = '/integrations/gmail/connect'` — a real navigation, since this has to hit Google's consent screen, not a fetch), Disconnect (`authFetch(..., {method: 'POST'})` then re-render), Test Connection (`authFetch('/integrations/gmail/test', {method: 'POST'})`, render `profile_email` and, if `latest_match` is present, its `received_at` and `code`; otherwise "no matching email found").
  - **DealerCenter credentials**: on load, `authFetch('/integrations/dealercenter-credentials/status')`; render current username or "using .env fallback". A small form (username + password inputs, Save button) posting to `/integrations/dealercenter-credentials`.
  - A 403 response from any status call (non-superadmin) replaces the whole body with a plain "Superadmin access required" message — no separate role-check endpoint needed, matches the design's call on this.

- [ ] **Step 3: Add the sidebar link to all five pages**

`<a href="/app-relay/integrations.html" class="sc-sidebar-link">...Integrations</a>`, numbered after the existing four (`<span class="num">5</span>`), inserted identically into `index.html`, `invoices.html`, `schedulers.html`, `workflow_runs.html`, and `integrations.html` itself (marked `active` there) — matching how the existing four links are already duplicated verbatim across every page.

- [ ] **Step 4: Handle `mfa_checking_gmail` in `index.html`'s `wireSocket`**

In the `ws.onmessage` handler, add an `else if (msg.type === 'mfa_checking_gmail')` branch before the existing `mfa_required` branch: show the `mfa-box` container with a "Checking Gmail for your code…" message and no input field (reuse the container, swap its inner content, matching the design's call to reuse rather than add a new container). The existing `mfa_required` branch then swaps that same container's content to today's 6-digit input — no change to that branch's own logic.

- [ ] **Step 5: Manually verify in the browser**

Start the dev server (`uvicorn dealercenter_agent.web.app:app --reload`), log in as a superadmin, navigate to `/app-relay/integrations.html`, confirm both cards render their "not connected"/"not configured" states without errors (no real Google OAuth round-trip needed for this check — that part is exercised live once Task 4's endpoints are deployed and a real connect is attempted).

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/web/app.py backend/dealercenter_agent/web/static/integrations.html backend/dealercenter_agent/web/static/index.html backend/dealercenter_agent/web/static/invoices.html backend/dealercenter_agent/web/static/schedulers.html backend/dealercenter_agent/web/static/workflow_runs.html
git commit -m "feat: add Integrations page (Gmail connect/test, DealerCenter credentials) and live mfa_checking_gmail state"
```

---

## Self-Review Notes

- **Spec coverage:** every "Decided design" section in the spec maps to a task — data model → Task 1, OAuth router + DealerCenter-credentials routes → Task 4, `GmailMfaCodeProvider` → Task 3, live/headless composition → Task 5, UI → Task 6, the credentials-fallback helper → Task 2.
- **Review Focus coverage:** not-connected-fails-fast (Task 3 Step 1/3), retried-code-not-reused (Task 3 Step 5/7), expired-token-refresh (Task 3 Step 9/11), concurrent-refresh-race (Task 3 Step 9/11), no-DB-row-env-fallback (Task 2, all steps) — all five have an owning task and test.
- **Proportion:** this plan is long because six tasks each carry their own test-first cycle across a genuinely new integration surface (OAuth, a new polling provider, two new tables, a new page); no task's steps repeat another's code wholesale.
