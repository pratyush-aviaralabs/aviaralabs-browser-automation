from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx_oauth.clients.google import GoogleOAuth2
from httpx_oauth.oauth2 import OAuth2Token
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dealercenter_agent.auth.backend import current_active_user
from dealercenter_agent.db.models import (
    Base, DealerCenterCredentials, GmailMfaConnection, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User,
)
from dealercenter_agent.web import gmail_integration as gmail_integration_module
from dealercenter_agent.web.gmail_integration import router as gmail_integration_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"
    sync_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(sync_engine)
    SessionFactory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(gmail_integration_module, "_SESSION_FACTORY", SessionFactory)

    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(gmail_integration_router)
    yield app
    app.dependency_overrides.clear()


def _make_user(db_session, *, role: str, tenant_id: int | None, email: str) -> User:
    user = User(
        email=email, hashed_password="x", is_active=True,
        is_superuser=False, is_verified=True, role=role, tenant_id=tenant_id,
    )
    db_session.add(user)
    db_session.flush()
    db_session.commit()
    return user


@pytest.fixture
def client(app, db_session):
    superadmin = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super@test.com")
    app.dependency_overrides[current_active_user] = lambda: superadmin
    return TestClient(app)


@pytest.fixture
def client_as_admin(app, db_session):
    tenant = Tenant(name="Org")
    db_session.add(tenant)
    db_session.flush()
    db_session.commit()
    admin = _make_user(db_session, role=ROLE_ADMIN, tenant_id=tenant.id, email="admin@test.com")
    app.dependency_overrides[current_active_user] = lambda: admin
    return TestClient(app)


class _FakeResponse:
    def __init__(self, json_data):
        self._json = json_data

    def json(self):
        return self._json

    def raise_for_status(self):
        pass


def _fake_oauth2_token():
    return OAuth2Token({"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600})


def _fake_gmail_responses_with_one_match(url, headers=None, **k):
    if url.endswith("/profile"):
        return _FakeResponse({"emailAddress": "software@aviaralabs.com"})
    if url.endswith("/messages"):
        return _FakeResponse({"messages": [{"id": "m1"}]})
    if k.get("params", {}).get("format") == "metadata":
        return _FakeResponse({"payload": {"headers": [
            {"name": "From", "value": "do-not-reply@dealercenter.net"},
            {"name": "Subject", "value": "Your authentication code"},
        ]}})
    import base64
    import time
    body = "Your code is:\n\n255576\nThis passcode will expire in 5 minutes."
    return _FakeResponse({
        "internalDate": str(int(time.time() * 1000)),
        "payload": {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}},
    })


# --- DealerCenter credentials ---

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


def test_post_updates_existing_row_rather_than_duplicating(client, db_session):
    client.post("/integrations/dealercenter-credentials", json={"username": "u1", "password": "p1"})
    client.post("/integrations/dealercenter-credentials", json={"username": "u2", "password": "p2"})
    assert db_session.query(DealerCenterCredentials).count() == 1
    assert db_session.query(DealerCenterCredentials).first().username == "u2"


# --- Gmail status / disconnect ---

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

    def boom(self, token, token_type_hint=None):
        raise Exception("boom")

    monkeypatch.setattr(GoogleOAuth2, "revoke_token", boom)
    resp = client.post("/integrations/gmail/disconnect")
    assert resp.status_code == 204
    assert client.get("/integrations/gmail/status").json()["connected"] is False


# --- Gmail connect / callback / test ---

def test_connect_redirects_to_google_consent_url(client, monkeypatch):
    monkeypatch.setattr(
        GoogleOAuth2, "get_authorization_url",
        lambda self, redirect_uri, state=None, scope=None, extras_params=None: "https://accounts.google.com/o/oauth2/auth?fake=1",
    )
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
    assert db_session.query(GmailMfaConnection).first().connected_email == "software@aviaralabs.com"


def test_test_endpoint_reports_profile_and_latest_match(client, db_session, monkeypatch):
    db_session.add(GmailMfaConnection(connected_email="software@aviaralabs.com", access_token="a", refresh_token="r", token_expires_at=datetime(2030, 1, 1)))
    db_session.commit()
    monkeypatch.setattr(httpx, "get", _fake_gmail_responses_with_one_match)
    resp = client.post("/integrations/gmail/test").json()
    assert resp["profile_email"] == "software@aviaralabs.com"
    assert resp["latest_match"]["code"] == "255576"


def test_test_endpoint_reports_no_match_when_nothing_found(client, db_session, monkeypatch):
    db_session.add(GmailMfaConnection(connected_email="software@aviaralabs.com", access_token="a", refresh_token="r", token_expires_at=datetime(2030, 1, 1)))
    db_session.commit()

    def fake_get(url, headers=None, **k):
        if url.endswith("/profile"):
            return _FakeResponse({"emailAddress": "software@aviaralabs.com"})
        return _FakeResponse({"messages": []})

    monkeypatch.setattr(httpx, "get", fake_get)
    resp = client.post("/integrations/gmail/test").json()
    assert resp["profile_email"] == "software@aviaralabs.com"
    assert resp["latest_match"] is None


def test_test_endpoint_returns_a_clean_error_when_not_connected(client):
    resp = client.post("/integrations/gmail/test")
    assert resp.status_code == 400
    assert "not connected" in resp.json()["detail"].lower()
