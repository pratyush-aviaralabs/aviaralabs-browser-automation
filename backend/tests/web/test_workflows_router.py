import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User
from dealercenter_agent.web import integrations_flowhub as integrations_flowhub_module
from dealercenter_agent.web import workflows as workflows_module
from dealercenter_agent.web.integrations_flowhub import router as integrations_flowhub_router
from dealercenter_agent.web.workflows import router as workflows_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine)
    monkeypatch.setattr(integrations_flowhub_module, "_SESSION_FACTORY", SessionFactory)
    monkeypatch.setattr(workflows_module, "_SESSION_FACTORY", SessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(integrations_flowhub_router)
    app.include_router(workflows_router)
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


def test_returns_dealercenter_singleton_with_its_real_step_order(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)

    response = client.get("/workflows")
    assert response.status_code == 200
    dc = next(w for w in response.json() if w["integration_type"] == "dealercenter")
    assert dc["workflow_key"] == "costadd_pipeline"
    assert dc["steps"] == [
        "LoginTool", "SearchInvoiceTool", "CostAddTool", "VerifyCostAddTool", "FileUploadTool", "VerifyFileUploadTool",
    ]
    assert dc["config"] is None


def test_returns_configured_flowhub_workflows_with_fixed_step_chain(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)
    client.put("/integrations/flowhub/workflows/accounting_rec", json={"store_name": "X", "webhook_url": "https://hook.example.com/a"})

    response = client.get("/workflows")
    rec = next(w for w in response.json() if w["workflow_key"] == "accounting_rec")
    assert rec["integration_type"] == "flowhub"
    assert rec["steps"] == [
        "FlowhubLoginTool", "FlowhubAccountingReportTool", "FlowhubCategorySalesDownloadTool", "WebhookDelivery",
    ]
    assert rec["config"] == {"store_name": "X", "webhook_url": "https://hook.example.com/a", "report_type": "REC"}


def test_unconfigured_flowhub_workflows_are_simply_absent(app, client, db_session):
    tenant = _make_tenant(db_session)
    admin = _make_admin(db_session, tenant_id=tenant.id)
    _acting_as(app, admin)

    response = client.get("/workflows")
    assert not any(w["integration_type"] == "flowhub" for w in response.json())


def test_requires_an_organization_selected(app, client, db_session):
    admin = _make_superadmin(db_session, last_used_tenant_id=None)
    _acting_as(app, admin)

    response = client.get("/workflows")
    assert response.status_code == 400
