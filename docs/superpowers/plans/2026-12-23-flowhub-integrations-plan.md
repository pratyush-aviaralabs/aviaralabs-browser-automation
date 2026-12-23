# Flowhub / Generic Integrations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an org connect its own Flowhub credentials, trigger a login-and-navigate-to-Analytics run in an isolated per-org browser container, and have the result delivered to that org's own outbound webhook — on a schema generic enough that the next browser-automation integration reuses the same tables and plumbing.

**Architecture:** Five new tables (`Integration`, `IntegrationCredential`, `OutboundWebhook`, `IntegrationRun`, `IntegrationRunStep`) keyed through `Integration.tenant_id`; a new `FlowhubLoginTool` against the existing `Tool`/`BrowserDriver` contract; a new RQ queue/worker per org, deterministically named from `tenant_id`; a generic outbound-webhook-delivery module with optional HMAC signing; new `require_admin_or_above`, tenant-scoped API endpoints; a self-serve Flowhub tile on the existing Integrations page.

**Tech Stack:** FastAPI, SQLAlchemy + Alembic, Postgres, RQ + Redis, Playwright (via the existing `BrowserDriver` abstraction), `cryptography`'s `Fernet`, httpx, React + Vite (existing `IntegrationsPage.tsx`).

**Spec:** [docs/superpowers/specs/2026-12-23-flowhub-integrations-design.md](../specs/2026-12-23-flowhub-integrations-design.md)

## Global Constraints

- All new tables use SQLAlchemy `Mapped[...]`/`mapped_column` style matching `backend/dealercenter_agent/db/models.py`'s existing models, not a new ORM style.
- Credentials and webhook signing secrets are never stored in plaintext; encrypt with `Fernet`, key from a new required env var `INTEGRATION_CREDENTIAL_KEY` — never log or return a decrypted value through any API response.
- New endpoints use `require_admin_or_above` (not `require_superadmin`) and always scope by `current_user.tenant_id` — no org-picker, no cross-tenant access path.
- Flowhub containers share the existing database/schema (no per-org Postgres schema) — isolation is `tenant_id`-filtered rows, not physical schema separation. The per-org Docker container exists for browser/process isolation only.
- The per-org RQ queue name is derived deterministically as `f"flowhub_run_{tenant_id}"` — never stored, never looked up from a table.
- Session persistence reuses the existing `AuthSession(tenant_id, storage_state_json)` table — no new bind-mounted-file session mechanism.
- `session_lock.py`'s `LOCK_KEY` must stay the same literal default (`"dealercenter_agent:active_dealercenter_session"`) when `SESSION_LOCK_KEY` is unset, so DealerCenter's existing container is unaffected.
- Outbound webhook delivery is fire-once, no retry — matches `ingestion/callback.py`'s existing `notify_dealercenter_result` convention.
- No MFA handling in `FlowhubLoginTool` (confirmed not needed for the real target app).
- Flowhub run triggering is on-demand only in this plan — no `Scheduler` integration.

## Review Focus

