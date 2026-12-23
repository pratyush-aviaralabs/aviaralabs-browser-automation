import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth import users as auth_users_module
from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User
from dealercenter_agent.web import users as users_module
from dealercenter_agent.web.users import router as users_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    # Real file-backed sqlite, not :memory: — same reasoning as
    # test_auth_router.py's db_session: the sync user_service calls and
    # the async current_active_user dependency chain use two separate
    # engines that must see the same underlying data.
    db_path = tmp_path / "test.db"
    sync_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    SessionFactory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(users_module, "_SESSION_FACTORY", SessionFactory)

    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    AsyncSessionFactory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    monkeypatch.setattr(auth_users_module, "_ASYNC_SESSION_FACTORY", AsyncSessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(users_router)
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def client(app, db_session):
    return TestClient(app)


def _make_tenant(db_session, name="Org") -> Tenant:
    tenant = Tenant(name=name)
    db_session.add(tenant)
    db_session.flush()
    db_session.commit()
    return tenant


def _make_user(db_session, *, role: str, tenant_id: int | None, email: str) -> User:
    user = User(
        email=email, hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=role, tenant_id=tenant_id,
    )
    db_session.add(user)
    db_session.flush()
    db_session.commit()
    return user


def _acting_as(app, user: User) -> None:
    # Re-fetches fresh per request (a new session each time, same as
    # fastapi-users' real per-request async session) rather than reusing
    # the fixed `user` object — needed because tests that call
    # switch-organization mutate the user's row via a *different* session
    # than the one `user` was loaded through, so the original in-memory
    # object never reflects the committed change.
    user_id = user.id

    def _load_current_user() -> User:
        with users_module._SESSION_FACTORY() as session:
            return session.get(User, user_id)

    app.dependency_overrides[current_active_user] = _load_current_user


def test_post_users_as_superadmin_creates_admin(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    org = _make_tenant(db_session)
    _acting_as(app, superadmin)

    response = client.post(
        "/users",
        json={"email": "new@test.com", "initial_password": "pw", "role": "admin", "tenant_id": org.id},
    )
    assert response.status_code == 201


def test_post_users_as_admin_creating_superadmin_is_403(app, client, db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    _acting_as(app, admin)

    response = client.post(
        "/users",
        json={"email": "new@test.com", "initial_password": "pw", "role": "superadmin", "tenant_id": None},
    )
    assert response.status_code == 403


def test_delete_last_superadmin_is_409(app, client, db_session):
    the_only_superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    _acting_as(app, the_only_superadmin)

    response = client.delete(f"/users/{the_only_superadmin.id}")
    assert response.status_code == 409


def test_users_router_requires_authentication(client):
    response = client.get("/users")
    assert response.status_code == 401


def test_get_me_reports_own_identity_and_org_name(app, client, db_session):
    # Confirmed required (2026-12-15): the sidebar shows which
    # organization you're operating in — needs the current user's own
    # tenant_id resolved to a real name, not just the id.
    org = _make_tenant(db_session, name="Dev Dealer")
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    _acting_as(app, admin)

    response = client.get("/users/me")
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "admin@test.com"
    assert body["role"] == "admin"
    assert body["tenant_id"] == org.id
    assert body["tenant_name"] == "Dev Dealer"


def test_get_me_reports_no_org_for_a_superadmin_with_no_tenant(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    _acting_as(app, superadmin)

    response = client.get("/users/me")
    assert response.status_code == 200
    body = response.json()
    assert body["tenant_id"] is None
    assert body["tenant_name"] is None


def test_superadmin_can_switch_organization(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    org = _make_tenant(db_session, name="Acme Dealer")
    _acting_as(app, superadmin)

    response = client.post("/users/me/switch-organization", json={"tenant_id": org.id})
    assert response.status_code == 200
    body = response.json()
    assert body["last_used_tenant_id"] == org.id
    assert body["last_used_tenant_name"] == "Acme Dealer"

    # Persisted — a fresh /users/me call still reports it.
    response = client.get("/users/me")
    assert response.json()["last_used_tenant_id"] == org.id
    assert response.json()["last_used_tenant_name"] == "Acme Dealer"


def test_switching_to_null_clears_acting_as_organization(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    org = _make_tenant(db_session)
    _acting_as(app, superadmin)
    client.post("/users/me/switch-organization", json={"tenant_id": org.id})

    response = client.post("/users/me/switch-organization", json={"tenant_id": None})
    assert response.status_code == 200
    body = response.json()
    assert body["last_used_tenant_id"] is None
    assert body["last_used_tenant_name"] is None


def test_switching_to_a_nonexistent_organization_is_404(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    _acting_as(app, superadmin)

    response = client.post("/users/me/switch-organization", json={"tenant_id": 999})
    assert response.status_code == 404


def test_admin_cannot_switch_organization(app, client, db_session):
    org = _make_tenant(db_session)
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=org.id, email="admin@test.com")
    _acting_as(app, admin)

    response = client.post("/users/me/switch-organization", json={"tenant_id": org.id})
    assert response.status_code == 403


def test_list_users_as_superadmin_with_no_org_switched_sees_everyone(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    org_a = _make_tenant(db_session, name="Org A")
    org_b = _make_tenant(db_session, name="Org B")
    _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_a.id, email="a@test.com")
    _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_b.id, email="b@test.com")
    _acting_as(app, superadmin)

    response = client.get("/users")
    emails = {u["email"] for u in response.json()}
    assert emails == {"super@test.com", "a@test.com", "b@test.com"}


def test_list_users_as_superadmin_acting_as_an_org_is_scoped_to_it(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    org_a = _make_tenant(db_session, name="Org A")
    org_b = _make_tenant(db_session, name="Org B")
    _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_a.id, email="a@test.com")
    _make_user(db_session, role=ROLE_ADMIN, tenant_id=org_b.id, email="b@test.com")
    _acting_as(app, superadmin)
    client.post("/users/me/switch-organization", json={"tenant_id": org_a.id})

    response = client.get("/users")
    emails = {u["email"] for u in response.json()}
    assert emails == {"a@test.com"}
