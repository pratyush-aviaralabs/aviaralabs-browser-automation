# User Auth & Multi-Tenancy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add email/password + Google OAuth login, JWT-protected APIs, and a two-role (`admin`/`superadmin`) org-scoped permission model to the existing FastAPI backend, without touching the two public webhook routes.

**Architecture:** `fastapi-users[sqlalchemy,oauth]` + `fastapi-users-db-sqlalchemy` + `httpx-oauth` supply the User table base, password hashing, JWT issuance, and Google OAuth dance. A thin custom layer on top (`auth/` package + `services/user_service.py`) adds the project-specific RBAC: role column, org (`Tenant`) scoping, and the last-superadmin/superadmin-immutable-by-admin invariants, which no generic library knows about.

**Tech Stack:** FastAPI, SQLAlchemy 2.0, fastapi-users, fastapi-users-db-sqlalchemy, httpx-oauth, Alembic, pytest + `fastapi.testclient.TestClient`.

**Spec:** [docs/superpowers/specs/2026-12-09-user-auth-multitenancy-design.md](../specs/2026-12-09-user-auth-multitenancy-design.md)

## Global Constraints

- Integer primary keys on every new table — no UUID columns (spec: Constraints).
- Dialect-agnostic SQLAlchemy column types only — no Postgres-only types (spec: Constraints).
- No paid auth vendor; only `fastapi-users[sqlalchemy,oauth]`, `fastapi-users-db-sqlalchemy`, `httpx-oauth` are added — no standalone `pyjwt`/`pwdlib`/`Authlib` (spec: Approaches Considered).
- `POST /webhooks/invoices` and `GET /organization/connectors/dealercenter/callback/{token}/` get no auth dependency, ever (spec: Auth Flow).
- Role is a plain `String` column (`"admin"` / `"superadmin"`), not a DB enum (spec: Data Model).
- `tenant_id` is `NULL` for superadmin, required (service-layer enforced, not DB-enforced) for admin (spec: Data Model).
- Seeder must be safe to run on every boot, not just once (spec: Anti-Goals).
- Seeder must not rename or reconcile any pre-existing `Tenant` row — only creates a `"Tailgate"` row if the `tenants` table is completely empty (spec: Data Model / Seeder).
- New config lives in an `AuthConfig` class using the existing `BaseSettings` + `env_prefix="AUTH_"` pattern (spec: What's Left to the Builder).

## Review Focus

- An `admin` tries to create, update, or delete a `superadmin` user (even one in no org) — must be rejected with 403, not silently succeed or silently no-op.
- A delete or role-downgrade would leave zero `superadmin` users in the system — must be rejected with 409, regardless of who initiates it.
- An `admin` tries to act on a user or organization outside their own `tenant_id` — must be rejected with 403, not leak or mutate another org's data.
- A Google OAuth callback arrives for an email with no existing `User` row — must be rejected (no auto-created account), not silently provisioned.
- `WS /ws/{run_id}` is opened with a missing, malformed, or expired token — the connection must be closed/rejected, not silently accepted unauthenticated.

---

### Task 1: Dependencies, config, and data model

**Files:**
- Modify: `backend/requirements.txt`
- Modify: `backend/dealercenter_agent/config.py`
- Modify: `backend/dealercenter_agent/db/models.py`
- Create: `backend/alembic/versions/<rev>_add_users_and_oauth_accounts.py`
- Test: `backend/tests/db/test_models.py`

**Interfaces:**
- Produces: `AuthConfig` (in `config.py`) with fields `jwt_secret: SecretStr = SecretStr("")`, `jwt_lifetime_seconds: int = 3600`, `google_client_id: str = ""`, `google_client_secret: str = ""`, `env_prefix="AUTH_"`.
- Produces: `ROLE_ADMIN = "admin"`, `ROLE_SUPERADMIN = "superadmin"` module-level constants in `db/models.py`.
- Produces: `User(SQLAlchemyBaseUserTable[int], Base)` with columns `id: Mapped[int]` (PK, `autoincrement=True`), `role: Mapped[str] = mapped_column(String(20))`, `tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), nullable=True)`, `created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)`.
- Produces: `OAuthAccount(SQLAlchemyBaseOAuthAccountTable[int], Base)` with `id: Mapped[int]` (PK), `user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))`.

- [ ] **Step 1: Add dependencies**

Add to `backend/requirements.txt`: `fastapi-users[sqlalchemy,oauth]`, `fastapi-users-db-sqlalchemy`, `httpx-oauth`, `pytest-asyncio` (needed for Task 3's `async def` tests), pinned to their current latest stable versions (check PyPI at implementation time — don't guess a version number here). Run `pip install -r requirements.txt` in the project's `venv`.

- [ ] **Step 2: Add `AuthConfig` to `config.py`**

Same `BaseSettings` + `SettingsConfigDict(env_prefix="AUTH_", env_file=_ENV_FILE, extra="ignore")` pattern as `LLMConfig`/`BrowserConfig`. Fields and defaults exactly as listed in Interfaces above.

- [ ] **Step 3: Write the failing test for the new model columns**

```python
def test_user_round_trip_with_role_and_tenant(db_session):
    tenant = Tenant(name="Tailgate")
    db_session.add(tenant)
    db_session.flush()
    admin = User(
        email="admin@example.com", hashed_password="x",
        is_active=True, is_superuser=False, is_verified=True,
        role=ROLE_ADMIN, tenant_id=tenant.id,
    )
    superadmin = User(
        email="software@aviaralabs.com", hashed_password="x",
        is_active=True, is_superuser=False, is_verified=True,
        role=ROLE_SUPERADMIN, tenant_id=None,
    )
    db_session.add_all([admin, superadmin])
    db_session.commit()

    fetched_admin = db_session.get(User, admin.id)
    fetched_superadmin = db_session.get(User, superadmin.id)
    assert fetched_admin.role == ROLE_ADMIN
    assert fetched_admin.tenant_id == tenant.id
    assert fetched_superadmin.role == ROLE_SUPERADMIN
    assert fetched_superadmin.tenant_id is None
```

Add `User`, `OAuthAccount`, `ROLE_ADMIN`, `ROLE_SUPERADMIN` to the existing import block from `dealercenter_agent.db.models` at the top of `tests/db/test_models.py`.

- [ ] **Step 4: Run test to verify it fails**

Run: `venv/bin/python -m pytest tests/db/test_models.py::test_user_round_trip_with_role_and_tenant -v`
Expected: FAIL with `ImportError` (`User` not defined).

- [ ] **Step 5: Implement the models in `db/models.py`**

Add `ROLE_ADMIN`/`ROLE_SUPERADMIN` constants near the top (after `_utcnow`). Add `User` and `OAuthAccount` classes after the existing `SchedulerRun` class, importing `SQLAlchemyBaseUserTable`, `SQLAlchemyBaseOAuthAccountTable` from `fastapi_users_db_sqlalchemy` and `fastapi_users_db_sqlalchemy.generics` as needed for the `[int]` generic parameterization. Exact column set per Interfaces above — `User`/`OAuthAccount`'s other columns (`email`, `hashed_password`, `oauth_name`, `access_token`, etc.) come from the base classes, not redeclared.

- [ ] **Step 6: Run test to verify it passes**

Run: `venv/bin/python -m pytest tests/db/test_models.py::test_user_round_trip_with_role_and_tenant -v`
Expected: PASS

- [ ] **Step 7: Generate and review the Alembic migration**

Run `alembic revision --autogenerate -m "add users and oauth_accounts"` from `backend/`. Review the generated file against the existing migration style (plain `op.create_table`/`op.add_column` calls, no data seeding in migrations — seeding is Task 2's job).

- [ ] **Step 8: Run the full test suite**

Run: `venv/bin/python -m pytest -q`
Expected: all pass, no regressions.

- [ ] **Step 9: Commit**

```bash
git add backend/requirements.txt backend/dealercenter_agent/config.py backend/dealercenter_agent/db/models.py backend/alembic/versions/*add_users_and_oauth_accounts.py backend/tests/db/test_models.py
git commit -m "feat: add User/OAuthAccount models, AuthConfig, auth deps"
```

---

### Task 2: Seeder

**Files:**
- Create: `backend/dealercenter_agent/db/seed.py`
- Test: `backend/tests/db/test_seed.py`

**Interfaces:**
- Consumes: `Tenant`, `User`, `ROLE_SUPERADMIN` from Task 1.
- Produces: `seed_superadmin_and_tenant(session: Session) -> None` — idempotent; call this from a test and (in Task 8) from app startup.

- [ ] **Step 1: Write the failing tests**

```python
def test_seed_creates_tailgate_tenant_when_none_exists(db_session):
    seed_superadmin_and_tenant(db_session)
    tenants = db_session.query(Tenant).all()
    assert len(tenants) == 1
    assert tenants[0].name == "Tailgate"

def test_seed_leaves_existing_tenant_untouched(db_session):
    existing = Tenant(name="Default Tenant")
    db_session.add(existing)
    db_session.commit()

    seed_superadmin_and_tenant(db_session)

    tenants = db_session.query(Tenant).all()
    assert len(tenants) == 1
    assert tenants[0].name == "Default Tenant"

def test_seed_creates_superadmin_with_no_tenant(db_session):
    seed_superadmin_and_tenant(db_session)
    user = db_session.query(User).filter_by(email="software@aviaralabs.com").one()
    assert user.role == ROLE_SUPERADMIN
    assert user.tenant_id is None
    assert user.is_active is True

def test_seed_is_idempotent(db_session):
    seed_superadmin_and_tenant(db_session)
    seed_superadmin_and_tenant(db_session)
    assert db_session.query(User).filter_by(email="software@aviaralabs.com").count() == 1
    assert db_session.query(Tenant).count() == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/db/test_seed.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `seed_superadmin_and_tenant(session)` in `db/seed.py`**

Logic: if `session.query(Tenant).count() == 0`, create one named `"Tailgate"`. Then if no `User` with `email == "software@aviaralabs.com"` exists, create one with `role=ROLE_SUPERADMIN`, `tenant_id=None`, `is_active=True`, `is_verified=True`, and `hashed_password` set via `fastapi_users.password.PasswordHelper().hash(secrets.token_urlsafe(32))` (a random, never-used password — this account logs in via Google only). Commit at the end.

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/db/test_seed.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/db/seed.py backend/tests/db/test_seed.py
git commit -m "feat: add Tailgate tenant + superadmin seeder"
```

---

### Task 3: Auth core (UserManager, JWT backend, role dependencies)

**Files:**
- Create: `backend/dealercenter_agent/auth/__init__.py`
- Create: `backend/dealercenter_agent/auth/users.py`
- Create: `backend/dealercenter_agent/auth/backend.py`
- Test: `backend/tests/auth/test_role_dependencies.py`

**Interfaces:**
- Consumes: `User`, `ROLE_ADMIN`, `ROLE_SUPERADMIN` from Task 1; `AuthConfig` from Task 1.
- Produces (`auth/users.py`): `get_user_db(session)` (FastAPI dependency yielding `SQLAlchemyUserDatabase`), `UserManager(BaseUserManager[User, int])` — overrides `oauth_callback(...)` so a Google login for an email with no existing `User` row raises `InvalidOAuthLoginError` (new exception, defined in `auth/users.py`) instead of auto-registering, `get_user_manager(user_db=Depends(get_user_db))`.
- Produces (`auth/backend.py`): `get_jwt_strategy() -> JWTStrategy`, `auth_backend: AuthenticationBackend`, `fastapi_users: FastAPIUsers[User, int]`, `current_active_user` (= `fastapi_users.current_user(active=True)`), `require_admin_or_above(user: User = Depends(current_active_user)) -> User`, `require_superadmin(user: User = Depends(current_active_user)) -> User`, `async def user_from_token(token: str, user_manager: UserManager) -> User | None` (decodes a raw JWT string outside the normal HTTP dependency chain — used by Task 9's WebSocket auth).

- [ ] **Step 1: Write the failing tests for the role dependencies**

```python
def test_require_admin_or_above_accepts_admin():
    user = _make_user(role=ROLE_ADMIN)
    assert require_admin_or_above(user) is user

def test_require_admin_or_above_accepts_superadmin():
    user = _make_user(role=ROLE_SUPERADMIN)
    assert require_admin_or_above(user) is user

def test_require_admin_or_above_rejects_unknown_role():
    user = _make_user(role="something_else")
    with pytest.raises(HTTPException) as exc:
        require_admin_or_above(user)
    assert exc.value.status_code == 403

def test_require_superadmin_rejects_admin():
    user = _make_user(role=ROLE_ADMIN)
    with pytest.raises(HTTPException) as exc:
        require_superadmin(user)
    assert exc.value.status_code == 403

def test_require_superadmin_accepts_superadmin():
    user = _make_user(role=ROLE_SUPERADMIN)
    assert require_superadmin(user) is user

async def test_oauth_callback_rejects_unknown_email(db_session):
    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    with pytest.raises(InvalidOAuthLoginError):
        await manager.oauth_callback(
            oauth_name="google", access_token="t", account_id="123",
            account_email="nobody@example.com", expires_at=None, refresh_token=None,
        )

async def test_oauth_callback_links_existing_user_by_email(db_session):
    tenant = Tenant(name="Tailgate")
    db_session.add(tenant)
    db_session.flush()
    existing = User(email="admin@tailgate.test", hashed_password="x", is_active=True, is_superuser=False, is_verified=True, role=ROLE_ADMIN, tenant_id=tenant.id)
    db_session.add(existing)
    db_session.commit()

    user_db = SQLAlchemyUserDatabase(db_session, User, oauth_account_table=OAuthAccount)
    manager = UserManager(user_db)
    linked = await manager.oauth_callback(
        oauth_name="google", access_token="t", account_id="123",
        account_email="admin@tailgate.test", expires_at=None, refresh_token=None,
    )
    assert linked.id == existing.id
```

`_make_user(role)` is a local helper building a `User(...)` instance in memory (no DB needed — these dependencies only inspect `user.role`). The two `oauth_callback` tests are `async def` — mark them with `@pytest.mark.asyncio` (the project doesn't yet depend on `pytest-asyncio`; add it to `requirements.txt` alongside Task 1's new dependencies if it isn't already pulled in transitively).

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/auth/test_role_dependencies.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `auth/users.py` and `auth/backend.py`**

Follow fastapi-users' current documented setup for a SQLAlchemy-backed, JWT-only (no cookie) `FastAPIUsers` instance: `get_user_db` opens a `SQLAlchemyUserDatabase(session, User, oauth_account_table=OAuthAccount)`; `UserManager` sets `reset_password_token_secret`/`verification_token_secret` to `AuthConfig().jwt_secret.get_secret_value()` (password-reset/verification flows are out of scope per the spec's Non-Goals, but fastapi-users requires these attributes to be set); `get_jwt_strategy()` returns `JWTStrategy(secret=AuthConfig().jwt_secret.get_secret_value(), lifetime_seconds=AuthConfig().jwt_lifetime_seconds)`; `auth_backend` is a `BearerTransport` + the JWT strategy. Consult fastapi-users' installed version's docs for the exact current constructor signatures — they vary slightly across versions.

`UserManager.oauth_callback(...)`: override the base implementation to look up an existing `User` by `account_email` first; if none exists, raise `InvalidOAuthLoginError` (plain `Exception` subclass defined in this file) instead of calling the base class's auto-register path. If one exists, delegate to the base implementation (or replicate its "link the OAuth account to this existing user" behavior) so repeat logins keep working. Task 4's Google OAuth router will need this exception caught and turned into an HTTP error response — note that for Task 4's implementer.

`require_admin_or_above`/`require_superadmin` raise `HTTPException(status_code=403, detail=...)` when the role check fails, otherwise return the user unchanged.

`user_from_token(token, user_manager)` calls the JWT strategy's token-reading method (`get_jwt_strategy().read_token(token, user_manager)` or equivalent in the installed version) and returns `None` on any decode/lookup failure rather than raising — callers (Task 9) decide what "no user" means for their transport.

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/auth/test_role_dependencies.py -v`
Expected: PASS

- [ ] **Step 5: Run the full test suite**

Run: `venv/bin/python -m pytest -q`
Expected: all pass, no regressions.

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/auth/ backend/tests/auth/test_role_dependencies.py
git commit -m "feat: add fastapi-users wiring and role-check dependencies"
```

---

### Task 4: Auth router (login + Google OAuth)

**Files:**
- Create: `backend/dealercenter_agent/web/auth.py`
- Test: `backend/tests/web/test_auth_router.py`

**Interfaces:**
- Consumes: `fastapi_users`, `auth_backend` from Task 3; `AuthConfig` from Task 1; `seed_superadmin_and_tenant` from Task 2.
- Produces: `router = APIRouter()` mounting `POST /auth/jwt/login` and (if `AuthConfig().google_client_id` is set) `GET /auth/google/authorize` + `GET /auth/google/callback`. No `/auth/register` route is mounted.

- [ ] **Step 1: Write the failing tests**

```python
def test_login_with_seeded_superadmin_returns_a_token(client, db_session):
    seed_superadmin_and_tenant(db_session)
    # seeded user's password is random/unknown — this test creates its
    # own known-password user instead of relying on the seeded one
    user = _create_user_directly(db_session, email="admin@tailgate.test", password="correct horse battery staple")
    response = client.post("/auth/jwt/login", data={"username": "admin@tailgate.test", "password": "correct horse battery staple"})
    assert response.status_code == 200
    assert "access_token" in response.json()

def test_login_with_wrong_password_is_rejected(client, db_session):
    _create_user_directly(db_session, email="admin@tailgate.test", password="correct horse battery staple")
    response = client.post("/auth/jwt/login", data={"username": "admin@tailgate.test", "password": "wrong"})
    assert response.status_code == 400

def test_register_endpoint_does_not_exist(client):
    response = client.post("/auth/register", json={"email": "x@example.com", "password": "x"})
    assert response.status_code == 404
```

`client` fixture follows the existing `tests/web/test_invoices_listing.py` pattern (in-memory SQLite engine, `monkeypatch.setattr` the module's session factory, `TestClient(app_module.app)`). `_create_user_directly` is a local test helper that inserts a `User` row with a password hashed via `fastapi_users.password.PasswordHelper().hash(...)`, matching what `UserManager` would produce.

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/web/test_auth_router.py -v`
Expected: FAIL with `ModuleNotFoundError` / 404s.

- [ ] **Step 3: Implement `web/auth.py`**

`router.include_router(fastapi_users.get_auth_router(auth_backend), prefix="/auth/jwt", tags=["auth"])`. If `AuthConfig().google_client_id` is non-empty, construct `httpx_oauth.clients.google.GoogleOAuth2(client_id, client_secret)` and `router.include_router(fastapi_users.get_oauth_router(google_client, auth_backend, AuthConfig().jwt_secret.get_secret_value(), is_verified_by_default=True), prefix="/auth/google", tags=["auth"])`. (No `associate_by_email` flag is needed — Task 3's `UserManager.oauth_callback` override already is the email-association logic, replacing fastapi-users' built-in version of it.) Add an exception handler (either a route-level `try`/`except` or `app.exception_handler(InvalidOAuthLoginError, ...)` registered from this module) that turns Task 3's `InvalidOAuthLoginError` into `HTTPException(403, "no account exists for this email — ask an admin to create one first")`. Per the spec's Auth Flow section, do **not** include `fastapi_users.get_register_router(...)` — registration only happens through `/users` (Task 6).

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/web/test_auth_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/web/auth.py backend/tests/web/test_auth_router.py
git commit -m "feat: mount JWT login + Google OAuth routers"
```

---

### Task 5: `user_service` — role/org/invariant business rules

**Files:**
- Create: `backend/dealercenter_agent/services/__init__.py`
- Create: `backend/dealercenter_agent/services/user_service.py`
- Test: `backend/tests/services/test_user_service.py`

**Interfaces:**
- Consumes: `User`, `Tenant`, `ROLE_ADMIN`, `ROLE_SUPERADMIN` from Task 1.
- Produces: `class PermissionDeniedError(Exception)`, `class LastSuperadminError(Exception)` in `user_service.py`.
- Produces: `create_user(session: Session, *, actor: User, email: str, initial_password: str, role: str, tenant_id: int | None) -> User`.
- Produces: `update_user(session: Session, *, actor: User, target_user_id: int, role: str | None = None, tenant_id: int | None = None, is_active: bool | None = None) -> User`.
- Produces: `delete_user(session: Session, *, actor: User, target_user_id: int) -> None`.

- [ ] **Step 1: Write the failing tests**

```python
# create_user
def test_superadmin_can_create_admin_in_any_org(db_session): ...
def test_superadmin_can_create_superadmin(db_session): ...
def test_admin_can_create_admin_in_own_org(db_session): ...
def test_admin_cannot_create_superadmin(db_session):
    with pytest.raises(PermissionDeniedError):
        create_user(db_session, actor=admin, email="x@test.com", initial_password="pw", role=ROLE_SUPERADMIN, tenant_id=None)
def test_admin_cannot_create_admin_in_another_org(db_session):
    with pytest.raises(PermissionDeniedError):
        create_user(db_session, actor=admin_in_org_a, email="x@test.com", initial_password="pw", role=ROLE_ADMIN, tenant_id=org_b.id)

# update_user / delete_user
def test_admin_cannot_update_a_superadmin(db_session):
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin, target_user_id=superadmin.id, is_active=False)
def test_admin_cannot_delete_a_superadmin(db_session):
    with pytest.raises(PermissionDeniedError):
        delete_user(db_session, actor=admin, target_user_id=superadmin.id)
def test_admin_cannot_act_on_user_in_another_org(db_session):
    with pytest.raises(PermissionDeniedError):
        update_user(db_session, actor=admin_in_org_a, target_user_id=admin_in_org_b.id, is_active=False)
def test_deleting_the_last_superadmin_is_rejected(db_session):
    # only one superadmin exists in the fixture
    with pytest.raises(LastSuperadminError):
        delete_user(db_session, actor=the_only_superadmin, target_user_id=the_only_superadmin.id)
def test_demoting_the_last_superadmin_to_admin_is_rejected(db_session):
    with pytest.raises(LastSuperadminError):
        update_user(db_session, actor=the_only_superadmin, target_user_id=the_only_superadmin.id, role=ROLE_ADMIN, tenant_id=some_org.id)
def test_deleting_a_superadmin_when_another_remains_succeeds(db_session):
    # fixture has two superadmins
    delete_user(db_session, actor=superadmin_a, target_user_id=superadmin_b.id)
    assert db_session.get(User, superadmin_b.id) is None
```

Each test builds its own `Tenant`/`User` rows directly against `db_session` (same in-memory SQLite fixture pattern as `tests/db/test_models.py`) — no shared global fixtures needed beyond `db_session`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/services/test_user_service.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `user_service.py`**

`create_user`: if `actor.role == ROLE_SUPERADMIN`, allow any `role`/`tenant_id` combination. If `actor.role == ROLE_ADMIN`: reject (`PermissionDeniedError`) if `role != ROLE_ADMIN`; reject if `tenant_id != actor.tenant_id`. Hash `initial_password` via `fastapi_users.password.PasswordHelper().hash(...)` before storing. Persist and return the new `User`.

`update_user`/`delete_user`: load the target `User` by id (404-equivalent — raise `PermissionDeniedError` if not found, since a nonexistent target is indistinguishable from "not yours to touch" at this layer; the router maps both to the same or a 404 as it sees fit). If `actor.role == ROLE_ADMIN`: reject if `target.role == ROLE_SUPERADMIN`; reject if `target.tenant_id != actor.tenant_id`. For any actor, before actually deleting or downgrading a `role=ROLE_SUPERADMIN` target away from superadmin, count remaining `role == ROLE_SUPERADMIN` rows (excluding the target) — if zero, raise `LastSuperadminError` instead of committing.

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/services/test_user_service.py -v`
Expected: PASS

- [ ] **Step 5: Run the full test suite**

Run: `venv/bin/python -m pytest -q`
Expected: all pass, no regressions.

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/services/ backend/tests/services/test_user_service.py
git commit -m "feat: add user_service with role/org/last-superadmin invariants"
```

---

### Task 6: `/users` router

**Files:**
- Create: `backend/dealercenter_agent/web/users.py`
- Test: `backend/tests/web/test_users_router.py`

**Interfaces:**
- Consumes: `require_admin_or_above` from Task 3; `create_user`/`update_user`/`delete_user`/`PermissionDeniedError`/`LastSuperadminError` from Task 5.
- Produces: `router = APIRouter()` with `GET /users`, `POST /users`, `PATCH /users/{user_id}`, `DELETE /users/{user_id}`, all behind `Depends(require_admin_or_above)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_post_users_as_superadmin_creates_admin(client, db_session):
    # override current_active_user dependency to return a superadmin fixture
    ...
    response = client.post("/users", json={"email": "new@test.com", "initial_password": "pw", "role": "admin", "tenant_id": org.id})
    assert response.status_code == 201

def test_post_users_as_admin_creating_superadmin_is_403(client, db_session):
    ...
    response = client.post("/users", json={"email": "new@test.com", "initial_password": "pw", "role": "superadmin", "tenant_id": None})
    assert response.status_code == 403

def test_delete_last_superadmin_is_409(client, db_session):
    ...
    response = client.delete(f"/users/{the_only_superadmin.id}")
    assert response.status_code == 409

def test_users_router_requires_authentication(client):
    response = client.get("/users")
    assert response.status_code == 401
```

Role simulation uses `app_module.app.dependency_overrides[current_active_user] = lambda: fixed_user` per test, cleared in a fixture teardown — the standard FastAPI testing pattern for swapping an authenticated identity without a real login round-trip.

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/web/test_users_router.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `web/users.py`**

Pydantic request/response models for the four endpoints (exact field names are the implementer's call, per the spec's "What's Left to the Builder"). Each handler calls the matching `user_service` function inside a `try`/`except PermissionDeniedError` (→ `HTTPException(403, ...)`) / `except LastSuperadminError` (→ `HTTPException(409, ...)`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/web/test_users_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/web/users.py backend/tests/web/test_users_router.py
git commit -m "feat: add /users router"
```

---

### Task 7: `/organizations` router

**Files:**
- Create: `backend/dealercenter_agent/web/organizations.py`
- Test: `backend/tests/web/test_organizations_router.py`

**Interfaces:**
- Consumes: `require_superadmin` from Task 3; `Tenant` from Task 1.
- Produces: `router = APIRouter()` with `GET /organizations`, `POST /organizations`, `PATCH /organizations/{org_id}`, `DELETE /organizations/{org_id}`, all behind `Depends(require_superadmin)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_post_organizations_as_superadmin_succeeds(client, db_session):
    ...
    response = client.post("/organizations", json={"name": "New Org"})
    assert response.status_code == 201

def test_post_organizations_as_admin_is_403(client, db_session):
    ...
    response = client.post("/organizations", json={"name": "New Org"})
    assert response.status_code == 403
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/web/test_organizations_router.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `web/organizations.py`**

Plain CRUD against `Tenant` — no service layer needed here (the only rule is "superadmin only," already enforced by `require_superadmin`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/web/test_organizations_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/dealercenter_agent/web/organizations.py backend/tests/web/test_organizations_router.py
git commit -m "feat: add /organizations router"
```

---

### Task 8: Wire auth into `app.py` + `schedulers.py`, run seeder at startup

**Files:**
- Modify: `backend/dealercenter_agent/web/app.py`
- Modify: `backend/dealercenter_agent/web/schedulers.py`
- Test: `backend/tests/web/test_app_auth_wiring.py`

**Interfaces:**
- Consumes: `current_active_user` from Task 3; `router` from Tasks 4, 6, 7; `seed_superadmin_and_tenant` from Task 2.

- [ ] **Step 1: Write the failing tests**

```python
def test_invoices_requires_authentication(client):
    response = client.get("/invoices")
    assert response.status_code == 401

def test_invoices_succeeds_with_valid_token(client, db_session):
    # dependency_overrides[current_active_user] = lambda: some_active_user
    response = client.get("/invoices")
    assert response.status_code == 200

def test_schedulers_requires_authentication(client):
    response = client.get("/schedulers")
    assert response.status_code == 401

def test_webhooks_invoices_still_unauthenticated(client):
    response = client.post("/webhooks/invoices", json={})
    assert response.status_code != 401  # may still 422 on a bad payload, but never 401

def test_static_theme_css_still_unauthenticated(client):
    response = client.get("/theme.css")
    assert response.status_code == 200
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/web/test_app_auth_wiring.py -v`
Expected: FAIL (every protected route currently returns 200 with no auth).

- [ ] **Step 3: Add `Depends(current_active_user)` to the protected routes**

In `app.py`: add `user: User = Depends(current_active_user)` to every route handler except `dev_sample_invoice_pdf`, `theme_css`, `loading_js`, `relay_logo`, `relay_logo_light`, `landing_page`, `index`, `invoices_page`, `workflow_runs_page`, `schedulers_page` (page shells and static assets stay open per spec). Include `auth_router`, `users_router`, `organizations_router` via `app.include_router(...)`, same style as the existing two. In `schedulers.py`, add the same dependency to all six of its route handlers.

- [ ] **Step 4: Call the seeder at startup**

In `app.py`'s existing `_capture_loop` startup handler (or a new one alongside it), open a session via `_SESSION_FACTORY` and call `seed_superadmin_and_tenant(session)`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/web/test_app_auth_wiring.py -v`
Expected: PASS

- [ ] **Step 6: Run the full test suite**

Run: `venv/bin/python -m pytest -q`
Expected: all pass. Existing tests in `tests/web/test_invoices_listing.py`, `tests/web/test_bulk_run.py`, `tests/web/test_sync_callback.py`, `tests/web/test_status_endpoints.py`, `tests/web/test_workflow_runs_listing.py`, `tests/scheduler/` etc. will now fail with 401s unless updated — update each affected test's `client` fixture to also set `app_module.app.dependency_overrides[current_active_user] = lambda: <a fixed active user>` so existing behavioral assertions keep testing what they tested before, with auth satisfied.

- [ ] **Step 7: Commit**

```bash
git add backend/dealercenter_agent/web/app.py backend/dealercenter_agent/web/schedulers.py backend/tests/web/
git commit -m "feat: require authentication on all app/scheduler routes, run seeder at startup"
```

---

### Task 9: WebSocket query-token auth for `/ws/{run_id}`

**Files:**
- Modify: `backend/dealercenter_agent/web/app.py`
- Test: `backend/tests/web/test_ws_auth.py`

**Interfaces:**
- Consumes: `user_from_token`, `get_user_manager` from Task 3.

- [ ] **Step 1: Write the failing tests**

```python
def test_ws_connect_without_token_is_rejected(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/some-run-id"):
            pass

def test_ws_connect_with_invalid_token_is_rejected(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/some-run-id?token=garbage"):
            pass

def test_ws_connect_with_valid_token_is_accepted(client, db_session, valid_token_for_active_user):
    with client.websocket_connect(f"/ws/some-run-id?token={valid_token_for_active_user}") as ws:
        pass  # no exception means the connection was accepted
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/web/test_ws_auth.py -v`
Expected: FAIL (current endpoint accepts unconditionally).

- [ ] **Step 3: Implement token validation in `ws_endpoint`**

Before `await websocket.accept()`, read `websocket.query_params.get("token")`; if missing, call `await websocket.close(code=1008)` and `return`. Otherwise resolve a `UserManager` instance (construct it the same way `get_user_manager` does, or reuse that dependency's underlying factory directly since there's no `Depends` resolution available on a raw function call here) and call `user_from_token(token, user_manager)`; if it returns `None`, `await websocket.close(code=1008)` and `return`. Otherwise proceed to `await websocket.accept()` as today.

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/web/test_ws_auth.py -v`
Expected: PASS

- [ ] **Step 5: Run the full test suite**

Run: `venv/bin/python -m pytest -q`
Expected: all pass, no regressions.

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/web/app.py backend/tests/web/test_ws_auth.py
git commit -m "feat: require a valid JWT query token on /ws/{run_id}"
```

---

### Task 10: Frontend — login page and token wiring

**Files:**
- Create: `backend/dealercenter_agent/web/static/login.html`
- Create: `backend/dealercenter_agent/web/static/auth.js`
- Modify: `backend/dealercenter_agent/web/static/index.html`
- Modify: `backend/dealercenter_agent/web/static/invoices.html`
- Modify: `backend/dealercenter_agent/web/static/workflow_runs.html`
- Modify: `backend/dealercenter_agent/web/static/schedulers.html`
- Modify: `backend/dealercenter_agent/web/app.py`

**Interfaces:**
- Produces (`auth.js`): a global `authFetch(url, options)` function — same signature as `fetch`, attaches `Authorization: Bearer <token>` from `localStorage.getItem("auth_token")`, and on a `401` response clears the token and does `window.location.href = "/login.html"`.

This task has no automated test suite of its own (static HTML/JS, no pytest harness for it in this project) — verify manually per the steps below instead.

- [ ] **Step 1: Add static routes for the two new files in `app.py`**

Same pattern as `theme_css`/`loading_js`: `GET /login.html` and `GET /auth.js`, both via `_no_cache_file`, both left unauthenticated (added to the same exemption list as Task 8's other static routes).

- [ ] **Step 2: Write `auth.js`**

Implement `authFetch` as specified in Interfaces. Also export a `logout()` function (clears `auth_token`, redirects to `/login.html`) for the pages to wire to a logout button/link.

- [ ] **Step 3: Write `login.html`**

A plain form: email + password fields, a submit handler that `fetch`es `POST /auth/jwt/login` with `application/x-www-form-urlencoded` body (`username`/`password` — fastapi-users' login route expects OAuth2 password-flow form fields, not JSON), stores `response.access_token` into `localStorage.auth_token` on success, redirects to `/app-relay`. Also a "Sign in with Google" link pointing at `/auth/google/authorize`.

- [ ] **Step 4: Wire `auth.js` into the four existing pages**

Add `<script src="/auth.js"></script>` to each of `index.html`, `invoices.html`, `workflow_runs.html`, `schedulers.html`. Replace each page's existing `fetch(...)` calls (the exact call sites found during Task 1's recon: `index.html:371,397`, `invoices.html:216,256,320`, `workflow_runs.html:192,207`, `schedulers.html:130,256,267,276,285,304`) with `authFetch(...)`, same arguments. Add a small logout link/button to each page's existing header/nav markup, wired to `logout()`.

- [ ] **Step 5: Manual verification**

Start the dev server (`uvicorn dealercenter_agent.web.app:app --reload` from `backend/`). In a browser: confirm `/app-relay` redirects to or otherwise requires `/login.html` when no token is present (a 401 from any page's first API call should trigger `auth.js`'s redirect); log in with a real seeded/created user; confirm the dashboard pages load data again; confirm logout clears the token and returns to the login page.

- [ ] **Step 6: Commit**

```bash
git add backend/dealercenter_agent/web/static/login.html backend/dealercenter_agent/web/static/auth.js backend/dealercenter_agent/web/static/index.html backend/dealercenter_agent/web/static/invoices.html backend/dealercenter_agent/web/static/workflow_runs.html backend/dealercenter_agent/web/static/schedulers.html backend/dealercenter_agent/web/app.py
git commit -m "feat: add login page and JWT wiring to the dashboard"
```

---

### Task 11: `.env` documentation

**Files:**
- Modify: `.env.example`

- [ ] **Step 1: Document the new required/optional env vars**

Add an `--- Auth (required) ---` section following the existing file's comment style: `AUTH_JWT_SECRET` (required, no default — generate with e.g. `openssl rand -hex 32`), `AUTH_JWT_LIFETIME_SECONDS` (optional, defaults to 3600), `AUTH_GOOGLE_CLIENT_ID` / `AUTH_GOOGLE_CLIENT_SECRET` (optional — Google login is skipped if unset; values come from the Google Cloud Console `secret.json` the user provides, copied in by hand, never read from the file at runtime).

- [ ] **Step 2: Commit**

```bash
git add .env.example
git commit -m "docs: document AUTH_* env vars"
```
