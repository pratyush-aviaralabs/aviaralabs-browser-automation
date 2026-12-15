import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import Base, ROLE_SUPERADMIN, User
from dealercenter_agent.web import app as app_module


@pytest.fixture
def db_session(monkeypatch):
    # TestClient dispatches the ASGI app on a different thread than this
    # fixture — bare sqlite:///:memory: gives each thread its own empty
    # database (SingletonThreadPool is keyed per-thread); StaticPool
    # forces one shared connection/database across both, same pattern
    # test_invoices_listing.py already uses for this exact reason.
    engine = create_engine(
        "sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine)
    monkeypatch.setattr(app_module, "_SESSION_FACTORY", SessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def client(db_session):
    client = TestClient(app_module.app)
    yield client
    app_module.app.dependency_overrides.clear()


def test_invoices_requires_authentication(client):
    response = client.get("/invoices")
    assert response.status_code == 401


def test_invoices_succeeds_with_valid_token(client, db_session):
    active_user = User(
        email="active@test.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=ROLE_SUPERADMIN, tenant_id=None,
    )
    app_module.app.dependency_overrides[current_active_user] = lambda: active_user
    response = client.get("/invoices")
    assert response.status_code == 200


def test_schedulers_requires_authentication(client):
    response = client.get("/schedulers")
    assert response.status_code == 401


def test_webhooks_invoices_now_requires_an_api_key(client):
    # Confirmed required (2026-12-15): this was deliberately open until
    # production logs showed it being probed for SSRF via file_url (see
    # ingestion/jobs.py's UnsafeDownloadUrlError) — now gated by
    # X-Webhook-Api-Key (see auth/webhook_keys.py), checked before the
    # payload is even looked at.
    response = client.post("/webhooks/invoices", json={})
    assert response.status_code == 401


def test_static_theme_css_still_unauthenticated(client):
    response = client.get("/theme.css")
    assert response.status_code == 200
