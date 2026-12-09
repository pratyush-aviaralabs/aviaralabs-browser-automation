import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User
from dealercenter_agent.web import organizations as organizations_module
from dealercenter_agent.web.organizations import router as organizations_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    sync_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    SessionFactory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(organizations_module, "_SESSION_FACTORY", SessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(organizations_router)
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def client(app, db_session):
    return TestClient(app)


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
    app.dependency_overrides[current_active_user] = lambda: user


def test_post_organizations_as_superadmin_succeeds(app, client, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    _acting_as(app, superadmin)

    response = client.post("/organizations", json={"name": "New Org"})
    assert response.status_code == 201


def test_post_organizations_as_admin_is_403(app, client, db_session):
    tenant = Tenant(name="Org")
    db_session.add(tenant)
    db_session.flush()
    db_session.commit()
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=tenant.id, email="admin@test.com")
    _acting_as(app, admin)

    response = client.post("/organizations", json={"name": "New Org"})
    assert response.status_code == 403
