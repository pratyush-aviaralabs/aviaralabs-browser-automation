from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi_users.jwt import generate_jwt
from httpx_oauth.clients.google import GoogleOAuth2
from httpx_oauth.oauth2 import OAuth2Token
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from dealercenter_agent.auth import users as auth_users_module
from dealercenter_agent.auth.backend import current_active_user, get_jwt_strategy
from dealercenter_agent.db.models import (
    Base, DealerCenterCredentials, GmailMfaConnection, ROLE_ADMIN, ROLE_SUPERADMIN, Tenant, User,
)
from dealercenter_agent.web import gmail_integration as gmail_integration_module
from dealercenter_agent.web.gmail_integration import router as gmail_integration_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    # Shared file-backed sqlite — a sync engine for this router's own
    # _SESSION_FACTORY plus an async one for the JWT strategy's
    # user-lookup (require_superadmin_via_query_token doesn't go
    # through current_active_user, so the dependency-override trick the
    # other endpoints' tests use doesn't apply to /connect or
    # /callback — same reasoning as test_ws_auth.py's db_session).
    db_path = tmp_path / "test.db"
    sync_engine = create_engine(
        f"sqlite:///{db_path}", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(sync_engine)
    SessionFactory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(gmail_integration_module, "_SESSION_FACTORY", SessionFactory)

    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    AsyncSessionFactory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    monkeypatch.setattr(auth_users_module, "_ASYNC_SESSION_FACTORY", AsyncSessionFactory)

    session = SessionFactory()
    yield session
    session.close()


def _generate_token_for(user: User) -> str:
    strategy = get_jwt_strategy()
    return generate_jwt(
        {"sub": str(user.id), "aud": strategy.token_audience},
        strategy.encode_key,
        strategy.lifetime_seconds,
        algorithm=strategy.algorithm,
    )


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
def superadmin_token(db_session):
    user = _make_user(db_session, role=ROLE_SUPERADMIN, tenant_id=None, email="super-token@test.com")
    return _generate_token_for(user)


@pytest.fixture
def admin_token(db_session):
    tenant = Tenant(name="Org")
    db_session.add(tenant)
    db_session.flush()
    db_session.commit()
    user = _make_user(db_session, role=ROLE_ADMIN, tenant_id=tenant.id, email="admin-token@test.com")
    return _generate_token_for(user)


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
    assert client.get("/integrations/gmail/status").json() == {
        "connected": False, "email": None, "connected_at": None,
        "needs_reconnect": False, "token_expires_at": None,
    }


def test_gmail_status_reports_connected(client, db_session):
    db_session.add(GmailMfaConnection(connected_email="software@aviaralabs.com", access_token="a", refresh_token="r", token_expires_at=datetime(2030, 1, 1)))
    db_session.commit()
    status = client.get("/integrations/gmail/status").json()
    assert status["connected"] is True
    assert status["email"] == "software@aviaralabs.com"
    assert status["needs_reconnect"] is False
    assert status["token_expires_at"] == "2030-01-01T00:00:00"


def test_gmail_status_reports_needs_reconnect(client, db_session):
    db_session.add(GmailMfaConnection(
        connected_email="software@aviaralabs.com", access_token="a", refresh_token="r",
        token_expires_at=datetime(2020, 1, 1), needs_reconnect=True,
    ))
    db_session.commit()
    status = client.get("/integrations/gmail/status").json()
    assert status["needs_reconnect"] is True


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
#
# /connect and /callback are reached via a plain browser navigation
# (window.location.href) and Google's own redirect, respectively —
# neither can carry an Authorization header, so neither goes through
# current_active_user/require_superadmin. The dependency-override
# trick every other test here uses doesn't apply; these use a real
# generated JWT instead (same pattern as test_ws_auth.py).

def test_connect_without_a_token_is_rejected(client):
    # Missing required query param — FastAPI's own request validation,
    # before our auth check even runs.
    resp = client.get("/integrations/gmail/connect", follow_redirects=False)
    assert resp.status_code == 422


def test_connect_with_an_admin_not_superadmin_token_is_unauthorized(client, admin_token):
    resp = client.get(f"/integrations/gmail/connect?token={admin_token}", follow_redirects=False)
    assert resp.status_code == 401


def test_connect_redirects_to_google_consent_url_carrying_the_token_as_state(client, superadmin_token, monkeypatch):
    captured = {}

    def fake_get_authorization_url(self, redirect_uri, state=None, scope=None, extras_params=None):
        captured["state"] = state
        return "https://accounts.google.com/o/oauth2/auth?fake=1"

    monkeypatch.setattr(GoogleOAuth2, "get_authorization_url", fake_get_authorization_url)
    resp = client.get(f"/integrations/gmail/connect?token={superadmin_token}", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "https://accounts.google.com/o/oauth2/auth?fake=1"
    # The state Google will echo back on /callback must be this same
    # token — that's the only way /callback can identify who started
    # this, since Google's redirect carries no Authorization header.
    assert captured["state"] == superadmin_token


def test_callback_without_a_valid_state_is_unauthorized(client):
    resp = client.get("/integrations/gmail/callback?code=abc&state=garbage", follow_redirects=False)
    assert resp.status_code == 401


def test_callback_exchanges_code_and_stores_connection(client, db_session, superadmin_token, monkeypatch):
    monkeypatch.setattr(GoogleOAuth2, "get_access_token", lambda self, code, redirect_uri: _fake_oauth2_token())
    monkeypatch.setattr(httpx, "get", lambda url, headers=None, **k: _FakeResponse({"emailAddress": "software@aviaralabs.com"}))
    resp = client.get(f"/integrations/gmail/callback?code=abc&state={superadmin_token}", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/app-relay/integrations.html"
    assert db_session.query(GmailMfaConnection).count() == 1
    assert db_session.query(GmailMfaConnection).first().connected_email == "software@aviaralabs.com"


def test_callback_works_against_the_real_async_google_client_methods(client, db_session, superadmin_token, monkeypatch):
    """Confirmed live (2026-12-14): the test above mocks get_access_token
    with a plain sync function, which never exercises the real async
    GoogleOAuth2 methods — await_if_needed's asyncio.run() bridge
    crashed with "asyncio.run() cannot be called from a running event
    loop" the moment a genuinely-async callable reached it from inside
    an async route. This test uses an `async def` mock, matching the
    real method's shape, and must not hit that path at all — /callback
    must stay a sync route precisely so asyncio.run() is legal here."""

    async def real_shaped_get_access_token(self, code, redirect_uri):
        return _fake_oauth2_token()

    monkeypatch.setattr(GoogleOAuth2, "get_access_token", real_shaped_get_access_token)
    monkeypatch.setattr(httpx, "get", lambda url, headers=None, **k: _FakeResponse({"emailAddress": "software@aviaralabs.com"}))
    resp = client.get(f"/integrations/gmail/callback?code=abc&state={superadmin_token}", follow_redirects=False)
    assert resp.status_code == 307
    assert db_session.query(GmailMfaConnection).count() == 1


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
