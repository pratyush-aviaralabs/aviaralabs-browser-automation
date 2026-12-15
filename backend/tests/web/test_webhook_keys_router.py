"""Superadmin-only HTTP surface for creating/listing/revoking the API
keys /webhooks/invoices requires (see auth/webhook_keys.py for the
underlying hash/verify logic this just exposes)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth.backend import current_active_user, require_superadmin
from dealercenter_agent.auth.webhook_keys import create_webhook_api_key
from dealercenter_agent.db.models import Base, ROLE_ADMIN, ROLE_SUPERADMIN, User
from dealercenter_agent.web import webhooks as webhooks_module
from dealercenter_agent.web.webhooks import router as webhooks_router


@pytest.fixture
def db_session(monkeypatch):
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(webhooks_module, "_SESSION_FACTORY", session_factory)
    session = session_factory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(webhooks_router)
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def client(app, db_session):
    return TestClient(app)


def _make_user(role: str) -> User:
    return User(
        email="x@example.com", hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=role, tenant_id=None,
    )


def _acting_as(app, user: User) -> None:
    app.dependency_overrides[require_superadmin] = lambda: user


def test_post_webhook_api_keys_creates_a_key_and_returns_the_raw_value_once(app, client, db_session):
    _acting_as(app, _make_user(ROLE_SUPERADMIN))

    resp = client.post("/webhook-api-keys", json={"label": "DealerCenter"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["label"] == "DealerCenter"
    assert body["raw_key"].startswith("whk_live_")
    assert "key_hash" not in body


def test_get_webhook_api_keys_never_exposes_the_raw_key_or_hash(app, client, db_session):
    _acting_as(app, _make_user(ROLE_SUPERADMIN))
    with db_session as session:
        create_webhook_api_key(session, label="DocuSensa")
        session.commit()

    resp = client.get("/webhook-api-keys")
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["label"] == "DocuSensa"
    assert "raw_key" not in items[0]
    assert "key_hash" not in items[0]


def test_revoke_webhook_api_key_marks_it_revoked(app, client, db_session):
    _acting_as(app, _make_user(ROLE_SUPERADMIN))
    create_resp = client.post("/webhook-api-keys", json={"label": "DealerCenter"})
    key_id = create_resp.json()["id"]

    revoke_resp = client.post(f"/webhook-api-keys/{key_id}/revoke")
    assert revoke_resp.status_code == 204

    items = client.get("/webhook-api-keys").json()
    assert items[0]["revoked_at"] is not None


def test_revoke_unknown_webhook_api_key_is_404(app, client, db_session):
    _acting_as(app, _make_user(ROLE_SUPERADMIN))
    resp = client.post("/webhook-api-keys/999999/revoke")
    assert resp.status_code == 404


def test_webhook_api_keys_endpoints_reject_non_superadmin(app, client, db_session):
    # Overrides current_active_user (require_superadmin's own
    # dependency), not require_superadmin itself — so its real role
    # check actually runs and rejects.
    app.dependency_overrides[current_active_user] = lambda: _make_user(ROLE_ADMIN)
    resp = client.post("/webhook-api-keys", json={"label": "x"})
    assert resp.status_code == 403
