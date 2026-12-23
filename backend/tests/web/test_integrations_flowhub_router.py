import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Integration, Tenant, User
from dealercenter_agent.web import integrations_flowhub as integrations_flowhub_module
from dealercenter_agent.web.integrations_flowhub import router as integrations_flowhub_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine)
    monkeypatch.setattr(integrations_flowhub_module, "_SESSION_FACTORY", SessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(integrations_flowhub_router)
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


def _make_admin(db_session, tenant_id: int, email="admin@test.com") -> User:
    user = User(email=email, hashed_password="x", is_active=True, is_superuser=False, is_verified=True, role=ROLE_ADMIN, tenant_id=tenant_id)
    db_session.add(user)
    db_session.flush()
    db_session.commit()
    return user


def _make_superadmin(db_session, *, last_used_tenant_id: int | None = None, email="super@test.com") -> User:
    user = User(
        email=email, hashed_password="x", is_active=True, is_superuser=False, is_verified=True,
        role=ROLE_SUPERADMIN, tenant_id=None, last_used_tenant_id=last_used_tenant_id,
    )
    db_session.add(user)
    db_session.flush()
    db_session.commit()
    return user


def _acting_as(app, user: User) -> None:
    user_id = user.id

    def _load_current_user() -> User:
        with integrations_flowhub_module._SESSION_FACTORY() as session:
            return session.get(User, user_id)

    app.dependency_overrides[current_active_user] = _load_current_user


def test_status_defaults_to_not_configured_for_fresh_tenant(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    resp = client.get("/integrations/flowhub/status")
    assert resp.status_code == 200
    assert resp.json() == {"configured": False, "webhook_configured": False, "username": None}


def test_posting_credentials_twice_updates_not_duplicates(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    client.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p1"})
    client.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p2"})

    rows = db_session.query(Integration).filter_by(integration_type="flowhub").all()
    assert len(rows) == 1

    status = client.get("/integrations/flowhub/status").json()
    assert status["configured"] is True
    assert status["username"] == "a@acme.com"


def test_admin_cannot_see_another_tenants_flowhub_status(app, client, db_session):
    tenant_a = _make_tenant(db_session, "A")
    tenant_b = _make_tenant(db_session, "B")
    admin_a = _make_admin(db_session, tenant_a.id, email="a@test.com")
    admin_b = _make_admin(db_session, tenant_b.id, email="b@test.com")

    _acting_as(app, admin_b)
    client.post("/integrations/flowhub/credentials", json={"username": "b@acme.com", "password": "p"})

    _acting_as(app, admin_a)
    resp = client.get("/integrations/flowhub/status")
    assert resp.json()["configured"] is False


def test_run_endpoint_requires_configured_credentials(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    resp = client.post("/integrations/flowhub/run", json={})
    assert resp.status_code == 400


def test_superadmin_with_no_acting_org_gets_a_clear_400_not_a_crash(app, client, db_session):
    _make_superadmin(db_session, last_used_tenant_id=None)
    superadmin = db_session.query(User).filter_by(role=ROLE_SUPERADMIN).first()
    _acting_as(app, superadmin)

    resp = client.get("/integrations/flowhub/status")
    assert resp.status_code == 400
    assert "organization" in resp.json()["detail"].lower()


def test_superadmin_acting_as_an_org_uses_that_orgs_flowhub_integration(app, client, db_session):
    tenant = _make_tenant(db_session)
    superadmin = _make_superadmin(db_session, last_used_tenant_id=tenant.id)
    _acting_as(app, superadmin)

    resp = client.post("/integrations/flowhub/credentials", json={"username": "a@acme.com", "password": "p"})
    assert resp.status_code == 200

    rows = db_session.query(Integration).filter_by(tenant_id=tenant.id, integration_type="flowhub").all()
    assert len(rows) == 1


def test_webhook_config_round_trips(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant.id)
    _acting_as(app, admin)

    resp = client.post("/integrations/flowhub/webhook", json={"url": "https://acme.example/hook", "signing_secret": "s3cret"})
    assert resp.status_code == 200

    status = client.get("/integrations/flowhub/status").json()
    assert status["webhook_configured"] is True