- **Connecting Flowhub twice for the same org.** `Integration` has a unique constraint on `(tenant_id, integration_type)` — a second `POST` must update the existing row (upsert), not raise an integrity error or create a duplicate. Covered in Task 5.
- **Cross-tenant access through the new endpoints.** An admin from tenant A must never read or modify tenant B's `IntegrationCredential`, `OutboundWebhook`, or `IntegrationRun` rows, even by guessing an ID. Covered in Task 5 (every query filters by `Integration.tenant_id == actor.tenant_id`, confirmed by a test using two tenants).
- **No webhook configured when a run finishes.** Delivery must no-op cleanly (mirroring `notify_dealercenter_result`'s `if not invoice.callback_url: return`), not raise and crash the worker. Covered in Task 4.
- **Reusing a saved session vs. a fresh login.** `FlowhubLoginTool` must handle both an `AuthSession` with a still-valid saved state and one with none/expired state — not just the fresh-login path. Covered in Task 3.
- **Encryption key missing or invalid at process start.** `CryptoConfig`/the Fernet wrapper must fail loudly and immediately (not silently produce garbage ciphertext or crash deep inside a request handler). Covered in Task 2.

---

## File Structure

- **`backend/dealercenter_agent/db/models.py`** — add `Integration`, `IntegrationCredential`, `OutboundWebhook`, `IntegrationRun`, `IntegrationRunStep`.
- **`backend/alembic/versions/<new_revision>_add_integration_tables.py`** — migration for the above, chained after `f1a2b3c4d5e6` (the current head).
- **`backend/dealercenter_agent/utils/crypto.py`** — `encrypt_secret`/`decrypt_secret` helpers over `Fernet`, plus `CryptoConfig`.
- **`backend/dealercenter_agent/tools/flowhub_login_tool.py`** — `FlowhubLoginTool(Tool)`.
- **`backend/tests/tools/test_flowhub_login_tool.py`** — its tests (new fixtures added to `backend/tests/tools/conftest.py` and/or `backend/tests/fakes.py` as needed).
- **`backend/dealercenter_agent/integrations/__init__.py`** — new package, parallel to `workflow/`.
- **`backend/dealercenter_agent/integrations/webhook_delivery.py`** — `deliver_webhook_result(run, webhook)`.
- **`backend/dealercenter_agent/integrations/jobs.py`** — `process_integration_run(integration_run_id)`, the RQ job body.
- **`backend/dealercenter_agent/web/integrations_flowhub.py`** — new router: credentials, webhook config, trigger-run, list-runs endpoints.
- **`backend/dealercenter_agent/web/app.py`** — `app.include_router(integrations_flowhub_router)`.
- **`backend/dealercenter_agent/queue/connection.py`** — add `get_flowhub_run_queue(tenant_id: int) -> Queue`.
- **`backend/dealercenter_agent/queue/session_lock.py`** — make `LOCK_KEY` env-overridable.
- **`backend/scripts/run_integration_worker.py`** — new worker entrypoint, parallel to `run_workflow_worker.py`.
- **`frontend/src/pages/IntegrationsPage.tsx`** — replace the disabled Flowhub placeholder with a real `IntegrationTile`; split the page gate so the Flowhub section renders for any authenticated admin, not just superadmins.
- **`frontend/src/pages/IntegrationsPage.test.tsx`** — new/updated tests for the above.

---

### Task 1: Integration tables and migration

**Files:**
- Modify: `backend/dealercenter_agent/db/models.py`
- Create: `backend/alembic/versions/<new_revision>_add_integration_tables.py`
- Test: `backend/tests/db/test_integration_models.py`

**Interfaces:**
- Produces: `Integration` (`id`, `tenant_id` FK not null, `integration_type: str`, `display_name: str`, `status: str`, `created_at`, `updated_at`; unique on `(tenant_id, integration_type)`), `IntegrationCredential` (`id`, `integration_id` FK not null unique, `username: str`, `encrypted_password: str`, `updated_at`, `updated_by_user_id` FK nullable), `OutboundWebhook` (`id`, `integration_id` FK not null unique, `url: str`, `encrypted_signing_secret: str | None`, `is_active: bool`, `created_at`, `updated_at`), `IntegrationRun` (`id`, `integration_id` FK not null, `status: str`, `started_at`, `finished_at: datetime | None`, `failure_reason: str | None`, `webhook_delivered: bool`, `webhook_response_status: int | None`), `IntegrationRunStep` (`id`, `integration_run_id` FK not null, `step_order: int`, `tool_name: str`, `status: str`, `output_json: dict`, `duration_ms: int | None`, `started_at`, `finished_at: datetime | None`).

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/db/test_integration_models.py
from dealercenter_agent.db.models import Integration, IntegrationCredential, IntegrationRun, IntegrationRunStep, OutboundWebhook, Tenant

def test_integration_and_children_persist_and_relate(db_session):
    tenant = Tenant(name="Acme")
    db_session.add(tenant)
    db_session.flush()

    integration = Integration(tenant_id=tenant.id, integration_type="flowhub", display_name="Flowhub", status="connected")
    db_session.add(integration)
    db_session.flush()

    cred = IntegrationCredential(integration_id=integration.id, username="u@acme.com", encrypted_password="ciphertext")
    webhook = OutboundWebhook(integration_id=integration.id, url="https://acme.example/hook", is_active=True)
    db_session.add_all([cred, webhook])
    db_session.flush()

    run = IntegrationRun(integration_id=integration.id, status="running")
    db_session.add(run)
    db_session.flush()

    step = IntegrationRunStep(integration_run_id=run.id, step_order=1, tool_name="FlowhubLoginTool", status="success", output_json={})
    db_session.add(step)
    db_session.commit()

    assert db_session.get(IntegrationCredential, cred.id).integration_id == integration.id
    assert db_session.get(IntegrationRunStep, step.id).integration_run_id == run.id
```

Use whatever `db_session` fixture `backend/tests/db/` or `backend/tests/conftest.py` already provides for other model tests (same in-memory/test-DB setup `test_users_router.py` etc. rely on) — follow that existing fixture, don't invent a new one.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest backend/tests/db/test_integration_models.py -v`
Expected: FAIL — `ImportError: cannot import name 'Integration'` (the models don't exist yet).

- [ ] **Step 3: Add the five models to `models.py`**

Follow the existing file's style exactly: `Mapped[...]`/`mapped_column`, `_utcnow` default for timestamp columns (reuse the module's existing `_utcnow` helper), `ForeignKey("tenants.id")`/`ForeignKey("users.id")` as other models do. Add a `UniqueConstraint("tenant_id", "integration_type", name="uq_integration_tenant_type")` via `__table_args__` on `Integration`, and `unique=True` on the FK columns of `IntegrationCredential.integration_id` and `OutboundWebhook.integration_id`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest backend/tests/db/test_integration_models.py -v`
Expected: PASS

- [ ] **Step 5: Generate and hand-verify the Alembic migration**

Run: `cd backend && alembic revision --autogenerate -m "add integration tables"`, then check its `down_revision` resolves to `'f1a2b3c4d5e6'` (today's head) and that it only adds the five new tables — no unrelated diffs.

- [ ] **Step 6: Run the migration against the test/dev database**

Run: `cd backend && alembic upgrade head`
Expected: migration applies cleanly with no errors.

- [ ] **Step 7: Commit**

```bash
git add backend/dealercenter_agent/db/models.py backend/alembic/versions/*_add_integration_tables.py backend/tests/db/test_integration_models.py
git commit -m "feat: add Integration/IntegrationCredential/OutboundWebhook/IntegrationRun tables"
```

---

### Task 2: Credential/secret encryption helper

**Files:**
- Create: `backend/dealercenter_agent/utils/crypto.py`
- Test: `backend/tests/utils/test_crypto.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `CryptoConfig` (pydantic `BaseSettings`, no `env_prefix`, reading `INTEGRATION_CREDENTIAL_KEY` from `.env` exactly like `AuthConfig` reads `AUTH_JWT_SECRET` via `model_config`), `encrypt_secret(plaintext: str) -> str`, `decrypt_secret(ciphertext: str) -> str`. Later tasks call these two functions directly; they build their own `Fernet` instance from `CryptoConfig().integration_credential_key` lazily, same lazy-construction style as `queue/connection.py`'s module-level `Redis`/`Queue` singletons.

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/utils/test_crypto.py
import pytest
from dealercenter_agent.utils.crypto import encrypt_secret, decrypt_secret

def test_encrypt_then_decrypt_round_trips(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("INTEGRATION_CREDENTIAL_KEY", Fernet.generate_key().decode())
    ciphertext = encrypt_secret("hunter2")
    assert ciphertext != "hunter2"
    assert decrypt_secret(ciphertext) == "hunter2"

def test_missing_key_raises_immediately(monkeypatch):
    monkeypatch.delenv("INTEGRATION_CREDENTIAL_KEY", raising=False)
    with pytest.raises(ValueError, match="INTEGRATION_CREDENTIAL_KEY"):
        encrypt_secret("hunter2")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest backend/tests/utils/test_crypto.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'dealercenter_agent.utils.crypto'`

- [ ] **Step 3: Implement `CryptoConfig`, `encrypt_secret`, `decrypt_secret` in `utils/crypto.py`**

`CryptoConfig` follows `config.py`'s `_ENV_FILE` pattern (`Path(__file__).resolve().parents[2] / ".env"` — one level deeper than `config.py` since this lives in `utils/`, so `parents[3]`) with one required field `integration_credential_key: str` and no default. `encrypt_secret`/`decrypt_secret` construct `CryptoConfig()` and `Fernet(key.encode())` on each call (simple, no premature caching) — if `CryptoConfig()` raises (missing/invalid key), let that pydantic `ValidationError` propagate; wrap it in a plain `ValueError` whose message contains `"INTEGRATION_CREDENTIAL_KEY"` so callers get a clear, specific error rather than a generic pydantic trace.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest backend/tests/utils/test_crypto.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/utils/crypto.py backend/tests/utils/test_crypto.py
git commit -m "feat: add Fernet-based credential/secret encryption helper"
```

---

### Task 3: FlowhubLoginTool

**Files:**
- Create: `backend/dealercenter_agent/tools/flowhub_login_tool.py`
- Create: `backend/tests/tools/test_flowhub_login_tool.py`
- Modify: `backend/tests/tools/conftest.py` (new fixtures) or `backend/tests/fakes.py` if a new `FakeBrowserDriver` capability is needed.

**Interfaces:**
- Consumes: `Tool`, `ToolResult`, `ToolStatus`, `StepFailure` (`tools/base.py`), `BrowserDriver` (`automation/base.py`).
- Produces: `FlowhubLoginTool` with `name = "FlowhubLoginTool"` and `run(self, driver: BrowserDriver, *, username: str, password: str) -> ToolResult` — no `mfa_code_provider` parameter (confirmed not needed). `ToolResult.data["reused_session"]: bool` on success, matching `LoginTool`'s existing result shape so later tasks (and any future dashboard) can treat both tools' results uniformly.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/tools/test_flowhub_login_tool.py
import pytest
from dealercenter_agent.tools.base import StepFailure, ToolStatus
from dealercenter_agent.tools.flowhub_login_tool import (
    ANALYTICS_PAGE_MARKER_SELECTOR,
    BASE_URL,
    PASSWORD_SELECTOR,
    USERNAME_SELECTOR,
    FlowhubLoginTool,
)
from ..fakes import FakeBrowserDriver

def test_reuses_valid_saved_session(fake_flowhub_driver_already_logged_in):
    result = FlowhubLoginTool().run(fake_flowhub_driver_already_logged_in, username="u", password="p")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is True
    assert fake_flowhub_driver_already_logged_in.filled == {}

def test_fresh_login_fills_credentials_and_reaches_analytics(fake_flowhub_driver_needs_login):
    result = FlowhubLoginTool().run(fake_flowhub_driver_needs_login, username="u@acme.com", password="p")
    assert result.status == ToolStatus.SUCCESS
    assert result.data["reused_session"] is False
    assert fake_flowhub_driver_needs_login.filled[USERNAME_SELECTOR] == "u@acme.com"
    assert fake_flowhub_driver_needs_login.filled[PASSWORD_SELECTOR] == "p"

def test_raises_step_failure_when_analytics_page_never_appears(fake_flowhub_driver_login_fails):
    with pytest.raises(StepFailure) as exc:
        FlowhubLoginTool().run(fake_flowhub_driver_login_fails, username="u", password="wrong")
    assert exc.value.tool_name == "FlowhubLoginTool"
```

Add `fake_flowhub_driver_already_logged_in`, `fake_flowhub_driver_needs_login`, and `fake_flowhub_driver_login_fails` fixtures to `backend/tests/tools/conftest.py`, built the same way `fake_driver_already_logged_in`/`fake_driver_requires_mfa` already are (a `FakeBrowserDriver()` with `current_url_value` and `on_wait_visible` set to drive each scenario) — reuse `FakeBrowserDriver` from `backend/tests/fakes.py` unchanged; only add a `raises_wait_visible_timeout` style hook to it if `on_wait_visible` returning `False` doesn't already make `wait_visible` raise for the failure-path fixture (check `FakeBrowserDriver.wait_visible`'s current behavior first).

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest backend/tests/tools/test_flowhub_login_tool.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'dealercenter_agent.tools.flowhub_login_tool'`

- [ ] **Step 3: Implement `FlowhubLoginTool` in `tools/flowhub_login_tool.py`**

Module-level constants: `BASE_URL = "https://app.flowhub.com"`, `USERNAME_SELECTOR`, `PASSWORD_SELECTOR`, `SUBMIT_SELECTOR`, `ANALYTICS_PAGE_MARKER_SELECTOR` — placeholder CSS values (e.g. `"#email"`, `"#password"`, `"button[type='submit']"`, `"text=Default Reports"`) clearly named as constants to confirm against the real app before this ships, same as the design doc's "what's left to the builder" already calls out. `run()`: if `ANALYTICS_PAGE_MARKER_SELECTOR` is already visible (`driver.wait_visible` with a short timeout, mirroring `LoginTool`'s reused-session check), return `ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": True})` without touching any field. Otherwise `driver.goto(BASE_URL)`, `driver.fill(USERNAME_SELECTOR, username)`, `driver.fill(PASSWORD_SELECTOR, password)`, `driver.click(SUBMIT_SELECTOR)`, then `driver.wait_visible(ANALYTICS_PAGE_MARKER_SELECTOR, ...)` — on timeout, raise `StepFailure("FlowhubLoginTool", "did not reach the Analytics page after login")`; on success return `ToolResult(status=ToolStatus.SUCCESS, data={"reused_session": False})`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest backend/tests/tools/test_flowhub_login_tool.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/tools/flowhub_login_tool.py backend/tests/tools/test_flowhub_login_tool.py backend/tests/tools/conftest.py
git commit -m "feat: add FlowhubLoginTool"
```

---

### Task 4: Outbound webhook delivery

**Files:**
- Create: `backend/dealercenter_agent/integrations/__init__.py`
- Create: `backend/dealercenter_agent/integrations/webhook_delivery.py`
- Test: `backend/tests/integrations/test_webhook_delivery.py`

**Interfaces:**
- Consumes: `IntegrationRun`, `OutboundWebhook` (Task 1), `decrypt_secret` (Task 2).
- Produces: `deliver_webhook_result(run: IntegrationRun, webhook: OutboundWebhook | None) -> None` — mutates `run.webhook_delivered` and `run.webhook_response_status` in place (caller commits), matching `notify_dealercenter_result`'s "caller owns the session" convention; never raises.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/integrations/test_webhook_delivery.py
import hashlib, hmac, json
import httpx
import pytest
from dealercenter_agent.db.models import IntegrationRun, OutboundWebhook
from dealercenter_agent.integrations.webhook_delivery import deliver_webhook_result

def test_no_webhook_configured_is_a_clean_noop():
    run = IntegrationRun(integration_id=1, status="success")
    deliver_webhook_result(run, None)
    assert run.webhook_delivered is False
    assert run.webhook_response_status is None

def test_posts_payload_and_records_status(monkeypatch):
    captured = {}
    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers)
        return httpx.Response(200, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(id=7, integration_id=1, status="success")
    webhook = OutboundWebhook(integration_id=1, url="https://acme.example/hook", encrypted_signing_secret=None, is_active=True)
    deliver_webhook_result(run, webhook)

    assert run.webhook_delivered is True
    assert run.webhook_response_status == 200
    assert captured["url"] == "https://acme.example/hook"
    assert "X-Flowhub-Signature" not in (captured["headers"] or {})

def test_signs_payload_when_secret_configured(monkeypatch):
    from dealercenter_agent.utils.crypto import encrypt_secret
    from cryptography.fernet import Fernet
    monkeypatch.setenv("INTEGRATION_CREDENTIAL_KEY", Fernet.generate_key().decode())

    captured = {}
    def fake_post(url, json=None, headers=None, timeout=None):
        captured.update(json=json, headers=headers)
        return httpx.Response(200, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(id=7, integration_id=1, status="success")
    webhook = OutboundWebhook(
        integration_id=1, url="https://acme.example/hook",
        encrypted_signing_secret=encrypt_secret("s3cret"), is_active=True,
    )
    deliver_webhook_result(run, webhook)

    body = json.dumps(captured["json"], separators=(",", ":"), sort_keys=True).encode()
    expected = hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert captured["headers"]["X-Flowhub-Signature"] == expected

def test_failed_delivery_is_swallowed_not_raised(monkeypatch):
    def fake_post(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", fake_post)

    run = IntegrationRun(id=7, integration_id=1, status="success")
    webhook = OutboundWebhook(integration_id=1, url="https://dead.example/hook", is_active=True)
    deliver_webhook_result(run, webhook)  # must not raise
    assert run.webhook_delivered is False
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest backend/tests/integrations/test_webhook_delivery.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `deliver_webhook_result` in `integrations/webhook_delivery.py`**

Payload: `{"integration_type": ..., "run_id": run.id, "status": run.status, "started_at": ..., "finished_at": ..., "failure_reason": run.failure_reason}` (pull `integration_type` from `run.integration.integration_type` — caller must have the relationship loaded, or pass it in; follow whichever is simpler given Task 1's relationships). If `webhook is None or not webhook.is_active`: return immediately, `run.webhook_delivered` stays `False`. Build the JSON body with `json.dumps(payload, separators=(",", ":"), sort_keys=True)` so the signed bytes are deterministic. If `webhook.encrypted_signing_secret` is set, decrypt it and compute `hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()` into header `X-Flowhub-Signature`. `httpx.post(webhook.url, json=payload, headers=headers or None, timeout=5.0)` inside try/except exactly like `notify_dealercenter_result` — on success set `run.webhook_delivered = True`, `run.webhook_response_status = response.status_code`; on any exception, leave `webhook_delivered` `False` and swallow it (`# noqa: BLE001`, matching the existing convention's comment style).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest backend/tests/integrations/test_webhook_delivery.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/integrations/ backend/tests/integrations/test_webhook_delivery.py
git commit -m "feat: add outbound webhook delivery with optional HMAC signing"
```

---

### Task 5: Flowhub API endpoints

**Files:**
- Create: `backend/dealercenter_agent/web/integrations_flowhub.py`
- Modify: `backend/dealercenter_agent/web/app.py` (mount the new router)
- Test: `backend/tests/web/test_integrations_flowhub_router.py`

**Interfaces:**
- Consumes: `Integration`, `IntegrationCredential`, `OutboundWebhook`, `IntegrationRun` (Task 1); `encrypt_secret` (Task 2); `require_admin_or_above` (`auth/backend.py`); `get_session_factory`/`DBConfig` (`db/engine.py`, same `_SESSION_FACTORY = get_session_factory(DBConfig())` pattern `gmail_integration.py` uses).
- Produces (for Task 6 and the frontend): `GET /integrations/flowhub/status` (`{configured: bool, username?: str, webhook_configured: bool}`), `POST /integrations/flowhub/credentials` (`{username, password}` → upserts `Integration`+`IntegrationCredential` for `actor.tenant_id`), `POST /integrations/flowhub/webhook` (`{url, signing_secret?}` → upserts `OutboundWebhook`), `POST /integrations/flowhub/run` (`{}` → creates an `IntegrationRun`, enqueues onto `get_flowhub_run_queue(actor.tenant_id)` from Task 6, returns `{run_id}`), `GET /integrations/flowhub/runs` (list, newest first, scoped to `actor.tenant_id`).

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/web/test_integrations_flowhub_router.py
# Follow test_gmail_integration_router.py's and test_users_router.py's
# existing TestClient + DB-fixture setup exactly (same app import, same
# override pattern for current_active_user / require_admin_or_above).

def test_status_defaults_to_not_configured_for_fresh_tenant(client_as_admin):
    resp = client_as_admin.get("/integrations/flowhub/status")
    assert resp.status_code == 200
    assert resp.json() == {"configured": False, "webhook_configured": False}

def test_posting_credentials_twice_updates_not_duplicates(client_as_admin, db_session):
    client_as_admin.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p1"})
    client_as_admin.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p2"})
    from dealercenter_agent.db.models import Integration
    rows = db_session.query(Integration).filter_by(integration_type="flowhub").all()
    assert len(rows) == 1

def test_admin_cannot_see_another_tenants_flowhub_status(client_as_admin_tenant_a, client_as_admin_tenant_b):
    client_as_admin_tenant_b.post("/integrations/flowhub/credentials", json={"username": "b@acme.com", "password": "p"})
    resp = client_as_admin_tenant_a.get("/integrations/flowhub/status")
    assert resp.json()["configured"] is False

def test_run_endpoint_requires_configured_credentials(client_as_admin):
    resp = client_as_admin.post("/integrations/flowhub/run", json={})
    assert resp.status_code == 400
```

Build `client_as_admin`/`client_as_admin_tenant_a`/`client_as_admin_tenant_b` fixtures the same way existing router tests build an authenticated `TestClient` for a given tenant/role — follow `test_users_router.py`'s fixture setup for a non-superadmin admin user exactly, don't invent a new auth-override mechanism.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest backend/tests/web/test_integrations_flowhub_router.py -v`
Expected: FAIL — `404 Not Found` (router doesn't exist yet) or `ModuleNotFoundError`.

- [ ] **Step 3: Implement the router in `web/integrations_flowhub.py`, mount it in `app.py`**

Each endpoint depends on `actor: User = Depends(require_admin_or_above)` and opens `with _SESSION_FACTORY() as session:` exactly like `gmail_integration.py`'s handlers. A small `_get_or_create_flowhub_integration(session, tenant_id) -> Integration` helper (`select(Integration).where(Integration.tenant_id == tenant_id, Integration.integration_type == "flowhub")`, create if missing) backs both the credentials and webhook POST handlers — this is the upsert path Review Focus's duplicate-connect case tests. `POST /integrations/flowhub/credentials` calls `encrypt_secret(password)` before writing `IntegrationCredential.encrypted_password`. `POST /integrations/flowhub/run` 400s with a clear `detail` if the `Integration` has no `IntegrationCredential` row yet.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest backend/tests/web/test_integrations_flowhub_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/web/integrations_flowhub.py backend/dealercenter_agent/web/app.py backend/tests/web/test_integrations_flowhub_router.py
git commit -m "feat: add tenant-scoped Flowhub credentials/webhook/run endpoints"
```

---

### Task 6: Queue wiring, job, and worker entrypoint

**Files:**
- Modify: `backend/dealercenter_agent/queue/connection.py`
- Create: `backend/dealercenter_agent/integrations/jobs.py`
- Create: `backend/scripts/run_integration_worker.py`
- Modify: `backend/dealercenter_agent/web/integrations_flowhub.py` (wire the `/run` endpoint to actually enqueue, if Task 5 stubbed it)
- Test: `backend/tests/integrations/test_jobs.py`

**Interfaces:**
- Consumes: `get_redis_connection` (`queue/connection.py`), `Integration`/`IntegrationCredential`/`IntegrationRun`/`IntegrationRunStep`/`AuthSession` (Task 1), `decrypt_secret` (Task 2), `FlowhubLoginTool` (Task 3), `deliver_webhook_result` (Task 4), `create_playwright_driver` (`automation/playwright_driver.py`).
- Produces: `get_flowhub_run_queue(tenant_id: int) -> Queue` (`queue/connection.py`), `process_integration_run(integration_run_id: int) -> None` (`integrations/jobs.py`) — the RQ job body, enqueued by Task 5's `/run` endpoint and run by `run_integration_worker.py`.

- [ ] **Step 1: Write the failing test**

```python
# backend/tests/integrations/test_jobs.py
def test_queue_name_is_deterministic_per_tenant():
    from dealercenter_agent.queue.connection import get_flowhub_run_queue
    assert get_flowhub_run_queue(42).name == "flowhub_run_42"
    assert get_flowhub_run_queue(42) is get_flowhub_run_queue(42)  # cached, not rebuilt per call

def test_process_integration_run_success_path(monkeypatch, db_session):
    # Arrange an Integration + IntegrationCredential + IntegrationRun row,
    # monkeypatch create_playwright_driver to yield a FakeBrowserDriver
    # already past login (reuse Task 3's fixture style), monkeypatch
    # deliver_webhook_result to a no-op spy, then:
    from dealercenter_agent.integrations.jobs import process_integration_run
    process_integration_run(run_id)
    # Assert: IntegrationRun.status == "success", finished_at set,
    # an IntegrationRunStep row exists for "FlowhubLoginTool",
    # deliver_webhook_result was called once.
```

Fill in the arrange/assert details following the same monkeypatch-the-driver-factory pattern `backend/tests/workflow/test_jobs.py` (if present) or `backend/tests/ingestion/test_jobs.py` already uses for `process_workflow_run`/ingestion jobs — mirror whichever of those exists for testing a full job function without a real browser.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest backend/tests/integrations/test_jobs.py -v`
Expected: FAIL — `ImportError`/`AttributeError` (function doesn't exist yet).

- [ ] **Step 3: Implement `get_flowhub_run_queue` and `process_integration_run`**

`get_flowhub_run_queue(tenant_id)` keeps a module-level `dict[int, Queue]` cache (parallel to `_workflow_run_queue`'s single-queue cache, just keyed by tenant), building `Queue(f"flowhub_run_{tenant_id}", connection=get_redis_connection())` on first use per tenant. `process_integration_run(integration_run_id)`: load the `IntegrationRun` and its `Integration`/`IntegrationCredential`/`OutboundWebhook`; decrypt the password; load the tenant's `AuthSession.storage_state_json` if one exists; `with create_playwright_driver(headless=True, storage_state=saved_state) as driver:` run `FlowhubLoginTool().run(driver, username=..., password=...)`, writing one `IntegrationRunStep` row for it (mirroring `ToolRun` bookkeeping in `workflow/jobs.py`); on `StepFailure`, set `IntegrationRun.status = "failed"`, `failure_reason = exc.reason`; on success, set `status = "success"` and persist the driver's new storage state back onto the tenant's `AuthSession` (create one if none existed). Either path: set `finished_at`, commit, then call `deliver_webhook_result(run, webhook)` and commit again.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest backend/tests/integrations/test_jobs.py -v`
Expected: PASS

- [ ] **Step 5: Write `scripts/run_integration_worker.py`**

Mirror `run_workflow_worker.py` exactly, but read a required `FLOWHUB_WORKER_TENANT_ID` env var and call `get_flowhub_run_queue(int(os.environ["FLOWHUB_WORKER_TENANT_ID"]))` instead of `get_workflow_run_queue()`.

- [ ] **Step 6: Wire Task 5's `/run` endpoint to actually enqueue**

If Task 5 left the endpoint only creating the `IntegrationRun` row without enqueueing (acceptable to defer, since Task 6 didn't exist yet), add `get_flowhub_run_queue(actor.tenant_id).enqueue(process_integration_run, run.id)` now.

- [ ] **Step 7: Run the full backend suite**

Run: `pytest`
Expected: all pass, no regressions in `workflow`/`ingestion` job tests from the new `integrations` package.

- [ ] **Step 8: Commit**

```bash
git add backend/dealercenter_agent/queue/connection.py backend/dealercenter_agent/integrations/jobs.py backend/scripts/run_integration_worker.py backend/dealercenter_agent/web/integrations_flowhub.py backend/tests/integrations/test_jobs.py
git commit -m "feat: add Flowhub run job, per-tenant queue, and worker entrypoint"
```

---

### Task 7: Scope `session_lock.py`'s `LOCK_KEY` per org

**Files:**
- Modify: `backend/dealercenter_agent/queue/session_lock.py`
- Test: `backend/tests/queue/test_session_lock.py` (extend existing, or create if none exists)

**Interfaces:**
- Consumes: nothing new.
- Produces: same public functions as today (`try_acquire_session_lock`, `release_session_lock`, `release_all_held_locks`, `is_session_lock_held`), unchanged signatures — only `LOCK_KEY`'s source changes.

- [ ] **Step 1: Write the failing test**

```python
def test_lock_key_defaults_to_the_existing_literal_value(monkeypatch):
    monkeypatch.delenv("SESSION_LOCK_KEY", raising=False)
    import importlib
    from dealercenter_agent.queue import session_lock
    importlib.reload(session_lock)
    assert session_lock.LOCK_KEY == "dealercenter_agent:active_dealercenter_session"

def test_lock_key_honors_env_override(monkeypatch):
    monkeypatch.setenv("SESSION_LOCK_KEY", "dealercenter_agent:flowhub_tenant_7")
    import importlib
    from dealercenter_agent.queue import session_lock
    importlib.reload(session_lock)
    assert session_lock.LOCK_KEY == "dealercenter_agent:flowhub_tenant_7"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest backend/tests/queue/test_session_lock.py -v`
Expected: FAIL — `LOCK_KEY` is still the hardcoded literal regardless of env.

- [ ] **Step 3: Change `LOCK_KEY`'s definition**

`LOCK_KEY = os.environ.get("SESSION_LOCK_KEY", "dealercenter_agent:active_dealercenter_session")` — one line, add the `os` import.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest backend/tests/queue/test_session_lock.py -v`
Expected: PASS

- [ ] **Step 5: Run the full backend suite**

Run: `pytest`
Expected: all pass — confirms the default is unchanged for every existing DealerCenter-related test.

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/queue/session_lock.py backend/tests/queue/test_session_lock.py
git commit -m "feat: make session_lock's LOCK_KEY overridable per org via SESSION_LOCK_KEY"
```

---

### Task 8: Frontend — self-serve Flowhub tile

**Files:**
- Modify: `frontend/src/pages/IntegrationsPage.tsx`
- Modify: `frontend/src/pages/IntegrationsPage.test.tsx`

**Interfaces:**
- Consumes: `/integrations/flowhub/status`, `/integrations/flowhub/credentials`, `/integrations/flowhub/webhook`, `/integrations/flowhub/run` (Task 5), existing `IntegrationTile`/`Card`/`Button`/`Input`/`Label` components already in this file.
- Produces: nothing new consumed elsewhere — this is the leaf of the plan.

- [ ] **Step 1: Write the failing tests**

Add to `IntegrationsPage.test.tsx`, following the file's existing `makeFetchMock`/`openTile` conventions:

```tsx
it('shows the Flowhub tile as connectable (not "Coming soon") and counts it toward "of 3 connected"', async () => {
  const fetchMock = makeFetchMock({ flowhub: { configured: false, webhook_configured: false } });
  vi.stubGlobal('fetch', fetchMock);
  render(<IntegrationsPage />);
  await screen.findByText('Flowhub');
  expect(screen.queryByText('Coming soon')).not.toBeInTheDocument();
  expect(screen.getByText(/of 3 connected/)).toBeInTheDocument();
});

it('submitting the Flowhub credentials form POSTs username/password and shows "Saved."', async () => {
  const fetchMock = makeFetchMock({ flowhub: { configured: false, webhook_configured: false } });
  vi.stubGlobal('fetch', fetchMock);
  render(<IntegrationsPage />);
  const { user } = await openTile('Flowhub');
  await user.type(screen.getByLabelText('Flowhub Username'), 'org@acme.com');
  await user.type(screen.getByLabelText('Flowhub Password'), 'secret');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await screen.findByText('Saved.');
});

it('a plain admin (not superadmin) sees the Flowhub tile even when the Gmail/DealerCenter section 403s', async () => {
  const fetchMock = vi.fn((url: string) => {
    if (url === '/integrations/gmail/status') return jsonResponse(403, {});
    if (url === '/integrations/flowhub/status') return jsonResponse(200, { configured: false, webhook_configured: false });
    return jsonResponse(200, {});
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<IntegrationsPage />);
  await screen.findByText('Flowhub');
  expect(screen.queryByText('Gmail')).not.toBeInTheDocument();
});
```

Extend `makeFetchMock`'s `MockOptions`/routing with a `flowhub` option and a `FLOWHUB_STATUS` constant, same style as the existing `gmail`/`dc`/`keys` options.

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm test -- IntegrationsPage --run`
Expected: FAIL — Flowhub tile still shows "Coming soon"; no Flowhub form exists; the page still 403s its whole content when `/integrations/gmail/status` 403s.

- [ ] **Step 3: Restructure the page gate and add the Flowhub tile**

Split `IntegrationsContent` into two pieces: an always-rendered outer section (new "Connected Integrations" grid entry for Flowhub, using the existing `IntegrationTile` component with a `username`/`password` form matching the DealerCenter tile's existing form structure, plus a webhook URL + optional secret field, plus a "Run now" button calling `POST /integrations/flowhub/run`) and the existing Gmail/DealerCenter/Webhooks/"How it works" block, now wrapped in its own inner `RequireSuperadmin` (reusing the same `check` callback). The page's default export stops wrapping everything in `RequireSuperadmin` — it wraps in `RequireAuth`-equivalent only (any authenticated user reaches the page; the inner gate alone controls the superadmin-only sections). Update `connectedCount`'s denominator from `2` to `3` and its formula to also add `flowhubStatus?.configured ? 1 : 0`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `npm test -- IntegrationsPage --run`
Expected: PASS

- [ ] **Step 5: Run the full frontend suite**

Run: `npm test -- --run`
Expected: all pass, no regressions elsewhere (e.g. `App.test.tsx`'s routing tests).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/IntegrationsPage.tsx frontend/src/pages/IntegrationsPage.test.tsx
git commit -m "feat: add self-serve Flowhub tile to the Integrations page"
```

## Execution handoff note

This plan's tasks are mostly sequential by dependency (1 → 2 → 3/4 → 5 → 6 → 7 → 8), with Tasks 3 and 4 independent of each other. Deploying a new org's container (Compose service block, `.env`, `FLOWHUB_WORKER_TENANT_ID`) is a manual ops step per the design doc, not a task here — out of scope for this plan.
